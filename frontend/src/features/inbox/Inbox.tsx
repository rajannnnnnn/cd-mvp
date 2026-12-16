import { useState } from 'react'
import { Link } from 'react-router-dom'
import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query'
import { AlertTriangle, Check, CircleHelp, ClipboardCheck, ExternalLink, Hand, IndianRupee, ShoppingBag, CalendarClock, X } from 'lucide-react'
import { api, ok, type Schemas } from '@/api/client'
import { useT } from '@/i18n'
import { Avatar, Badge, Confirm, EmptyState, ErrorNote, Modal, Spinner, useToast } from '@/ui'
import { ago, inr } from '@/lib/format'
import { HANDOFF_LABEL, HANDOFF_TONE } from '@/lib/stages'
import { tr } from '@/i18n/tr'
import { CardListSkeleton } from '@/ui/skeletons'
import { clearDraftGroup, useDraft } from '@/lib/drafts'

function useRefresh() {
  const qc = useQueryClient()
  return () => { for (const k of ['handoffs', 'deals', 'gaps', 'metrics', 'conversations']) qc.invalidateQueries({ queryKey: [k] }) }
}

const WHO: Record<string, string> = { customer: 'Customer', ai: 'AI', owner: 'You', system: 'System' }

/** One chat that needs you: why (its categories), whether the AI stepped back, and the conversation around that moment, then "+N more". */
function HandoffCard({ h, onDone, busy }: { h: Schemas['HandoffOut']; onDone: () => void; busy: boolean }) {
  const full = h.kind === 'full'
  return (
    <div className={`card card-pad ${full ? 'border-l-4 border-l-danger' : ''}`}>
      <div className="flex flex-wrap items-start gap-3">
        <Avatar name={h.customer.name ?? h.customer.phone} size={40} />
        <div className="min-w-0 flex-1">
          <div className="flex flex-wrap items-center gap-2">
            <span className="font-bold">{h.customer.name ?? h.customer.phone}</span>
            <Badge tone={full ? 'red' : 'blue'}>{full ? tr('Waiting for you: the AI stepped back') : tr('For your information: the AI is still helping')}</Badge>
            <span className="text-xs text-muted">{ago(h.created_at)}</span>
          </div>
          <div className="mt-1.5 flex flex-wrap gap-1.5">
            {h.reasons.map((r) => <Badge key={r} tone={HANDOFF_TONE[r] ?? 'amber'}>{tr(HANDOFF_LABEL[r] ?? r)}</Badge>)}
          </div>
        </div>
      </div>
      {h.excerpt.length > 0 && (
        <ol className="mt-3 space-y-1.5 rounded-xl bg-surface2 px-3 py-2.5 text-sm" aria-label={tr('The conversation when it was raised')}>
          {h.excerpt.map((e, i) => (
            <li key={i} className="flex gap-2">
              <span className={`w-[68px] shrink-0 font-semibold ${e.who === 'customer' ? 'text-ink' : 'text-muted'}`}>{tr(WHO[e.who] ?? e.who)}:</span>
              <span className={`min-w-0 break-words ${e.who === 'customer' ? '' : 'text-muted'}`}>{e.text}</span>
            </li>
          ))}
          {h.more_after > 0 && (
            <li><Link to={`/chats/${h.conversation_id}`} className="text-[13px] font-semibold text-brand hover:underline">{tr('+{n} more since then', { n: h.more_after })}</Link></li>
          )}
        </ol>
      )}
      {h.note && !h.excerpt.some((e) => h.note!.includes(e.text) || e.text.includes(h.note!)) && <p className="mt-2 text-sm text-muted">{h.note}</p>}
      <div className="mt-3 flex gap-2">
        <Link to={`/chats/${h.conversation_id}`} className="btn btn-primary btn-sm flex-1 sm:flex-none"><ExternalLink className="h-3.5 w-3.5" /> {full ? tr('Reply now') : tr('Open chat')}</Link>
        <button className="btn btn-outline btn-sm flex-1 sm:flex-none" disabled={busy} onClick={onDone}><Check className="h-3.5 w-3.5" /> {tr('Handled')}</button>
      </div>
    </div>
  )
}

/** The chats given, newest first within their group. */
function Handoffs({ only }: { only: (h: Schemas['HandoffOut']) => boolean }) {
  const toast = useToast(); const refresh = useRefresh()
  const q = useQuery({ queryKey: ['handoffs', 'open', 'all'], queryFn: () => ok(api.GET('/api/v1/handoffs', { params: { query: { status: 'open', limit: 100 } } })) })
  const resolve = useMutation({ mutationFn: (id: string) => ok(api.POST('/api/v1/handoffs/{handoff_id}/resolve', { params: { path: { handoff_id: id } } })), onSuccess: () => { refresh(); toast(tr('Marked as handled')) }, onError: (e) => toast((e as Error).message, 'error') })
  const shown = (q.data ?? []).filter(only)
  if (!shown.length) return null
  return <div className="space-y-3">{shown.map((h) => <HandoffCard key={h.conversation_id} h={h} busy={resolve.isPending} onDone={() => resolve.mutate(h.id)} />)}</div>
}

function Deals() {
  const toast = useToast(); const refresh = useRefresh()
  const [lost, setLost] = useState<Schemas['DealOut'] | null>(null)
  const q = useQuery({ queryKey: ['deals', 'pending', 'all'], queryFn: () => ok(api.GET('/api/v1/deals', { params: { query: { status: 'pending', limit: 100 } } })) })
  const close = useMutation({
    mutationFn: (v: { id: string; status: 'won' | 'lost' }) => ok(api.POST('/api/v1/deals/{deal_id}/close', { params: { path: { deal_id: v.id } }, body: { status: v.status } })),
    onSuccess: (_d, v) => { refresh(); setLost(null); toast(v.status === 'won' ? tr('Order confirmed') : tr('Marked as lost')) }, onError: (e) => toast((e as Error).message, 'error'),
  })
  if (q.isLoading) return <CardListSkeleton count={3} />
  if (q.error) return <ErrorNote error={q.error} retry={() => q.refetch()} />
  if (!q.data?.length) return null
  return (
    <div className="space-y-3">
      {q.data.map((d: Schemas['DealOut']) => {
        const items = (d.items as any[]) ?? []
        const det = (d.details ?? {}) as Record<string, any>
        return (
          <div key={d.id} className="card card-pad">
            <div className="flex flex-wrap items-start gap-4">
              <span className={`grid h-11 w-11 place-items-center rounded-xl ${d.kind === 'order' ? 'bg-brand-soft text-brand-ink' : 'bg-info-soft text-info'}`}>{d.kind === 'order' ? <ShoppingBag className="h-5 w-5" /> : <CalendarClock className="h-5 w-5" />}</span>
              <div className="min-w-0 flex-1">
                <div className="flex flex-wrap items-center gap-2"><span className="font-bold">{d.customer ? (d.customer.name ?? d.customer.phone) : tr('Earlier customer')}</span><Badge tone={d.kind === 'order' ? 'green' : 'blue'}>{d.kind === 'order' ? tr('Order') : tr('Visit')}</Badge>{det.big_order && <Badge tone="amber">{tr('Big order')}</Badge>}<span className="text-xs text-muted">{ago(d.created_at)}</span></div>
                {items.length > 0 && <ul className="mt-2 space-y-0.5 text-sm">{items.map((it, i) => <li key={i} className="flex justify-between gap-4"><span>{it.qty ?? 1} × {it.name}{it.variant && it.variant !== 'Standard' ? ` (${it.variant})` : ''}</span>{it.agreed_price && <span className="tnum text-muted">{inr(it.agreed_price)}</span>}</li>)}</ul>}
                <div className="mt-2 flex flex-wrap gap-x-4 gap-y-1 text-sm text-muted">
                  {det.address && <span>📍 {String(det.address)}</span>}
                  {(det.time || det.when) && <span>🕒 {String(det.time ?? det.when)}</span>}
                  {det.notes && <span>📝 {String(det.notes)}</span>}
                </div>
              </div>
              <div className="text-right">{d.value && <div className="text-xl font-extrabold tnum">{inr(d.value)}</div>}</div>
            </div>
            <div className="mt-4 flex flex-wrap gap-2 border-t border-line/60 pt-3">
              <button className="btn btn-primary btn-sm" disabled={close.isPending} onClick={() => close.mutate({ id: d.id, status: 'won' })}>{close.isPending ? <Spinner /> : <Check className="h-3.5 w-3.5" />} {tr('Confirm')} {d.kind}</button>
              <button className="btn btn-outline btn-sm" onClick={() => setLost(d)}><X className="h-3.5 w-3.5" /> {tr('Didn’t happen')}</button>
              {d.conversation_id && <Link to={`/chats/${d.conversation_id}`} className="btn btn-ghost btn-sm ml-auto"><ExternalLink className="h-3.5 w-3.5" /> {tr('Open chat')}</Link>}
            </div>
          </div>
        )
      })}
      <Confirm open={!!lost} title={tr('Mark this as not happening?')} body={tr('The customer won’t be counted as a sale.')} confirmLabel={tr('Mark lost')} danger busy={close.isPending} onClose={() => setLost(null)} onConfirm={() => lost && close.mutate({ id: lost.id, status: 'lost' })} />
    </div>
  )
}

function Gaps() {
  const toast = useToast(); const refresh = useRefresh()
  const [target, setTarget] = useState<Schemas['GapOut'] | null>(null)
  const [answer, setAnswer] = useDraft(target ? `inbox.answer.${target.id}` : null, '')
  const q = useQuery({ queryKey: ['gaps', 'open', 'all'], queryFn: () => ok(api.GET('/api/v1/knowledge-gaps', { params: { query: { status: 'open' } } })) })
  const send = useMutation({
    mutationFn: (v: { id: string; answer: string }) => ok(api.POST('/api/v1/knowledge-gaps/{gap_id}/answer', { params: { path: { gap_id: v.id } }, body: { answer: v.answer, confirm: true } })),
    onSuccess: async () => { if (target) { await clearChat(target.conversation_id); clearDraftGroup(`inbox.answer.${target.id}`) } refresh(); setTarget(null); toast(tr('Saved. The AI will use this from now on.')) }, onError: (e) => toast((e as Error).message, 'error'),
  })
  const handoffs = useQuery({ queryKey: ['handoffs', 'open', 'all'], queryFn: () => ok(api.GET('/api/v1/handoffs', { params: { query: { status: 'open', limit: 100 } } })) })
  const clearChat = async (conv: string | null | undefined) => {      // the same question was also a hand-over in that chat: it is handled too
    const h = (handoffs.data ?? []).find((x) => x.conversation_id === conv && x.category === 'question')
    if (h) await ok(api.POST('/api/v1/handoffs/{handoff_id}/resolve', { params: { path: { handoff_id: h.id } } })).catch(() => undefined)
  }
  const dismiss = useMutation({ mutationFn: async (g: Schemas['GapOut']) => { await ok(api.POST('/api/v1/knowledge-gaps/{gap_id}/dismiss', { params: { path: { gap_id: g.id } } })); await clearChat(g.conversation_id) }, onSuccess: () => { refresh(); toast(tr('Dismissed')) } })
  if (q.isLoading) return <CardListSkeleton count={3} />
  if (q.error) return <ErrorNote error={q.error} retry={() => q.refetch()} />
  if (!q.data?.length) return null
  return (
    <div className="space-y-3">
      {q.data.map((g: Schemas['GapOut']) => (
        <div key={g.id} className="card card-pad flex flex-wrap items-center gap-4">
          <span className="grid h-11 w-11 place-items-center rounded-xl bg-info-soft text-info"><CircleHelp className="h-5 w-5" /></span>
          <div className="min-w-0 flex-1"><p className="font-semibold">“{g.question}”</p><p className="text-xs text-muted">{tr('Asked')} {ago(g.created_at)}</p></div>
          <div className="flex gap-2"><button className="btn btn-primary btn-sm" onClick={() => { setTarget(g) }}>{tr('Answer')}</button><button className="btn btn-ghost btn-sm" onClick={() => dismiss.mutate(g)}>{tr('Dismiss')}</button>{g.conversation_id && <Link to={`/chats/${g.conversation_id}`} className="btn btn-ghost btn-sm"><ExternalLink className="h-3.5 w-3.5" /> {tr('Open chat')}</Link>}</div>
        </div>
      ))}
      <Modal open={!!target} onClose={() => setTarget(null)} title={tr('Teach the assistant')}
        footer={<><button className="btn btn-ghost" onClick={() => setTarget(null)}>{tr('Cancel')}</button><button className="btn btn-primary" disabled={!answer.trim() || send.isPending} onClick={() => target && send.mutate({ id: target.id, answer: answer.trim() })}>{send.isPending ? <Spinner /> : <ClipboardCheck className="h-4 w-4" />} {tr('Save as a business fact')}</button></>}>
        <p className="rounded-xl bg-surface2 px-3 py-2 text-sm font-medium">“{target?.question}”</p>
        <label className="mt-4 block text-sm font-semibold">{tr('Your answer')}<span aria-hidden="true" className="ml-0.5 font-bold text-danger"> *</span></label>
        <textarea aria-required maxLength={1000} className="textarea mt-1.5 min-h-[110px]" value={answer} onChange={(e) => setAnswer(e.target.value)} placeholder={tr('Your answer')} autoFocus />
        <p className="mt-2 text-xs text-muted">{tr('This becomes a fact the assistant may tell any customer. Don’t include prices you want to keep private.')}</p>
      </Modal>
    </div>
  )
}

/** What the owner has to DO, not where the item came from (ADR 0089). A chat sits in the group of its most important reason. */
type Action = 'reply' | 'price' | 'confirm' | 'question' | 'problem'
const ACTIONS: { value: Action; label: string; sub: string; Icon: typeof Hand }[] = [
  { value: 'reply', label: 'Reply to a customer', sub: 'They asked for you or complained. The assistant has stepped back until you reply.', Icon: Hand },
  { value: 'price', label: 'Decide a price', sub: 'A price only you can give, or a big order. The assistant keeps talking meanwhile.', Icon: IndianRupee },
  { value: 'confirm', label: 'Confirm orders and bookings', sub: 'The customer agreed. Mark each one as done or not.', Icon: ShoppingBag },
  { value: 'question', label: 'Answer a question', sub: 'Something the assistant could not answer. Answer once and it knows from then on.', Icon: CircleHelp },
  { value: 'problem', label: 'Check a problem', sub: 'A reply could not be sent, or something else went wrong.', Icon: AlertTriangle },
]
// the agent files every hand-over under the owner's task (handoffs/service.py CATEGORY): reply | price | question | problem
// (older servers still send their earlier names: wants_you, complaint, big_order, other)
const OLD: Record<string, Action> = { wants_you: 'reply', complaint: 'reply', big_order: 'price', other: 'problem' }
const actionOf = (h: Schemas['HandoffOut']): Action => (['reply', 'price', 'question', 'problem'] as string[]).includes(h.category) ? h.category as Action : OLD[h.category] ?? 'problem'

/** "All" first, then only the groups that have something in them. "All" shows every non-empty group, one under the other. */
export default function Inbox() {
  const { t } = useT()
  const [tab, setTab] = useState<'all' | Action>('all')
  const qs = {
    handoffs: useQuery({ queryKey: ['handoffs', 'open', 'all'], queryFn: () => ok(api.GET('/api/v1/handoffs', { params: { query: { status: 'open', limit: 100 } } })) }),
    deals: useQuery({ queryKey: ['deals', 'pending', 'all'], queryFn: () => ok(api.GET('/api/v1/deals', { params: { query: { status: 'pending', limit: 100 } } })) }),
    gaps: useQuery({ queryKey: ['gaps', 'open', 'all'], queryFn: () => ok(api.GET('/api/v1/knowledge-gaps', { params: { query: { status: 'open' } } })) }),
  }
  const gapChats = new Set((qs.gaps.data ?? []).map((g) => g.conversation_id).filter(Boolean) as string[])
  const hs = (qs.handoffs.data ?? []).filter((h) => !(actionOf(h) === 'question' && gapChats.has(h.conversation_id)))
  const counts: Record<Action, number> = {
    reply: hs.filter((h) => actionOf(h) === 'reply').length, price: hs.filter((h) => actionOf(h) === 'price').length,
    confirm: qs.deals.data?.length ?? 0, question: hs.filter((h) => actionOf(h) === 'question').length + (qs.gaps.data?.length ?? 0),
    problem: hs.filter((h) => actionOf(h) === 'problem').length,
  }
  const loading = qs.handoffs.isLoading || qs.deals.isLoading || qs.gaps.isLoading
  const failed = qs.handoffs.error || qs.deals.error || qs.gaps.error
  const present = ACTIONS.filter((a) => counts[a.value] > 0)
  const total = present.reduce((n, a) => n + counts[a.value], 0)
  const view: 'all' | Action = tab !== 'all' && counts[tab] > 0 ? tab : 'all'      // a group that became empty falls back to All
  const body = (a: Action) => a === 'confirm' ? <Deals />
    : a === 'question' ? <><Handoffs only={(h) => actionOf(h) === 'question' && !gapChats.has(h.conversation_id)} /><Gaps /></>
    : <Handoffs only={(h) => actionOf(h) === a} />
  return (
    <div className="page">
      <div><h1 className="text-[28px] font-extrabold">{t('nav.inbox', 'For you')}</h1><p className="text-[15px] text-muted">{tr('Things only you can do. The assistant keeps everything else moving.')}</p></div>
      {loading ? <CardListSkeleton count={3} /> : failed && !total ? <ErrorNote error={failed} retry={() => { qs.handoffs.refetch(); qs.deals.refetch(); qs.gaps.refetch() }} /> : total === 0 ? (
        <div className="card"><EmptyState icon={<Check className="h-6 w-6" />} title={tr('You are all caught up')} body={tr('Customers who want you, prices to decide, orders to confirm and questions to answer will show up here.')} /></div>
      ) : (<>
        <div className="flex flex-wrap gap-2" role="tablist" aria-label={tr('Show')}>
          {[{ value: 'all' as const, label: 'All', n: total }, ...present.map((a) => ({ value: a.value, label: a.label, n: counts[a.value] }))].map((o) => (
            <button key={o.value} type="button" role="tab" aria-selected={view === o.value} onClick={() => setTab(o.value)} className={`chip ${view === o.value ? 'chip-active' : ''}`}>
              {tr(o.label)} <span className="ml-1 font-bold tnum">{o.n}</span>
            </button>))}
        </div>
        {(view === 'all' ? present : present.filter((a) => a.value === view)).map((a) => (
          <section key={a.value} className="space-y-3">
            <div>
              <h2 className="flex items-center gap-2 font-display text-lg font-bold"><a.Icon className="h-5 w-5 text-muted" />{tr(a.label)}<span className="rounded-full bg-surface2 px-2 py-0.5 text-xs font-bold tnum text-muted">{counts[a.value]}</span></h2>
              <p className="text-[13px] text-muted">{tr(a.sub)}</p>
            </div>
            {body(a.value)}
          </section>))}
      </>)}
    </div>
  )
}
