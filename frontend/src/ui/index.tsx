import { cloneElement, createContext, isValidElement, useCallback, useContext, useEffect, useId, useMemo, useRef, useState, type ReactElement, type ReactNode } from 'react'
import { createPortal } from 'react-dom'
import { Check, CheckCheck, ChevronDown, Loader2, MoreVertical, Search, X, AlertTriangle, Info, CheckCircle2 } from 'lucide-react'
import { cx, initials } from '@/lib/format'
import { tr } from '@/i18n/tr'

/* ---------------------------------------------------------------- brand */
export function Logo({ size = 32, wordmark = true, light = false }: { size?: number; wordmark?: boolean; light?: boolean }) {
  return (
    <span className="inline-flex items-center gap-2.5">
      <svg width={size} height={size} viewBox="0 0 40 40" aria-hidden>
        <defs><linearGradient id="lg" x1="0" y1="0" x2="1" y2="1"><stop offset="0" stopColor="#12B76A" /><stop offset="1" stopColor="#067647" /></linearGradient></defs>
        <rect width="40" height="40" rx="12" fill="url(#lg)" />
        <path d="M11 13.5A3.5 3.5 0 0 1 14.5 10h11A3.5 3.5 0 0 1 29 13.5v7a3.5 3.5 0 0 1-3.5 3.5H18l-5 4.2V24a3.5 3.5 0 0 1-2-3.1v-7.4Z" fill="#fff" />
        <path d="m15.2 17.4 2.6 2.6 5.2-5.4" fill="none" stroke="#067647" strokeWidth="2.2" strokeLinecap="round" strokeLinejoin="round" />
      </svg>
      {wordmark && <span className={cx('font-display text-[19px] font-extrabold tracking-tight', light ? 'text-white' : 'text-ink')}>{tr('ChatDeal')}</span>}
    </span>
  )
}

/* ---------------------------------------------------------------- basics */
export function Avatar({ name, size = 40, tone }: { name?: string | null; size?: number; tone?: string }) {
  const hue = useMemo(() => { let h = 0; for (const ch of name || '?') h = (h * 31 + ch.charCodeAt(0)) % 360; return h }, [name])
  return (
    <span className="grid shrink-0 place-items-center rounded-full font-semibold text-white select-none" aria-hidden
      style={{ width: size, height: size, fontSize: size * 0.38, background: tone ?? `linear-gradient(135deg, hsl(${hue} 55% 48%), hsl(${(hue + 40) % 360} 60% 38%))` }}>
      {initials(name)}
    </span>
  )
}
export const Spinner = ({ className }: { className?: string }) => <Loader2 className={cx('animate-spin', className ?? 'h-4 w-4')} aria-label={tr('Loading')} />
export const Skeleton = ({ className }: { className?: string }) => <div className={cx('skeleton', className)} />

export function Badge({ tone = 'gray', children, dot }: { tone?: 'green' | 'amber' | 'red' | 'blue' | 'gray'; children: ReactNode; dot?: boolean }) {
  return <span className={cx('badge', `badge-${tone}`)}>{dot && <span className="h-1.5 w-1.5 rounded-full bg-current" />}{children}</span>
}

export function Switch({ checked, onChange, label, disabled, size = 'md' }: { checked: boolean; onChange: (v: boolean) => void; label?: string; disabled?: boolean; size?: 'md' | 'lg' }) {
  const lg = size === 'lg'
  return (
    <button type="button" role="switch" aria-checked={checked} aria-label={label} disabled={disabled} onClick={() => onChange(!checked)}
      className={cx('relative shrink-0 rounded-full transition-colors disabled:opacity-50', checked ? 'bg-brand' : 'bg-line', lg ? 'h-9 w-16' : 'h-6 w-11')}>
      <span className={cx('absolute top-1 rounded-full bg-white shadow transition-all', lg ? 'h-7 w-7' : 'h-4 w-4', checked ? (lg ? 'left-8' : 'left-6') : 'left-1')} />
    </button>
  )
}

interface FieldCtx { id: string; described?: string; invalid: boolean; required: boolean }
const FieldContext = createContext<FieldCtx | null>(null)
/** For input components placed inside a <Field>: the id, description, invalid and required attributes the field wants on its control. */
export function useFieldProps(): Record<string, unknown> {
  const c = useContext(FieldContext)
  return c ? { id: c.id, 'aria-describedby': c.described, 'aria-invalid': c.invalid || undefined, 'aria-required': c.required || undefined } : {}
}

/** A labelled form field. `required` adds the red asterisk and marks the control for screen readers; `error` shows the message under the control and outlines it.
 *  Children: a plain input, select or textarea, or a component marked `fieldControl` (it reads useFieldProps). */
/** An (i) button: the explanation opens in a small popup instead of sitting under the field. Closes on outside tap, Escape or a second tap. */
export function InfoTip({ text, label }: { text: string; label?: string }) {
  const [open, setOpen] = useState(false)
  const root = useRef<HTMLSpanElement>(null)
  useEffect(() => {
    if (!open) return
    const away = (e: Event) => { if (!root.current?.contains(e.target as Node)) setOpen(false) }
    const esc = (e: KeyboardEvent) => { if (e.key === 'Escape') setOpen(false) }
    document.addEventListener('pointerdown', away); document.addEventListener('keydown', esc)
    return () => { document.removeEventListener('pointerdown', away); document.removeEventListener('keydown', esc) }
  }, [open])
  return (
    <span ref={root} className="relative inline-flex align-middle">
      <button type="button" aria-label={label ?? tr('More information')} aria-expanded={open} onClick={() => setOpen((o) => !o)}
        className="grid h-6 w-6 place-items-center rounded-full text-muted transition hover:bg-surface2 hover:text-ink"><Info className="h-4 w-4" /></button>
      {open && <span role="note" className="absolute left-0 top-full z-30 mt-1.5 w-[min(280px,80vw)] rounded-xl border border-line bg-surface p-3 text-left text-[13px] font-normal normal-case leading-relaxed text-ink shadow-pop">{text}</span>}
    </span>
  )
}

/** Short tags such as "Optional" or "Private" stay next to the field; longer explanations go behind the (i) button. */
const SHORT_HINT = 20

export function Field({ label, hint, error, required, children, className }: { label?: string; hint?: string; error?: string | null; required?: boolean; children: ReactNode; className?: string }) {
  const id = useId()
  // A single form control gets the label as its accessible name; composite content is a labelled group.
  const host = isValidElement(children) && typeof children.type === 'string' && ['input', 'select', 'textarea'].includes(children.type)
  const custom = isValidElement(children) && typeof children.type !== 'string' && (children.type as { fieldControl?: boolean }).fieldControl === true
  const control = host || custom
  const described = error ? `${id}-err` : hint ? `${id}-hint` : undefined
  const tip = !!hint && !!label && hint.length > SHORT_HINT       // the explanation sits behind (i); the text stays in the page for screen readers
  const ctx: FieldCtx = { id, described, invalid: !!error, required: !!required }
  return (
    <div className={className}>
      {label && <div className="mb-1.5 flex items-center gap-1"><label className="field-label !mb-0" id={`${id}-label`} htmlFor={control ? id : undefined}>{label}{required && <span aria-hidden="true" className="ml-0.5 font-bold text-danger"> *</span>}</label>{tip && <InfoTip text={hint!} label={tr('More about {name}', { name: label })} />}</div>}
      {host ? cloneElement(children as ReactElement<any>, { id, 'aria-describedby': described, 'aria-invalid': error ? true : undefined, 'aria-required': required || undefined })
        : custom ? <FieldContext.Provider value={ctx}>{children}</FieldContext.Provider>
        : <div role="group" aria-labelledby={label ? `${id}-label` : undefined} aria-required={required || undefined}>{children}</div>}
      {error ? <p id={`${id}-err`} role="alert" className="mt-1 text-xs font-medium text-danger">{error}</p> : hint ? <p id={`${id}-hint`} className={tip ? 'sr-only' : 'field-hint'}>{hint}</p> : null}
    </div>
  )
}

/** Moves the keyboard focus to the first field marked invalid inside `root` and scrolls it into view. */
export function focusFirstInvalid(root: ParentNode | null | undefined) {
  const el = root?.querySelector<HTMLElement>('[aria-invalid="true"]')
  if (el) { el.scrollIntoView({ block: 'center', behavior: 'smooth' }); el.focus({ preventScroll: true }) }
}

export function Segmented<T extends string>({ value, onChange, options, className, full }: { value: T; onChange: (v: T) => void; options: { value: T; label: ReactNode }[]; className?: string; full?: boolean }) {
  return (
    <div role="tablist" className={cx('rounded-xl bg-surface2 p-1', full ? 'flex min-h-[44px] w-full' : 'inline-flex', className)}>
      {options.map((o) => (
        <button type="button" key={o.value} role="tab" aria-selected={value === o.value} onClick={() => onChange(o.value)}
          className={cx('rounded-lg px-3.5 py-1.5 text-[13px] font-semibold transition', full && 'flex-1', value === o.value ? 'bg-surface text-ink shadow-card' : 'text-muted hover:text-ink')}>{o.label}</button>
      ))}
    </div>
  )
}

export function EmptyState({ icon, title, body, action }: { icon?: ReactNode; title: string; body?: string; action?: ReactNode }) {
  return (
    <div className="flex flex-col items-center justify-center px-6 py-14 text-center animate-fadeUp">
      {icon && <div className="mb-4 grid h-14 w-14 place-items-center rounded-2xl bg-brand-soft text-brand-ink">{icon}</div>}
      <h3 className="text-base font-bold">{title}</h3>
      {body && <p className="mt-1.5 max-w-sm text-sm text-muted">{body}</p>}
      {action && <div className="mt-5">{action}</div>}
    </div>
  )
}

export function ErrorNote({ error, retry }: { error: unknown; retry?: () => void }) {
  return (
    <div className="flex items-start gap-3 rounded-xl border border-danger/30 bg-danger-soft p-4 text-sm text-danger">
      <AlertTriangle className="mt-0.5 h-4 w-4 shrink-0" />
      <div className="flex-1"><p className="font-semibold">{tr('Something went wrong')}</p><p className="opacity-90">{(error as Error)?.message}</p></div>
      {retry && <button type="button" className="btn btn-sm btn-outline" onClick={retry}>{tr('Retry')}</button>}
    </div>
  )
}

export function Stat({ label, value, sub, icon, tone = 'green', onClick }: { label: string; value: ReactNode; sub?: ReactNode; icon?: ReactNode; tone?: 'green' | 'amber' | 'blue' | 'red'; onClick?: () => void }) {
  const tones = { green: 'bg-brand-soft text-brand-ink', amber: 'bg-accent-soft text-[rgb(150_92_0)]', blue: 'bg-info-soft text-info', red: 'bg-danger-soft text-danger' }
  const Tag: any = onClick ? 'button' : 'div'
  return (
    <Tag onClick={onClick} className={cx('card relative flex flex-col justify-between overflow-hidden p-4 text-left sm:p-5', onClick && 'transition hover:-translate-y-0.5 hover:shadow-pop')}>
      {icon && <span className={cx('absolute right-3.5 top-3.5 grid h-8 w-8 place-items-center rounded-full opacity-90', tones[tone])}>{icon}</span>}
      <div className="tnum pr-10 font-display text-[34px] font-extrabold leading-none tracking-tight">{value}</div>
      <div className="mt-2.5">
        <div className="text-[13px] font-semibold leading-snug text-muted">{label}</div>
        {sub && <div className="mt-0.5 text-xs text-muted/80">{sub}</div>}
      </div>
    </Tag>
  )
}

export function MessageTicks({ status }: { status: string }) {
  if (status === 'queued') return <span className="opacity-60">…</span>
  if (status === 'failed') return <AlertTriangle className="h-3 w-3 text-danger" />
  if (status === 'cancelled') return <X className="h-3 w-3 opacity-50" />
  if (status === 'sent') return <Check className="h-3.5 w-3.5 opacity-60" />
  return <CheckCheck className={cx('h-3.5 w-3.5', status === 'read' ? 'text-info' : 'opacity-60')} />
}

/* ---------------------------------------------------------------- overlays */
/** The three-dot menu on a card: every action other than opening it. Closes on outside click, Escape or choosing an item. */
/** A modern dropdown: a button that opens a list with a search box (when the list is long), keyboard arrows, Enter and Escape, and a tick on the
 *  chosen option. Works inside <Field> like a native select. */
export function Picker({ value, onChange, options, placeholder }: { value: string; onChange: (v: string) => void; options: { value: string; label: string }[]; placeholder?: string }) {
  const fp = useFieldProps()
  const [open, setOpen] = useState(false)
  const [q, setQ] = useState('')
  const [hi, setHi] = useState(0)
  const root = useRef<HTMLDivElement>(null)
  const list = useRef<HTMLUListElement>(null)
  const searchable = options.length > 8
  const shown = useMemo(() => { const t = q.trim().toLowerCase(); return t ? options.filter((o) => o.label.toLowerCase().includes(t)) : options }, [q, options])
  const current = options.find((o) => o.value === value)
  useEffect(() => {
    if (!open) return
    setQ(''); setHi(Math.max(0, options.findIndex((o) => o.value === value)))
    const away = (e: MouseEvent) => { if (!root.current?.contains(e.target as Node)) setOpen(false) }
    document.addEventListener('mousedown', away)
    return () => document.removeEventListener('mousedown', away)
  }, [open])  // eslint-disable-line react-hooks/exhaustive-deps
  useEffect(() => { list.current?.querySelector<HTMLElement>(`[data-i="${hi}"]`)?.scrollIntoView({ block: 'nearest' }) }, [hi, open])
  const pick = (v: string) => { onChange(v); setOpen(false) }
  const key = (e: React.KeyboardEvent) => {
    if (!open) { if (['ArrowDown', 'Enter', ' '].includes(e.key)) { e.preventDefault(); setOpen(true) } return }
    if (e.key === 'Escape') { e.preventDefault(); setOpen(false) }
    else if (e.key === 'ArrowDown') { e.preventDefault(); setHi((i) => Math.min(i + 1, shown.length - 1)) }
    else if (e.key === 'ArrowUp') { e.preventDefault(); setHi((i) => Math.max(i - 1, 0)) }
    else if (e.key === 'Enter') { e.preventDefault(); if (shown[hi]) pick(shown[hi].value) }
  }
  return (
    <div ref={root} className="relative" onKeyDown={key}>
      <button type="button" {...fp} aria-haspopup="listbox" aria-expanded={open} onClick={() => setOpen((v) => !v)}
        className={cx('select flex items-center justify-between gap-2 text-left', open && 'border-brand ring-4 ring-brand/15')}>
        <span className={cx('truncate', !current && 'text-muted/70')}>{current?.label ?? placeholder ?? tr('Choose…')}</span>
        <ChevronDown className={cx('h-4 w-4 shrink-0 text-muted transition', open && 'rotate-180')} />
      </button>
      {open && (
        <div className="absolute left-0 right-0 top-full z-40 mt-1.5 overflow-hidden rounded-xl border border-line bg-surface shadow-pop">
          {searchable && (
            <div className="flex items-center gap-2 border-b border-line px-3 py-2">
              <Search className="h-4 w-4 text-muted" />
              <input autoFocus value={q} onChange={(e) => { setQ(e.target.value); setHi(0) }} placeholder={tr('Search…')} aria-label={tr('Search')}
                className="w-full bg-transparent text-sm text-ink outline-none placeholder:text-muted/70" />
            </div>)}
          <ul ref={list} role="listbox" className="max-h-64 overflow-y-auto p-1">
            {shown.length === 0 && <li className="px-3 py-2 text-sm text-muted">{tr('Nothing matches')}</li>}
            {shown.map((o, i) => (
              <li key={o.value} data-i={i} role="option" aria-selected={o.value === value} onMouseEnter={() => setHi(i)} onMouseDown={(e) => { e.preventDefault(); pick(o.value) }}
                className={cx('flex cursor-pointer items-center justify-between gap-2 rounded-lg px-3 py-2 text-sm', i === hi && 'bg-surface2', o.value === value && 'font-semibold text-brand')}>
                <span className="truncate">{o.label}</span>{o.value === value && <Check className="h-4 w-4 shrink-0" />}
              </li>))}
          </ul>
        </div>)}
    </div>
  )
}
Picker.fieldControl = true

export function KebabMenu({ items, label }: { items: { label: string; icon?: ReactNode; danger?: boolean; onClick: () => void }[]; label: string }) {
  const [open, setOpen] = useState(false)
  const root = useRef<HTMLSpanElement>(null)
  useEffect(() => {
    if (!open) return
    const away = (e: MouseEvent) => { if (!root.current?.contains(e.target as Node)) setOpen(false) }
    const key = (e: KeyboardEvent) => e.key === 'Escape' && setOpen(false)
    document.addEventListener('mousedown', away); document.addEventListener('keydown', key)
    return () => { document.removeEventListener('mousedown', away); document.removeEventListener('keydown', key) }
  }, [open])
  return (
    <span ref={root} className="relative shrink-0" onClick={(e) => e.stopPropagation()}>
      <button type="button" className="btn btn-ghost btn-icon btn-sm" aria-label={label} aria-haspopup="menu" aria-expanded={open} onClick={() => setOpen((v) => !v)}><MoreVertical className="h-4 w-4" /></button>
      {open && (
        <div role="menu" className="absolute right-0 top-full z-40 mt-1 min-w-[170px] rounded-xl border border-line bg-surface p-1 shadow-pop">
          {items.map((it) => (
            <button key={it.label} type="button" role="menuitem" onClick={() => { setOpen(false); it.onClick() }}
              className={cx('flex w-full items-center gap-2.5 rounded-lg px-3 py-2 text-left text-sm font-semibold transition hover:bg-surface2', it.danger && 'text-danger')}>{it.icon}{it.label}</button>))}
        </div>)}
    </span>
  )
}

export function Modal({ open, onClose, title, children, footer, wide }: { open: boolean; onClose: () => void; title?: ReactNode; children: ReactNode; footer?: ReactNode; wide?: boolean }) {
  useEffect(() => {
    if (!open) return
    const onKey = (e: KeyboardEvent) => e.key === 'Escape' && onClose()
    document.addEventListener('keydown', onKey); document.body.style.overflow = 'hidden'
    return () => { document.removeEventListener('keydown', onKey); document.body.style.overflow = '' }
  }, [open, onClose])
  if (!open) return null
  return createPortal(
    <div className="fixed inset-0 z-50 flex items-end justify-center sm:items-center" role="dialog" aria-modal="true">
      <div className="absolute inset-0 bg-ink/50 backdrop-blur-[2px] animate-[fadeUp_.15s_ease_both]" onClick={onClose} />
      <div className={cx('relative z-10 flex max-h-[92dvh] w-full flex-col rounded-t-3xl bg-surface shadow-pop animate-fadeUp sm:rounded-3xl', wide ? 'sm:max-w-3xl' : 'sm:max-w-lg')}>
        <div className="flex items-center justify-between gap-4 border-b border-line/70 px-5 py-4">
          <h2 className="font-display text-lg font-bold">{title}</h2>
          <button type="button" className="btn btn-ghost btn-icon" onClick={onClose} aria-label={tr('Close')}><X className="h-5 w-5" /></button>
        </div>
        <div className="overflow-y-auto px-5 py-5">{children}</div>
        {footer && <div className="flex items-center justify-end gap-2 border-t border-line/70 px-5 py-3.5">{footer}</div>}
      </div>
    </div>, document.body)
}

/** "Sign out?": asked before anyone is signed out, so a stray tap does nothing. */
export function SignOutConfirm({ open, onClose, onConfirm, busy }: { open: boolean; onClose: () => void; onConfirm: () => void; busy?: boolean }) {
  return <Confirm open={open} onClose={onClose} onConfirm={onConfirm} busy={busy} title={tr('Sign out?')} body={tr('You will need a code sent to your WhatsApp to sign in again.')} confirmLabel={tr('Yes, sign out')} danger />
}

export function Confirm({ open, title, body, confirmLabel, danger, onConfirm, onClose, busy }: { open: boolean; title: string; body?: ReactNode; confirmLabel?: string; danger?: boolean; onConfirm: () => void; onClose: () => void; busy?: boolean }) {
  return (
    <Modal open={open} onClose={onClose} title={title}
      footer={<><button type="button" className="btn btn-outline" onClick={onClose}>{tr('Cancel')}</button><button type="button" className={cx('btn', danger ? 'btn-danger' : 'btn-primary')} onClick={onConfirm} disabled={busy}>{busy && <Spinner />}{confirmLabel ?? tr('Confirm')}</button></>}>
      <div className="text-sm text-muted">{body}</div>
    </Modal>
  )
}

type ToastKind = 'success' | 'error' | 'info'
const ToastCtx = createContext<(m: string, k?: ToastKind) => void>(() => {})
export const useToast = () => useContext(ToastCtx)
export function ToastProvider({ children }: { children: ReactNode }) {
  const [items, setItems] = useState<{ id: number; m: string; k: ToastKind }[]>([])
  const push = useCallback((m: string, k: ToastKind = 'success') => {
    const id = Date.now() + Math.random()
    setItems((s) => [...s, { id, m, k }]); setTimeout(() => setItems((s) => s.filter((x) => x.id !== id)), k === 'error' ? 6000 : 3500)
  }, [])
  return (
    <ToastCtx.Provider value={push}>
      {children}
      {createPortal(
        <div className="pointer-events-none fixed inset-x-0 bottom-20 z-[60] flex flex-col items-center gap-2 px-4 sm:bottom-6 sm:items-end sm:pr-6">
          {items.map((t) => (
            <div key={t.id} className="pointer-events-auto flex max-w-sm items-center gap-3 rounded-xl bg-ink px-4 py-3 text-sm font-medium text-bg shadow-pop animate-fadeUp">
              {t.k === 'success' ? <CheckCircle2 className="h-4 w-4 text-brand" /> : t.k === 'error' ? <AlertTriangle className="h-4 w-4 text-danger" /> : <Info className="h-4 w-4 text-info" />}
              {t.m}
            </div>))}
        </div>, document.body)}
    </ToastCtx.Provider>
  )
}

/* ---------------------------------------------------------------- charts (tiny SVG, no dependency) */
function smooth(pts: [number, number][]): string {
  if (pts.length < 2) return ''
  let d = `M${pts[0][0]},${pts[0][1]}`
  for (let i = 1; i < pts.length; i++) { const [x0, y0] = pts[i - 1], [x1, y1] = pts[i], cx = (x0 + x1) / 2; d += ` C${cx},${y0} ${cx},${y1} ${x1},${y1}` }
  return d
}
export function AreaChart({ series, labels, height = 180, colors = ['rgb(var(--brand))', 'rgb(var(--accent))'], names }: { series: number[][]; labels: string[]; height?: number; colors?: string[]; names?: string[] }) {
  const ref = useRef<SVGSVGElement>(null)
  const [hover, setHover] = useState<number | null>(null)
  const id = useId().replace(/:/g, '')
  const W = 640, H = height, P = { l: 6, r: 6, t: 10, b: 22 }
  const max = Math.max(1, ...series.flat()) * 1.15
  const n = labels.length
  const X = (i: number) => P.l + (n === 1 ? 0 : (i * (W - P.l - P.r)) / (n - 1))
  const Y = (v: number) => P.t + (1 - v / max) * (H - P.t - P.b)
  const move = (e: React.PointerEvent) => {
    const r = ref.current!.getBoundingClientRect(); const x = ((e.clientX - r.left) / r.width) * W
    setHover(Math.max(0, Math.min(n - 1, Math.round(((x - P.l) / (W - P.l - P.r)) * (n - 1)))))
  }
  return (
    <div className="relative">
      <svg ref={ref} viewBox={`0 0 ${W} ${H}`} className="w-full touch-none" style={{ height }} onPointerMove={move} onPointerLeave={() => setHover(null)} role="img" aria-label={tr('Activity chart')}>
        <defs>{series.map((_, k) => <linearGradient key={k} id={`g${id}${k}`} x1="0" y1="0" x2="0" y2="1"><stop offset="0" stopColor={colors[k]} stopOpacity=".28" /><stop offset="1" stopColor={colors[k]} stopOpacity="0" /></linearGradient>)}</defs>
        {[0, 0.5, 1].map((f) => <line key={f} x1={P.l} x2={W - P.r} y1={P.t + f * (H - P.t - P.b)} y2={P.t + f * (H - P.t - P.b)} stroke="rgb(var(--line))" strokeDasharray="3 5" />)}
        {series.map((s, k) => {
          const pts = s.map((v, i) => [X(i), Y(v)] as [number, number]); const line = smooth(pts)
          return <g key={k}><path d={`${line} L${X(n - 1)},${H - P.b} L${X(0)},${H - P.b} Z`} fill={`url(#g${id}${k})`} /><path d={line} fill="none" stroke={colors[k]} strokeWidth="2.5" strokeLinecap="round" /></g>
        })}
        {hover !== null && <g><line x1={X(hover)} x2={X(hover)} y1={P.t} y2={H - P.b} stroke="rgb(var(--ink) / .25)" />{series.map((s, k) => <circle key={k} cx={X(hover)} cy={Y(s[hover])} r="4.5" fill="rgb(var(--surface))" stroke={colors[k]} strokeWidth="2.5" />)}</g>}
        {labels.map((l, i) => (i === n - 1 || (i % Math.ceil(n / 7) === 0 && n - 1 - i >= Math.ceil(n / 7) * 0.6)) && <text key={i} x={X(i)} y={H - 4} textAnchor={i === 0 ? 'start' : i === n - 1 ? 'end' : 'middle'} fontSize="11" fill="rgb(var(--muted))">{l}</text>)}
      </svg>
      {hover !== null && (
        <div className="pointer-events-none absolute top-0 rounded-xl border border-line bg-surface px-3 py-2 text-xs shadow-pop" style={{ left: `${(X(hover) / W) * 100}%`, transform: `translateX(${hover > n / 2 ? '-105%' : '5%'})` }}>
          <div className="mb-1 font-semibold">{labels[hover]}</div>
          {series.map((s, k) => <div key={k} className="flex items-center gap-2 text-muted"><span className="h-2 w-2 rounded-full" style={{ background: colors[k] }} />{names?.[k]}<b className="tnum ml-auto text-ink">{s[hover]}</b></div>)}
        </div>)}
    </div>
  )
}

export function Sparkline({ values, width = 80, height = 28, color = 'rgb(var(--brand))' }: { values: number[]; width?: number; height?: number; color?: string }) {
  const max = Math.max(1, ...values), n = values.length
  const pts = values.map((v, i) => [(i * width) / Math.max(1, n - 1), height - 2 - (v / max) * (height - 4)] as [number, number])
  return <svg width={width} height={height} aria-hidden><path d={smooth(pts)} fill="none" stroke={color} strokeWidth="2" strokeLinecap="round" /></svg>
}

export function Ring({ value, size = 96, stroke = 10, label }: { value: number; size?: number; stroke?: number; label?: ReactNode }) {
  const r = (size - stroke) / 2, c = 2 * Math.PI * r
  return (
    <div className="relative grid place-items-center" style={{ width: size, height: size }}>
      <svg width={size} height={size} className="-rotate-90"><circle cx={size / 2} cy={size / 2} r={r} stroke="rgb(var(--line))" strokeWidth={stroke} fill="none" />
        <circle cx={size / 2} cy={size / 2} r={r} stroke="rgb(var(--brand))" strokeWidth={stroke} fill="none" strokeLinecap="round" strokeDasharray={c} strokeDashoffset={c * (1 - Math.min(100, Math.max(0, value)) / 100)} style={{ transition: 'stroke-dashoffset .8s ease' }} /></svg>
      <div className="absolute text-center">{label}</div>
    </div>
  )
}

/* ---------------------------------------------------------------- phone mockup (playground) */
export function PhoneFrame({ title, subtitle, children, tone = 'wa' }: { title: ReactNode; subtitle?: ReactNode; children: ReactNode; tone?: 'wa' | 'plain' }) {
  return (
    <div className="phone">
      <div className="phone-notch" />
      <div className="phone-screen">
        <div className={cx('flex items-center gap-3 px-4 pb-3 pt-9', tone === 'wa' ? 'bg-[#0b6b4b] text-white' : 'bg-surface2')}>
          <div className="min-w-0 flex-1"><div className="truncate text-[15px] font-bold leading-tight">{title}</div>{subtitle && <div className="truncate text-[11.5px] opacity-80">{subtitle}</div>}</div>
        </div>
        {children}
      </div>
    </div>
  )
}

export function Sheet({ open, onClose, title, children, footer }: { open: boolean; onClose: () => void; title: ReactNode; children: ReactNode; footer?: ReactNode }) {
  useEffect(() => {
    if (!open) return
    const k = (e: KeyboardEvent) => e.key === 'Escape' && onClose()
    document.addEventListener('keydown', k); document.body.style.overflow = 'hidden'
    return () => { document.removeEventListener('keydown', k); document.body.style.overflow = '' }
  }, [open, onClose])
  if (!open) return null
  return createPortal(
    <div className="fixed inset-0 z-50 flex justify-end" role="dialog" aria-modal="true">
      <div className="absolute inset-0 bg-ink/50 backdrop-blur-[2px]" onClick={onClose} />
      <div className="relative z-10 ml-auto flex h-full w-full max-w-[560px] flex-col bg-surface shadow-pop animate-[fadeUp_.2s_ease_both]">
        <div className="flex items-center justify-between border-b border-line/70 px-5 py-4"><h2 className="font-display text-lg font-bold">{title}</h2><button type="button" className="btn btn-ghost btn-icon" onClick={onClose} aria-label={tr('Close')}><X className="h-5 w-5" /></button></div>
        <div className="flex-1 overflow-y-auto px-5 py-5">{children}</div>
        {footer && <div className="flex items-center justify-end gap-2 border-t border-line/70 bg-surface px-5 py-3.5">{footer}</div>}
      </div>
    </div>, document.body)
}
