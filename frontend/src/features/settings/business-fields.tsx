/* The business's own fields, shared by onboarding and Settings so both ask the same way: the hours editor, the two text boxes and payment modes.
   What the business writes is stored as typed: no AI rewrites it. */
import { Check, Copy } from 'lucide-react'
import { Field, Switch } from '@/ui'
import { tr } from '@/i18n/tr'
import { cx } from '@/lib/format'

export const DAYS = [['mon', 'Monday'], ['tue', 'Tuesday'], ['wed', 'Wednesday'], ['thu', 'Thursday'], ['fri', 'Friday'], ['sat', 'Saturday'], ['sun', 'Sunday']] as const

export function parseHours(h: unknown): Record<string, { open: boolean; from: string; to: string }> {
  const o = (h && typeof h === 'object' ? h : {}) as Record<string, string>
  return Object.fromEntries(DAYS.map(([k]) => { const v = o[k] ?? '10:00-20:00'; const m = /^(\d\d:\d\d)-(\d\d:\d\d)$/.exec(v); return [k, { open: v !== 'closed' && !!m, from: m?.[1] ?? '10:00', to: m?.[2] ?? '20:00' }] }))
}
export type DayHours = Record<string, { open: boolean; from: string; to: string }>
const PRESETS: { label: string; open: readonly string[] }[] = [
  { label: 'Every day', open: ['mon', 'tue', 'wed', 'thu', 'fri', 'sat', 'sun'] },
  { label: 'Mon–Sat', open: ['mon', 'tue', 'wed', 'thu', 'fri', 'sat'] },
  { label: 'Mon–Fri', open: ['mon', 'tue', 'wed', 'thu', 'fri'] },
]
/** Opening hours: presets for the common week, steady rows (a closed day dims instead of changing shape), and copy-to-all. */
export function HoursEditor({ hours, setHours, errs, canEdit }: { hours: DayHours; setHours: (f: (h: DayHours) => DayHours) => void; errs: Record<string, string | undefined>; canEdit: boolean }) {
  const set = (k: string, patch: Partial<DayHours[string]>) => setHours((h) => ({ ...h, [k]: { ...h[k], ...patch } }))
  const firstOpen = DAYS.map(([k]) => hours[k]).find((d) => d.open) ?? hours.mon
  const usePreset = (open: readonly string[]) => setHours((h) => Object.fromEntries(DAYS.map(([k]) => [k, { ...h[k], open: open.includes(k), ...(open.includes(k) ? { from: firstOpen.from, to: firstOpen.to } : {}) }])) as DayHours)
  const copyToAll = (k: string) => setHours((h) => Object.fromEntries(DAYS.map(([d]) => [d, h[d].open ? { ...h[d], from: h[k].from, to: h[k].to } : h[d]])) as DayHours)
  const same = DAYS.every(([k]) => !hours[k].open || (hours[k].from === firstOpen.from && hours[k].to === firstOpen.to))
  return (
    <div>
      {canEdit && <div className="mb-3 flex flex-wrap items-center gap-2"><span className="text-[13px] font-semibold text-muted">{tr('Quick set')}</span>{PRESETS.map((p) => <button key={p.label} type="button" className="chip" onClick={() => usePreset(p.open)}>{tr(p.label)}</button>)}</div>}
      <ul className="divide-y divide-line/60">
        {DAYS.map(([k, label]) => {
          const d = hours[k]
          return (
            <li key={k} className="py-3">
              <div className="grid grid-cols-[1fr_auto] items-center gap-x-3 gap-y-2 sm:grid-cols-[112px_auto_1fr_auto]">
                <div className={cx('text-sm font-semibold transition-colors', !d.open && 'text-muted')}>{tr(label)}</div>
                <Switch checked={d.open} onChange={(v) => set(k, { open: v })} label={tr('{label} open', { label })} disabled={!canEdit} />
                <div className={cx('col-span-2 flex items-center gap-2 transition-opacity duration-200 sm:col-span-1', !d.open && 'pointer-events-none opacity-40')} aria-hidden={!d.open}>
                  <input type="time" className="input min-w-0 flex-1 sm:!w-[132px] sm:flex-none" value={d.from} disabled={!canEdit || !d.open} aria-label={tr('{label} opens', { label })} onChange={(e) => set(k, { from: e.target.value })} />
                  <span className="text-muted">{tr('to')}</span>
                  <input type="time" className="input min-w-0 flex-1 sm:!w-[132px] sm:flex-none" value={d.to} disabled={!canEdit || !d.open} aria-label={tr('{label} closes', { label })} onChange={(e) => set(k, { to: e.target.value })} />
                </div>
                <div className="hidden w-9 justify-end sm:flex">{canEdit && d.open && !same && <button type="button" className="btn btn-ghost btn-icon" title={tr('Use these times on every open day')} aria-label={tr('Use {label} times on every open day', { label })} onClick={() => copyToAll(k)}><Copy className="h-4 w-4" /></button>}</div>
              </div>
              {!d.open && <div className="mt-1 text-[13px] text-muted">{tr('Closed')}</div>}
              {errs[k] && <p role="alert" className="mt-1.5 text-sm font-medium text-danger">{errs[k]}</p>}
            </li>)
        })}
      </ul>
    </div>
  )
}


/** An open day needs both times, and it must close after it opens. */
export function hoursErrors(hours: DayHours): Record<string, string | undefined> {
  return Object.fromEntries(DAYS.map(([k]) => [k, !hours[k].open ? undefined : !hours[k].from || !hours[k].to ? tr('Set both times') : hours[k].to <= hours[k].from ? tr('Closing time must be after opening time') : undefined]))
}
/** What is stored: {"mon": "10:00-20:00", ..., "sun": "closed", "appointment_only": true}. */
export function hoursPayload(h: DayHours, appointmentOnly = false): Record<string, string | boolean> {
  return { ...Object.fromEntries(DAYS.map(([k]) => [k, h[k].open ? `${h[k].from}-${h[k].to}` : 'closed'])), ...(appointmentOnly ? { appointment_only: true } : {}) }
}

export const PAY_MODES = ['UPI', 'Cash', 'Cards', 'Bank transfer', 'Payment link', 'Cash on delivery', 'EMI']
/** Payment modes as tap-to-pick chips; a mode saved earlier that is not in the list stays shown and can be removed. */
export function PayChips({ value, onChange }: { value: string[]; onChange: (v: string[]) => void }) {
  const all = [...PAY_MODES, ...value.filter((m) => !PAY_MODES.includes(m))]
  return <div className="flex flex-wrap gap-2">{all.map((m) => <button type="button" key={m} aria-pressed={value.includes(m)} className={cx('chip', value.includes(m) && 'chip-active')} onClick={() => onChange(value.includes(m) ? value.filter((x) => x !== m) : [...value, m])}>{value.includes(m) && <Check className="mr-1 inline h-3.5 w-3.5" />}{tr(m)}</button>)}</div>
}

const PROMPTS = ['Delivery or home visits', 'Booking', 'Returns and cancellations', 'Offers you run', 'What customers often ask']
/** The short description and the large "everything else" box. */
export function AboutFields({ about, setAbout, details, setDetails }: { about: string; setAbout: (v: string) => void; details: string; setDetails: (v: string) => void }) {
  return (<>
    <Field label={tr('About your business')} hint={tr('One or two lines: what you do and for whom')}><textarea maxLength={300} rows={2} className="textarea" value={about} onChange={(e) => setAbout(e.target.value)} placeholder={tr('What you do and for whom')} /></Field>
    <Field label={tr('Everything else customers should know')} hint={tr('Write it the way you would explain it to a new staff member, in any language. The more you write, the better the assistant answers.')}>
      <textarea maxLength={8000} className="textarea min-h-[240px] leading-relaxed" value={details} onChange={(e) => setDetails(e.target.value)} placeholder={tr('Delivery, booking, returns, offers, what customers often ask…')} />
      <div className="mt-2 flex flex-wrap gap-1.5">{PROMPTS.map((t) => <span key={t} className="rounded-full bg-surface2 px-2.5 py-0.5 text-[12px] text-muted">{tr(t)}</span>)}</div>
    </Field>
  </>)
}
