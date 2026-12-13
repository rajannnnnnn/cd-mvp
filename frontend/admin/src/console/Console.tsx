import { PhoneInput } from '@/ui/inputs'
import { isPhone, toE164 } from '@/lib/phone'
import { useState, type ReactNode } from 'react'
import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query'
import { Activity, AlertOctagon, Building2, CircleDollarSign, Download, Inbox, LifeBuoy, Plus, RotateCw, Trash2, Webhook } from 'lucide-react'
import { ApiError, api, call, ok, type Me, type Schemas } from '../adminApi'
import { Badge, Confirm, EmptyState, ErrorNote, Field, Modal, Segmented, Skeleton, Spinner, Stat, Switch, useToast } from '@/ui'
import { ago, cx, inr, phone as fmtPhone } from '@/lib/format'
import { StatusBadge, Thread } from '@/features/support/Thread'
import { TableSkeleton } from '@/ui/skeletons'

export type Tab = 'tenants' | 'alerts' | 'queues' | 'webhooks' | 'turns' | 'costs' | 'billing' | 'support'
const sevTone = (s: string) => (s === 'critical' || s === 'high' ? 'red' : s === 'medium' ? 'amber' : 'blue') as 'red' | 'amber' | 'blue'

function Table({ head, children, empty }: { head: string[]; children: ReactNode; empty?: ReactNode }) {
  return (
    <div className="card overflow-hidden"><div className="overflow-x-auto"><table className="w-full min-w-[640px] text-left text-sm">
      <thead className="border-b border-line/70 bg-surface2/60 text-[11.5px] font-bold uppercase tracking-wide text-muted"><tr>{head.map((h) => <th key={h} className="px-4 py-3">{h}</th>)}</tr></thead>
      <tbody className="divide-y divide-line/60">{children}</tbody>
    </table></div>{empty}</div>
  )
}
const Td = ({ children, className }: { children?: ReactNode; className?: string }) => <td className={cx('px-4 py-3 align-middle', className)}>{children}</td>

/* ------------------------------------------------------------------ tenants */
function NewBusinessModal({ onClose }: { onClose: () => void }) {
  const qc = useQueryClient(); const toast = useToast()
  const [f, setF] = useState({ name: '', owner_name: '', owner_phone: '', plan: 'pilot', language: 'en' as 'en' | 'hi', sim: '' })
  const create = useMutation({
    mutationFn: () => ok(api.POST('/api/v1/operator/businesses', { body: { name: f.name.trim(), owner_name: f.owner_name.trim(), owner_phone: toE164(f.owner_phone), plan: f.plan, language: f.language, ai_enabled: true, timezone: 'Asia/Kolkata', simulated_number: f.sim ? toE164(f.sim) : null } })),
    onSuccess: (r) => { qc.invalidateQueries({ queryKey: ['op-tenants'] }); toast(`${r.name} created. The owner can sign in with ${fmtPhone(r.owner_phone ?? '')}.`); onClose() }, onError: (e) => toast((e as Error).message, 'error'),
  })
  const set = (k: keyof typeof f) => (e: { target: { value: string } }) => setF((x) => ({ ...x, [k]: e.target.value }))
  return (
    <Modal open onClose={onClose} title="Onboard a business"
      footer={<><button className="btn btn-ghost" onClick={onClose}>Cancel</button><button className="btn btn-primary" disabled={!f.name.trim() || !f.owner_name.trim() || !isPhone(f.owner_phone) || (!!f.sim && !isPhone(f.sim)) || create.isPending} onClick={() => create.mutate()}>{create.isPending && <Spinner />} Create business</button></>}>
      <div className="space-y-4">
        
        <Field label="Business name" required><input maxLength={120} className="input" value={f.name} onChange={set('name')} autoFocus /></Field>
        <div className="grid gap-4 sm:grid-cols-2"><Field label="Owner’s name" required><input maxLength={80} className="input" value={f.owner_name} onChange={set('owner_name')} /></Field><Field label="Owner’s WhatsApp number" hint="This is their login" required><PhoneInput value={f.owner_phone} onChange={(v) => setF((x) => ({ ...x, owner_phone: v }))} /></Field></div>
        <div className="grid gap-4 sm:grid-cols-2"><Field label="Plan"><select className="select" value={f.plan} onChange={set('plan')}><option value="pilot">Pilot</option><option value="starter">Starter</option><option value="growth">Growth</option></select></Field>
          <Field label="Owner language"><select className="select" value={f.language} onChange={set('language')}><option value="en">English</option><option value="hi">हिन्दी</option></select></Field></div>
        <Field label="Test number (optional)" hint="Adds a simulated WhatsApp number so the owner can try the assistant"><PhoneInput value={f.sim} onChange={(v) => setF((x) => ({ ...x, sim: v }))} placeholder="Mobile number" /></Field>
      </div>
    </Modal>
  )
}

/* Deleting a business (ADR 0086): the name, a reason and a fresh authenticator code, always. A business that makes money is never deleted at once: the
   request waits for the other admin (or, with one admin, for the same admin a day later). These routes are called by path until the schema is regenerated. */
type Tenant = Schemas['TenantRow'] & { plan_label?: string; subscription_status?: string | null; trial_ends_at?: string | null; makes_money?: boolean }
interface DelReq {
  id: string; business_id: string | null; business_name: string; reason: string; money: { reasons?: string[]; plan?: string | null; status?: string | null; received_90d_paise?: number }
  asked_by_username: string; asked_at: string; expires_at: string; cooling_off_until?: string | null; status: string; decided_by_username: string | null
  decided_at: string | null; note: string | null; executed_at: string | null; mine: boolean
}
interface Money {
  business_id: string; name: string; makes_money: boolean; reasons: string[]; plan: string | null; status: string | null; trial_ends_at: string | null
  received_90d_paise: number; open_invoices: number; open_paise: number; pending_request: DelReq | null
}
const MONEY_WHY: Record<string, string> = {
  subscription_active: 'a paid plan that is active', subscription_past_due: 'a paid plan with a payment overdue',
  paid_in_last_90_days: 'money received in the last 90 days', open_invoice: 'an invoice waiting to be paid',
}
const REQ_TONE: Record<string, 'green' | 'amber' | 'red' | 'gray' | 'blue'> = { pending: 'amber', approved: 'amber', executed: 'red', refused: 'green', cancelled: 'gray', expired: 'gray' }
const rupees = (paise?: number) => inr(((paise ?? 0) / 100).toFixed(2))
const planTone = (t: Tenant): 'green' | 'amber' | 'red' | 'gray' | 'blue' =>
  /lapsed|Cancelled/.test(t.plan_label ?? '') ? 'red' : t.subscription_status === 'past_due' ? 'amber' : t.subscription_status === 'trialing' ? 'blue' : t.subscription_status === 'active' ? 'green' : 'gray'
const codeError = (e: unknown) => { const a = e as ApiError; return a.code === 'invalid_code' ? 'That code is wrong, or it was already used. Wait for the next one in your app.' : a.code === 'locked' ? 'Too many wrong codes. Wait a few minutes.' : a.message }

function SixDigits({ value, onChange }: { value: string; onChange: (v: string) => void }) {
  return <input className="input tnum text-center text-xl font-bold tracking-[0.5em]" inputMode="numeric" autoComplete="one-time-code" maxLength={6} value={value} aria-label="Authenticator code"
    onChange={(e) => onChange(e.target.value.replace(/\D/g, '').slice(0, 6))} />
}

function DeleteModal({ t, onClose }: { t: Tenant; onClose: () => void }) {
  const qc = useQueryClient(); const toast = useToast()
  const me = useQuery({ queryKey: ['console-me'], queryFn: () => call<Me>('GET', '/admin/v1/auth/me'), staleTime: 60_000 })
  const facts = useQuery({ queryKey: ['op-del-facts', t.id], queryFn: () => call<Money>('GET', `/api/v1/operator/businesses/${t.id}/deletion`) })
  const [typed, setTyped] = useState(''); const [reason, setReason] = useState(''); const [code, setCode] = useState(''); const [err, setErr] = useState<string | null>(null)
  const f = facts.data
  const paying = !!f?.makes_money
  const alone = me.data ? !me.data.other_admin : false
  const go = useMutation({
    mutationFn: () => call<{ deleted?: Record<string, number>; pending?: DelReq }>('POST', `/api/v1/operator/businesses/${t.id}/deletion`, { confirm_name: typed, reason: reason.trim(), code }),
    onSuccess: (r) => {
      qc.invalidateQueries({ queryKey: ['op-tenants'] }); qc.invalidateQueries({ queryKey: ['op-deletions'] })
      toast(r.pending ? (alone ? 'Deletion requested. You can confirm it yourself after 24 hours.' : 'Deletion requested. The other admin must approve it.') : 'Business and all its data deleted'); onClose()
    },
    onError: (e) => { setErr(codeError(e)); setCode('') },
  })
  const ready = !!f && !f.pending_request && typed === t.name && reason.trim().length >= 10 && code.length === 6 && !go.isPending
  return (
    <Modal open onClose={onClose} title={paying ? 'Ask to delete a business that makes money' : 'Delete this business permanently?'}
      footer={<><button className="btn btn-ghost" onClick={onClose}>Cancel</button><button className="btn btn-danger" disabled={!ready} onClick={() => { setErr(null); go.mutate() }}>{go.isPending && <Spinner />} {paying ? 'Ask for approval' : 'Delete everything'}</button></>}>
      <div className="space-y-4">
        {facts.isLoading && <Skeleton className="h-16 rounded-xl" />}
        {facts.error && <ErrorNote error={facts.error} retry={() => facts.refetch()} />}
        {f && (
          <div className={cx('rounded-xl px-3.5 py-3 text-sm', paying ? 'bg-danger-soft text-danger' : 'bg-surface2')}>
            <div className="font-bold">{paying ? 'This business makes money.' : 'This business does not make money.'}</div>
            <div className="mt-1">Plan: <b>{t.plan_label || f.plan || t.plan}</b>{f.status ? ` (${f.status.replace('_', ' ')})` : ''} · received in the last 90 days: <b>{rupees(f.received_90d_paise)}</b>
              {f.open_invoices > 0 && <> · {f.open_invoices} open invoice{f.open_invoices > 1 ? 's' : ''} ({rupees(f.open_paise)})</>}</div>
            {paying && <div className="mt-1">Because it has {f.reasons.map((r) => MONEY_WHY[r] ?? r.replace(/_/g, ' ')).join(', ')}, nothing is deleted now: {alone
              ? 'you are the only admin, so you can confirm it yourself after 24 hours, with a new code.' : 'the other admin must approve it with their own code.'} A request ends by itself after 72 hours.</div>}
          </div>)}
        {f?.pending_request && <p className="text-sm font-semibold text-danger">A deletion of this business is already waiting ({f.pending_request.asked_by_username}, {ago(f.pending_request.asked_at)}). See Pending deletions.</p>}
        <p className="text-sm">This erases <b>{t.name}</b> and all conversations, customers, products and prices, with no way back. Export the data first if it is needed.</p>
        <Field label="Why is it being deleted?" hint="At least 10 characters. Kept on the platform's audit trail with your name."><textarea className="input min-h-[72px]" maxLength={300} value={reason} onChange={(e) => setReason(e.target.value)} autoFocus /></Field>
        <Field label={`Type “${t.name}” to confirm`}><input maxLength={120} className="input" value={typed} onChange={(e) => setTyped(e.target.value)} /></Field>
        <Field label="A fresh code from your authenticator app" hint="A code works once: if you just used one, wait for the next."><SixDigits value={code} onChange={setCode} /></Field>
        {err && <p role="alert" className="text-sm font-semibold text-danger">{err}</p>}
      </div>
    </Modal>
  )
}

function PendingDeletions() {
  const qc = useQueryClient(); const toast = useToast()
  const me = useQuery({ queryKey: ['console-me'], queryFn: () => call<Me>('GET', '/admin/v1/auth/me'), staleTime: 60_000 })
  const q = useQuery({ queryKey: ['op-deletions'], queryFn: () => call<DelReq[]>('GET', '/api/v1/operator/deletions?limit=30'), refetchInterval: 20_000 })
  const [acting, setActing] = useState<{ r: DelReq; what: 'approve' | 'refuse' } | null>(null)
  const [code, setCode] = useState(''); const [note, setNote] = useState(''); const [err, setErr] = useState<string | null>(null)
  const done = () => { qc.invalidateQueries({ queryKey: ['op-deletions'] }); qc.invalidateQueries({ queryKey: ['op-tenants'] }) }
  const close = () => { setActing(null); setCode(''); setNote(''); setErr(null) }
  const act = useMutation({
    mutationFn: () => call('POST', `/api/v1/operator/deletions/${acting!.r.id}/${acting!.what}`, { code, note: note.trim() || null }),
    onSuccess: () => { toast(acting?.what === 'approve' ? 'Approved: the business and all its data were deleted' : 'Refused: nothing was deleted'); close(); done() },
    onError: (e) => { setErr(codeError(e)); setCode('') },
  })
  const cancel = useMutation({ mutationFn: (id: string) => call('POST', `/api/v1/operator/deletions/${id}/cancel`), onSuccess: () => { toast('Request cancelled'); done() }, onError: (e) => toast((e as Error).message, 'error') })
  const rows = q.data ?? []
  const open = rows.filter((r) => r.status === 'pending' || r.status === 'approved')
  const recent = rows.filter((r) => r.status !== 'pending' && r.status !== 'approved').slice(0, 5)
  if (!rows.length) return null
  const alone = me.data ? !me.data.other_admin : false
  return (
    <section className="card card-pad space-y-3">
      <div><h2 className="font-display text-lg font-bold">Pending deletions</h2>
        <p className="text-[13.5px] text-muted">Businesses that make money are deleted only when the other admin approves{alone ? ' (alone: by you, 24 hours after asking)' : ''}. A request ends by itself after 72 hours.</p></div>
      {!open.length && <p className="text-sm text-muted">Nothing is waiting.</p>}
      {open.map((r) => {
        const cooled = !r.cooling_off_until || new Date(r.cooling_off_until).getTime() <= Date.now()
        const canApprove = !r.mine || (alone && cooled)
        return (
          <div key={r.id} className="flex flex-wrap items-start gap-3 rounded-xl border border-line/70 p-3">
            <div className="min-w-0 flex-1 space-y-0.5">
              <div className="font-bold">{r.business_name} <Badge tone="amber">waiting</Badge></div>
              <div className="text-[13px]">“{r.reason}”</div>
              <div className="text-[12.5px] text-muted">Asked by {r.mine ? 'you' : r.asked_by_username} {ago(r.asked_at)} · {(r.money.reasons ?? []).map((x) => MONEY_WHY[x] ?? x).join(', ')} · ends {ago(r.expires_at)}
                {r.mine && alone && !cooled && r.cooling_off_until && <> · you can confirm it after {new Date(r.cooling_off_until).toLocaleString()}</>}
                {r.mine && !alone && <> · waiting for the other admin</>}</div>
            </div>
            <div className="flex flex-wrap gap-1.5">
              {canApprove && <button className="btn btn-danger btn-sm" onClick={() => setActing({ r, what: 'approve' })}>{r.mine ? 'Confirm and delete' : 'Approve and delete'}</button>}
              {!r.mine && <button className="btn btn-outline btn-sm" onClick={() => setActing({ r, what: 'refuse' })}>Refuse</button>}
              <button className="btn btn-ghost btn-sm" disabled={cancel.isPending} onClick={() => cancel.mutate(r.id)}>Cancel request</button>
            </div>
          </div>)
      })}
      {recent.length > 0 && <div className="space-y-1 pt-1">{recent.map((r) => (
        <div key={r.id} className="flex flex-wrap items-center gap-2 text-[13px] text-muted"><Badge tone={REQ_TONE[r.status] ?? 'gray'}>{r.status}</Badge>
          <span className="font-semibold text-ink">{r.business_name}</span> asked by {r.asked_by_username}{r.decided_by_username ? `, ${r.status} by ${r.decided_by_username}` : ''} · {ago(r.decided_at ?? r.asked_at)}</div>))}</div>}
      {acting && (
        <Modal open onClose={close} title={acting.what === 'approve' ? `Delete ${acting.r.business_name}?` : `Refuse the deletion of ${acting.r.business_name}?`}
          footer={<><button className="btn btn-ghost" onClick={close}>Back</button><button className={acting.what === 'approve' ? 'btn btn-danger' : 'btn btn-primary'} disabled={code.length !== 6 || act.isPending} onClick={() => { setErr(null); act.mutate() }}>{act.isPending && <Spinner />} {acting.what === 'approve' ? 'Approve and delete everything' : 'Refuse'}</button></>}>
          <div className="space-y-4">
            <p className="text-sm">{acting.what === 'approve' ? <>This erases <b>{acting.r.business_name}</b> and all its data, with no way back. Asked by {acting.r.mine ? 'you' : acting.r.asked_by_username}: “{acting.r.reason}”</> : <>Nothing is deleted. {acting.r.asked_by_username} sees that you refused.</>}</p>
            <Field label="Note (optional)"><input className="input" maxLength={300} value={note} onChange={(e) => setNote(e.target.value)} /></Field>
            <Field label="A fresh code from your authenticator app"><SixDigits value={code} onChange={setCode} /></Field>
            {err && <p role="alert" className="text-sm font-semibold text-danger">{err}</p>}
          </div>
        </Modal>)}
    </section>
  )
}

function Tenants() {
  const toast = useToast(); const qc = useQueryClient()
  const [adding, setAdding] = useState(false)
  const [del, setDel] = useState<Tenant | null>(null)
  const q = useQuery({ queryKey: ['op-tenants'], queryFn: async () => (await ok(api.GET('/api/v1/operator/businesses'))) as Tenant[], refetchInterval: 15_000 })
  const patch = useMutation({ mutationFn: (v: { id: string; body: Schemas['TenantPatch'] }) => ok(api.PATCH('/api/v1/operator/businesses/{business_id}', { params: { path: { business_id: v.id } }, body: v.body })), onSuccess: () => qc.invalidateQueries({ queryKey: ['op-tenants'] }), onError: (e) => toast((e as Error).message, 'error') })
  const exportIt = async (t: Tenant) => {
    try {
      const data = await ok(api.GET('/api/v1/operator/businesses/{business_id}/export', { params: { path: { business_id: t.id } } }))
      const url = URL.createObjectURL(new Blob([JSON.stringify(data, null, 2)], { type: 'application/json' }))
      const a = document.createElement('a'); a.href = url; a.download = `${t.name.replace(/\W+/g, '-').toLowerCase()}-export.json`; a.click(); URL.revokeObjectURL(url)
    } catch (e) { toast((e as Error).message, 'error') }
  }
  const rows = q.data ?? []
  const totals = { in: rows.reduce((n, r) => n + r.inbound_24h, 0), turns: rows.reduce((n, r) => n + r.turns_24h, 0), failed: rows.reduce((n, r) => n + r.failed_24h, 0), cost: rows.reduce((n, r) => n + r.cost_inr_24h, 0) }
  return (
    <div className="space-y-5">
      <div className="grid grid-cols-2 gap-3 lg:grid-cols-4">
        <Stat label="Businesses" value={rows.length} icon={<Building2 className="h-4 w-4" />} sub={`${rows.filter((r) => r.status === 'active').length} active · ${rows.filter((r) => r.makes_money).length} paying`} />
        <Stat label="Messages in, 24h" value={totals.in} icon={<Inbox className="h-4 w-4" />} tone="blue" />
        <Stat label="AI turns, 24h" value={totals.turns} icon={<Activity className="h-4 w-4" />} sub={totals.failed ? `${totals.failed} failed` : 'none failed'} tone={totals.failed ? 'red' : 'green'} />
        <Stat label="LLM cost, 24h" value={inr(totals.cost.toFixed(2))} icon={<CircleDollarSign className="h-4 w-4" />} tone="amber" />
      </div>
      <PendingDeletions />
      <div className="flex justify-end"><button className="btn btn-primary" onClick={() => setAdding(true)}><Plus className="h-4 w-4" /> Onboard business</button></div>
      {q.error && <ErrorNote error={q.error} retry={() => q.refetch()} />}
      {q.isLoading ? <TableSkeleton rows={5} cols={5} /> : (
        <Table head={['Business', 'Plan', 'Number', 'Status', 'AI', '24h', 'Needs owner', '']}>
          {rows.map((t) => (
            <tr key={t.id} className="hover:bg-surface2/40">
              <Td><div className="font-bold">{t.name}</div><div className="text-[12.5px] text-muted">{t.owner_phone ? fmtPhone(t.owner_phone) : '—'}</div></Td>
              <Td className="whitespace-nowrap"><Badge tone={planTone(t)}>{t.plan_label || t.plan}</Badge>{t.makes_money && <div className="mt-1 text-[12px] font-semibold text-brand-ink">Paying</div>}</Td>
              <Td className="whitespace-nowrap">{t.numbers.length ? t.numbers.map((n) => <div key={n.display_phone} className="flex items-center gap-1.5 text-[13px]">{fmtPhone(n.display_phone)} <Badge tone={n.status === 'connected' ? 'green' : 'red'}>{n.status}</Badge>{n.quality && <Badge tone={n.quality === 'green' ? 'green' : n.quality === 'red' ? 'red' : 'amber'}>{n.quality}</Badge>}{n.channel === 'simulator' && <Badge tone="gray">test</Badge>}</div>) : <span className="text-muted">none</span>}</Td>
              <Td><select className="select !min-h-[34px] !w-auto !py-1 !text-[13px]" value={t.status} onChange={(e) => patch.mutate({ id: t.id, body: { status: e.target.value as any } })}>{['onboarding', 'active', 'paused', 'churned'].map((s) => <option key={s}>{s}</option>)}</select></Td>
              <Td><Switch checked={t.ai_enabled} onChange={(v) => patch.mutate({ id: t.id, body: { ai_enabled: v } })} label={`AI for ${t.name}`} /></Td>
              <Td className="text-[13px] tnum">{t.inbound_24h} in · {t.turns_24h} turns{t.failed_24h > 0 && <span className="ml-1 font-bold text-danger">{t.failed_24h} failed</span>}<div className="text-muted">{inr(t.cost_inr_24h.toFixed(2))}</div></Td>
              <Td>{t.open_handoffs > 0 ? <Badge tone="amber">{t.open_handoffs} open</Badge> : <span className="text-muted">—</span>}</Td>
              <Td><div className="flex justify-end gap-1"><button className="btn btn-ghost btn-icon" title="Export data" onClick={() => exportIt(t)}><Download className="h-4 w-4" /></button><button className="btn btn-ghost btn-icon text-danger" title="Delete tenant" onClick={() => setDel(t)}><Trash2 className="h-4 w-4" /></button></div></Td>
            </tr>
          ))}
        </Table>
      )}
      {adding && <NewBusinessModal onClose={() => setAdding(false)} />}
      {del && <DeleteModal t={del} onClose={() => setDel(null)} />}
    </div>
  )
}

/* ------------------------------------------------------------------ alerts */
function Alerts() {
  const qc = useQueryClient(); const toast = useToast()
  const [view, setView] = useState<'o' | 'r' | 's'>('o')
  const resolved = view === 'r'
  const q = useQuery({ queryKey: ['op-alerts', resolved], enabled: view !== 's', queryFn: () => ok(api.GET('/api/v1/operator/alerts', { params: { query: { resolved } } })), refetchInterval: 15_000 })
  const resolve = useMutation({ mutationFn: (id: number) => ok(api.POST('/api/v1/operator/alerts/{alert_id}/resolve', { params: { path: { alert_id: id } } })), onSuccess: () => { qc.invalidateQueries({ queryKey: ['op-alerts'] }); toast('Resolved') } })
  return (
    <div className="space-y-4">
      <Segmented value={view} onChange={(v) => setView(v as 'o' | 'r' | 's')} options={[{ value: 'o', label: 'Open' }, { value: 'r', label: 'Resolved' }, { value: 's', label: 'Sent to you' }]} />
      {view === 's' && <SentAlerts />}
      {view !== 's' && q.error && <ErrorNote error={q.error} retry={() => q.refetch()} />}
      {view !== 's' && q.isLoading && <Skeleton className="h-32 rounded-2xl" />}
      {view !== 's' && !q.isLoading && !q.data?.length && <div className="card"><EmptyState icon={<AlertOctagon className="h-6 w-6" />} title={resolved ? 'Nothing resolved yet' : 'All clear'} body={resolved ? undefined : 'No open alerts. Disconnections, dead letters and quality drops appear here.'} /></div>}
      <div className="space-y-2.5">{view !== 's' && q.data?.map((a) => (
        <div key={a.id} className="card card-pad flex flex-wrap items-center gap-3">
          <Badge tone={sevTone(a.severity)}>{a.severity}</Badge>
          <div className="min-w-0 flex-1"><div className="text-sm font-semibold">{a.message}</div><div className="text-[12.5px] text-muted">{a.kind}{a.business_name ? ` · ${a.business_name}` : ''}{a.occurrences > 1 ? ` · happened ${a.occurrences} times` : ''} · {ago(a.last_seen_at ?? a.created_at)}</div></div>
          {!a.resolved_at && <button className="btn btn-outline btn-sm" onClick={() => resolve.mutate(a.id)}>Resolve</button>}
        </div>))}</div>
    </div>
  )
}

/* Every attempt to tell the founder, read from the database (ADR 0053): when, which way, accepted or refused, and the provider's reference
   (for email through SES, the message id to look up in the SES console). It never shows an address or the text of an alert. */
function SentAlerts() {
  const q = useQuery({ queryKey: ['op-deliveries'], queryFn: () => ok(api.GET('/api/v1/operator/alerts/deliveries', { params: { query: { limit: 100 } } })), refetchInterval: 15_000 })
  const shops = useQuery({ queryKey: ['op-shop-mail'], queryFn: () => ok(api.GET('/api/v1/operator/mail', { params: { query: { limit: 100 } } })), refetchInterval: 15_000 })
  const tone = (s: string) => (s === 'sent' ? 'green' : s === 'failed' ? 'red' : s === 'pending' ? 'amber' : 'gray')
  return (
    <div className="space-y-2.5">
      <h3 className="pt-1 text-[13px] font-bold uppercase tracking-wide text-muted">Mail to shop owners</h3>
      {shops.error && <ErrorNote error={shops.error} retry={() => shops.refetch()} />}
      {!shops.isLoading && !shops.data?.length && <div className="card"><EmptyState icon={<Inbox className="h-6 w-6" />} title="No shop mail yet" body="Payment receipts and support notices to shop owners appear here." /></div>}
      {shops.data?.map((m) => (
        <div key={m.id} className="card card-pad flex flex-wrap items-center gap-3">
          <Badge tone={tone(m.status)}>{m.status}</Badge>
          <div className="min-w-0 flex-1">
            <div className="text-sm font-semibold">{m.template.replace(/_/g, ' ')} · {m.purpose}{m.business_name ? ` · ${m.business_name}` : ''}</div>
            <div className="text-[12.5px] text-muted">{ago(m.sent_at ?? m.created_at)}{m.provider_ref ? ` · id ${m.provider_ref}` : ''}{m.attempts > 0 ? ` · ${m.attempts} tries` : ''}{m.error ? ` · ${m.error}` : ''}</div>
          </div>
        </div>))}
      <h3 className="pt-3 text-[13px] font-bold uppercase tracking-wide text-muted">Alerts to you</h3>
      {q.error && <ErrorNote error={q.error} retry={() => q.refetch()} />}
      {q.isLoading && <Skeleton className="h-32 rounded-2xl" />}
      {!q.isLoading && !q.data?.length && <div className="card"><EmptyState icon={<Inbox className="h-6 w-6" />} title="Nothing sent yet" body="Each alert mail, digest and message to you appears here, with whether it was accepted." /></div>}
      {q.data?.map((d) => (
        <div key={d.id} className="card card-pad flex flex-wrap items-center gap-3">
          <Badge tone={d.ok ? 'green' : 'red'}>{d.ok ? 'accepted' : 'failed'}</Badge>
          <div className="min-w-0 flex-1">
            <div className="text-sm font-semibold">{d.sink} · {d.kind}{d.items > 1 ? ` · ${d.items} alerts` : ''} · {d.severity}</div>
            <div className="text-[12.5px] text-muted">{ago(d.created_at)}{d.provider_ref ? ` · id ${d.provider_ref}` : ''}{d.error ? ` · ${d.error}` : ''}</div>
          </div>
        </div>))}
    </div>
  )
}

/* ------------------------------------------------------------------ queues */
function Queues() {
  const qc = useQueryClient(); const toast = useToast()
  const [open, setOpen] = useState<string | null>(null)
  const q = useQuery({ queryKey: ['op-queues'], queryFn: () => ok(api.GET('/api/v1/operator/queues')), refetchInterval: 5_000 })
  const dead = useQuery({ queryKey: ['op-dead', open], enabled: !!open, queryFn: () => ok(api.GET('/api/v1/operator/queues/{queue}/dead', { params: { path: { queue: open! } } })) })
  const replay = useMutation({ mutationFn: (v: { queue: string; id: number }) => ok(api.POST('/api/v1/operator/queues/{queue}/dead/{job_id}/replay', { params: { path: { queue: v.queue, job_id: v.id } } })), onSuccess: () => { qc.invalidateQueries({ queryKey: ['op-dead'] }); qc.invalidateQueries({ queryKey: ['op-queues'] }); toast('Replayed') }, onError: (e) => toast((e as Error).message, 'error') })
  return (
    <div className="space-y-4">
      {q.error && <ErrorNote error={q.error} retry={() => q.refetch()} />}
      <Table head={['Queue', 'Pending', 'Due now', 'Running', 'Oldest due', 'Dead letters']}>
        {q.data?.map((s) => (
          <tr key={s.queue} className="hover:bg-surface2/40">
            <Td className="font-mono text-[13px] font-semibold">{s.queue}</Td><Td className="tnum">{s.pending}</Td><Td className="tnum">{s.due}</Td><Td className="tnum">{s.running}</Td>
            <Td className={cx('tnum', s.oldest_due_age_s > 30 && 'font-bold text-danger')}>{s.oldest_due_age_s ? `${s.oldest_due_age_s.toFixed(0)}s` : '—'}</Td>
            <Td>{s.dead > 0 ? <button className="badge badge-red" onClick={() => setOpen(open === s.queue ? null : s.queue)}>{s.dead} dead</button> : <span className="text-muted">0</span>}</Td>
          </tr>
        ))}
      </Table>
      {open && (
        <div className="card card-pad"><h3 className="mb-3 font-display font-bold">Dead letters · {open}</h3>
          {dead.isLoading && <Spinner />}
          {!dead.isLoading && !dead.data?.length && <p className="text-sm text-muted">None.</p>}
          <div className="divide-y divide-line/60">{dead.data?.map((d) => (
            <div key={d.id} className="flex flex-wrap items-start gap-3 py-3"><div className="min-w-0 flex-1"><div className="text-sm font-semibold">{d.kind} <span className="font-normal text-muted">· {d.attempts} attempts · {ago(d.finished_at)}</span></div><pre className="mt-1 whitespace-pre-wrap break-words rounded-lg bg-surface2 p-2.5 text-[12px] text-muted">{d.last_error ?? 'no error recorded'}</pre></div><button className="btn btn-outline btn-sm" onClick={() => replay.mutate({ queue: open, id: d.id })}><RotateCw className="h-3.5 w-3.5" /> Replay</button></div>))}</div>
        </div>
      )}
    </div>
  )
}

/* ------------------------------------------------------------------ webhooks / turns / costs */
function Webhooks() {
  const toast = useToast(); const qc = useQueryClient()
  const q = useQuery({ queryKey: ['op-webhooks'], queryFn: () => ok(api.GET('/api/v1/operator/webhooks', { params: { query: { limit: 100 } } })), refetchInterval: 8_000 })
  const replay = useMutation({ mutationFn: (id: number) => ok(api.POST('/api/v1/operator/webhooks/{webhook_id}/replay', { params: { path: { webhook_id: id } } })), onSuccess: () => { qc.invalidateQueries({ queryKey: ['op-webhooks'] }); toast('Re-processed (duplicates are ignored)') }, onError: (e) => toast((e as Error).message, 'error') })
  return (<>{q.error && <ErrorNote error={q.error} retry={() => q.refetch()} />}
    <Table head={['Received', 'Summary', 'State', '']}>
      {q.data?.map((w) => <tr key={w.id} className="hover:bg-surface2/40"><Td className="whitespace-nowrap text-[13px] text-muted">{ago(w.received_at)}</Td><Td className="max-w-[420px] truncate font-mono text-[12.5px]">{w.summary}</Td><Td>{w.error ? <Badge tone="red">{w.error.slice(0, 40)}</Badge> : w.processed_at ? <Badge tone="green">processed</Badge> : <Badge tone="amber">pending</Badge>}</Td><Td className="text-right"><button className="btn btn-ghost btn-sm" onClick={() => replay.mutate(w.id)}><RotateCw className="h-3.5 w-3.5" /> Replay</button></Td></tr>)}
    </Table></>)
}
function Turns() {
  const q = useQuery({ queryKey: ['op-turns'], queryFn: () => ok(api.GET('/api/v1/operator/turns', { params: { query: { limit: 100 } } })), refetchInterval: 8_000 })
  return (<>{q.error && <ErrorNote error={q.error} retry={() => q.refetch()} />}
    <Table head={['When', 'Business', 'Intent', 'Model', 'Tokens', 'Latency', 'Cost', 'Checks']}>
      {q.data?.map((t) => <tr key={t.id} className="hover:bg-surface2/40"><Td className="whitespace-nowrap text-[13px] text-muted">{ago(t.created_at)}</Td><Td className="font-semibold">{t.business_name}</Td><Td><Badge tone="gray">{t.intent ?? '—'}</Badge></Td><Td className="font-mono text-[12.5px]">{t.model ?? '—'}</Td><Td className="tnum text-[13px]">{(t.input_tokens ?? 0) + (t.output_tokens ?? 0)}</Td><Td className="tnum text-[13px]">{t.latency_ms != null ? `${(t.latency_ms / 1000).toFixed(1)}s` : '—'}</Td><Td className="tnum text-[13px]">{inr(t.cost_inr.toFixed(3))}</Td><Td>{t.checks_failed ? <Badge tone="amber">{t.checks_failed} caught</Badge> : <span className="text-muted">ok</span>}</Td></tr>)}
    </Table>
    <p className="mt-2 text-[12.5px] text-muted">Decision metadata only: no customer message content is shown here.</p></>)
}
function PlatformBilling() {
  const toast = useToast(); const qc = useQueryClient()
  const sum = useQuery({ queryKey: ['op-billing'], queryFn: () => ok(api.GET('/api/v1/operator/billing')), refetchInterval: 30_000 })
  const open = useQuery({ queryKey: ['op-invoices'], queryFn: () => ok(api.GET('/api/v1/operator/invoices')), refetchInterval: 30_000 })
  const paid = useMutation({
    mutationFn: (id: string) => ok(api.POST('/api/v1/operator/invoices/{invoice_id}/mark-paid', { params: { path: { invoice_id: id } } })),
    onSuccess: () => { qc.invalidateQueries({ queryKey: ['op-invoices'] }); qc.invalidateQueries({ queryKey: ['op-billing'] }); toast('Marked as paid') }, onError: (e) => toast((e as Error).message, 'error'),
  })
  const rupees = (p: number) => '₹' + (p / 100).toLocaleString('en-IN', { maximumFractionDigits: 0 })
  const by = (sum.data?.subscriptions_by_status ?? {}) as Record<string, number>
  return (<div className="space-y-5">
    {sum.error && <ErrorNote error={sum.error} retry={() => sum.refetch()} />}
    {sum.data && <div className="grid gap-4 sm:grid-cols-2 lg:grid-cols-4">
      <Stat label="Monthly recurring revenue" value={rupees(Number(sum.data.mrr_paise))} icon={<CircleDollarSign className="h-4 w-4" />} />
      <Stat label="Collected this month" value={rupees(Number(sum.data.collected_this_month_paise))} icon={<CircleDollarSign className="h-4 w-4" />} tone="blue" />
      <Stat label="Outstanding" value={rupees(Number(sum.data.outstanding_paise))} sub={`${sum.data.open_invoices} open invoices`} icon={<Inbox className="h-4 w-4" />} tone="amber" />
      <Stat label="Subscriptions" value={Object.values(by).reduce((a, b) => a + b, 0)} sub={Object.entries(by).map(([k, v]) => `${v} ${k}`).join(' · ')} icon={<Building2 className="h-4 w-4" />} />
    </div>}
    <Table head={['Invoice', 'Business', 'Plan', 'Total', 'Due', '']} empty={<EmptyState title="No open invoices" body="Bank-transfer and UPI payments waiting to be confirmed appear here." />}>
      {open.data?.map((i) => <tr key={String(i.id)} className="hover:bg-surface2/40"><Td className="font-bold">{String(i.number)}</Td><Td>{String(i.business_name)}</Td><Td>{String(i.plan)}</Td><Td className="tnum">{rupees(Number(i.total_paise))}</Td><Td className="text-xs text-muted">{ago(String(i.due_at))}</Td>
        <Td><button className="btn btn-primary btn-sm" disabled={paid.isPending} onClick={() => paid.mutate(String(i.id))}>Mark paid</button></Td></tr>)}
    </Table></div>)
}
function Costs() {
  const q = useQuery({ queryKey: ['op-costs'], queryFn: () => ok(api.GET('/api/v1/operator/costs')), refetchInterval: 30_000 })
  return (<>{q.error && <ErrorNote error={q.error} retry={() => q.refetch()} />}
    <Table head={['Business', 'Conversations', 'Turns', 'Tokens', 'Cost', 'Per conversation']}>
      {q.data?.map((c) => <tr key={c.business_id} className="hover:bg-surface2/40"><Td className="font-bold">{c.business_name}</Td><Td className="tnum">{c.conversations}</Td><Td className="tnum">{c.turns}</Td><Td className="tnum">{c.tokens.toLocaleString('en-IN')}</Td><Td className="tnum">{inr(c.cost_inr.toFixed(2))}</Td><Td className="tnum">{c.cost_per_conversation_inr != null ? inr(c.cost_per_conversation_inr.toFixed(2)) : '—'}</Td></tr>)}
    </Table></>)
}

const loadPicture = async (id: string) => (await api.GET('/api/v1/operator/support/attachments/{attachment_id}', { params: { path: { attachment_id: id } }, parseAs: 'blob' })).data as Blob | undefined

function SupportQueue() {
  const toast = useToast(); const qc = useQueryClient()
  const [only, setOnly] = useState<'open' | 'all'>('open')
  const [openId, setOpenId] = useState<string | null>(null)
  const list = useQuery({ queryKey: ['op-support', only], queryFn: () => ok(api.GET('/api/v1/operator/support', { params: { query: only === 'open' ? { status: 'open' } : {} } })), refetchInterval: 15_000 })
  const one = useQuery({ enabled: !!openId, queryKey: ['op-support', 'one', openId], queryFn: () => ok(api.GET('/api/v1/operator/support/{ticket_id}', { params: { path: { ticket_id: openId! } } })), refetchInterval: 10_000 })
  const done = () => { qc.invalidateQueries({ queryKey: ['op-support'] }) }
  const answer = useMutation({ mutationFn: (body: string) => ok(api.POST('/api/v1/operator/support/{ticket_id}/messages', { params: { path: { ticket_id: openId! } }, body: { body } })), onSuccess: () => { done(); toast('Reply sent') }, onError: (e) => toast((e as Error).message, 'error') })
  const status = useMutation({ mutationFn: (st: 'open' | 'answered' | 'resolved') => ok(api.PUT('/api/v1/operator/support/{ticket_id}/status', { params: { path: { ticket_id: openId! } }, body: { status: st } })), onSuccess: done, onError: (e) => toast((e as Error).message, 'error') })
  const t = one.data
  return (
    <div className="grid gap-5 lg:grid-cols-[minmax(0,420px)_1fr]">
      <div className="space-y-3">
        <Segmented value={only} onChange={setOnly} options={[{ value: 'open', label: 'Waiting for support' }, { value: 'all', label: 'All tickets' }]} />
        {list.error && <ErrorNote error={list.error} retry={() => list.refetch()} />}
        {list.isLoading && <Skeleton className="h-32 rounded-2xl" />}
        {list.data?.length === 0 && <div className="card"><EmptyState title="Nothing waiting" body="New tickets from shops appear here the moment they are sent." /></div>}
        {list.data?.map((x) => (
          <button key={x.id} onClick={() => setOpenId(x.id)} className={`card card-pad w-full text-left transition hover:border-brand/40 ${openId === x.id ? 'border-brand bg-brand-soft/30' : ''}`}>
            <div className="flex items-start justify-between gap-2"><div className="min-w-0"><div className="truncate font-bold">#{x.number} · {x.subject}</div><div className="truncate text-[13px] text-muted">{x.business_name} · {x.category}</div></div><StatusBadge status={x.status} /></div>
            <div className="mt-1 truncate text-sm text-muted">{x.last_author === 'support' ? 'You: ' : ''}{x.last_message}</div>
          </button>))}
      </div>
      <div>
        {!openId && <div className="card"><EmptyState title="Pick a ticket" body="Read the thread, reply, or mark it sorted." /></div>}
        {openId && one.error && <ErrorNote error={one.error} retry={() => one.refetch()} />}
        {openId && t && (
          <section className="card card-pad space-y-4">
            <div className="flex flex-wrap items-start justify-between gap-3">
              <div><div className="text-xs font-bold uppercase tracking-wide text-muted">Ticket #{t.number} · {t.business_name} · {t.category}</div><h2 className="font-display text-xl font-bold">{t.subject}</h2></div>
              <div className="flex items-center gap-2"><StatusBadge status={t.status} />{t.status !== 'resolved' ? <button className="btn btn-outline btn-sm" onClick={() => status.mutate('resolved')}>Mark sorted</button> : <button className="btn btn-outline btn-sm" onClick={() => status.mutate('open')}>Reopen</button>}</div>
            </div>
            <Thread loadPicture={loadPicture} messages={t.messages} mine="support" busy={answer.isPending} onSend={(b) => answer.mutateAsync(b)} placeholder="Reply to the shop…" />
          </section>)}
      </div>
    </div>)
}

export default function Operator() {
  const [tab, setTab] = useState<Tab>('tenants')
  const alerts = useQuery({ queryKey: ['op-alerts', false], queryFn: () => ok(api.GET('/api/v1/operator/alerts', { params: { query: { resolved: false } } })), refetchInterval: 15_000 })
  const n = alerts.data?.length ?? 0
  const tabs = [
    { value: 'tenants' as const, label: <span className="inline-flex items-center gap-1.5"><Building2 className="h-4 w-4" />Tenants</span> },
    { value: 'alerts' as const, label: <span className="inline-flex items-center gap-1.5"><AlertOctagon className="h-4 w-4" />Alerts{n > 0 && <span className="rounded-full bg-danger px-1.5 text-[11px] font-bold leading-4 text-white">{n}</span>}</span> },
    { value: 'support' as const, label: <span className="inline-flex items-center gap-1.5"><LifeBuoy className="h-4 w-4" />Support</span> },
    { value: 'queues' as const, label: <span className="inline-flex items-center gap-1.5"><Activity className="h-4 w-4" />Queues</span> },
    { value: 'webhooks' as const, label: <span className="inline-flex items-center gap-1.5"><Webhook className="h-4 w-4" />Webhooks</span> },
    { value: 'billing' as const, label: <span className="inline-flex items-center gap-1.5"><CircleDollarSign className="h-4 w-4" />Billing</span> }, { value: 'turns' as const, label: 'AI turns' }, { value: 'costs' as const, label: <span className="inline-flex items-center gap-1.5"><CircleDollarSign className="h-4 w-4" />Costs</span> },
  ]
  return (
    <div className="mx-auto max-w-[1240px] space-y-5 px-4 py-6 lg:px-8 lg:py-8">
      <div><h1 className="text-[28px] font-extrabold">Shops &amp; support</h1><p className="text-[15px] text-muted">Every business on the platform, the alerts and support tickets, and the plumbing underneath.</p></div>
      <div className="-mx-4 overflow-x-auto px-4"><Segmented value={tab} onChange={setTab} options={tabs} className="w-max" /></div>
      {tab === 'tenants' && <Tenants />}{tab === 'alerts' && <Alerts />}{tab === 'support' && <SupportQueue />}{tab === 'queues' && <Queues />}{tab === 'webhooks' && <Webhooks />}{tab === 'turns' && <Turns />}{tab === 'costs' && <Costs />}{tab === 'billing' && <PlatformBilling />}
    </div>
  )
}
