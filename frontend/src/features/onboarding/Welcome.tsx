import { useEffect, useMemo, useState } from 'react'
import { useNavigate, useSearchParams } from 'react-router-dom'
import { createPortal } from 'react-dom'
import { ArrowRight, Check, MessageCircle, Play, Share2 } from 'lucide-react'
import { useBusiness } from '@/api/hooks'
import { shopUrl } from '@/lib/slug'
import { useToast } from '@/ui'
import { tr } from '@/i18n/tr'

const COLORS = ['rgb(var(--brand))', 'rgb(var(--accent))', '#f59e0b', '#3b82f6', '#ec4899', '#a855f7']

/** The moment the setup is finished (`?welcome=1` after Go live): a short, calm burst of confetti over a card that says the business is live, what
 *  the free trial means, and the three best next steps. Closes with its button, Escape or a tap outside; shown once (the address is cleaned). */
export function Welcome() {
  const [sp, setSp] = useSearchParams()
  const nav = useNavigate(); const toast = useToast()
  const biz = useBusiness()
  const open = sp.get('welcome') === '1'
  const [shown, setShown] = useState(false)
  useEffect(() => { if (open) { const t = setTimeout(() => setShown(true), 60); return () => clearTimeout(t) } setShown(false) }, [open])
  const close = () => { const n = new URLSearchParams(sp); n.delete('welcome'); setSp(n, { replace: true }) }
  useEffect(() => {
    if (!open) return
    const key = (e: KeyboardEvent) => e.key === 'Escape' && close()
    document.addEventListener('keydown', key)
    return () => document.removeEventListener('keydown', key)
  }, [open])   // eslint-disable-line react-hooks/exhaustive-deps
  const pieces = useMemo(() => Array.from({ length: 70 }, (_, i) => ({
    left: Math.random() * 100, delay: Math.random() * 0.9, dur: 2.4 + Math.random() * 1.6, size: 6 + Math.random() * 6,
    color: COLORS[i % COLORS.length], round: i % 3 === 0, drift: (Math.random() - 0.5) * 160, spin: 360 + Math.random() * 540,
  })), [])
  if (!open) return null
  const name = biz.data?.name ?? tr('Your business')
  const link = biz.data?.slug ? shopUrl(biz.data.slug) : ''
  const go = (to: string) => { close(); nav(to) }
  const share = async () => {
    try { await navigator.clipboard.writeText(link); toast(tr('Link copied')) } catch { toast(link) }
  }
  return createPortal(
    <div className="fixed inset-0 z-[80] grid place-items-center p-4" role="dialog" aria-modal="true" aria-labelledby="welcome-title">
      <div className={`absolute inset-0 bg-ink/40 backdrop-blur-sm transition-opacity duration-500 ${shown ? 'opacity-100' : 'opacity-0'}`} onClick={close} />
      <div aria-hidden="true" className="pointer-events-none absolute inset-0 overflow-hidden">
        {pieces.map((p, i) => (
          <span key={i} className="welcome-confetti" style={{
            left: `${p.left}%`, width: p.size, height: p.round ? p.size : p.size * 0.45, background: p.color, borderRadius: p.round ? 9999 : 2,
            animationDelay: `${p.delay}s`, animationDuration: `${p.dur}s`, ['--drift' as string]: `${p.drift}px`, ['--spin' as string]: `${p.spin}deg`,
          }} />))}
      </div>
      <div className={`relative w-full max-w-[460px] overflow-hidden rounded-3xl border border-line/70 bg-surface shadow-pop transition-all duration-500 ${shown ? 'translate-y-0 scale-100 opacity-100' : 'translate-y-4 scale-95 opacity-0'}`}>
        <div className="relative bg-gradient-to-br from-brand to-brand-ink px-6 pb-8 pt-9 text-center text-white">
          <div className="welcome-ring mx-auto grid h-16 w-16 place-items-center rounded-full bg-white/15 ring-8 ring-white/10">
            <Check className="step-pop h-8 w-8" strokeWidth={3} />
          </div>
          <p className="mt-4 text-xs font-bold uppercase tracking-[0.18em] text-white/75">{tr('Setup complete')}</p>
          <h2 id="welcome-title" className="mt-1 font-display text-[26px] font-extrabold leading-tight">{tr('{name} is live', { name })}</h2>
          <p className="mx-auto mt-2 max-w-[34ch] text-sm text-white/85">{tr('Your assistant is ready to answer customers on WhatsApp and turn them into orders.')}</p>
        </div>
        <div className="px-6 py-5">
          <div className="rounded-2xl bg-brand-soft/60 px-4 py-3 text-sm text-brand-ink">{tr('Your 14-day free trial has started. No card needed; you can pause the assistant any time.')}</div>
          <p className="mt-5 text-xs font-bold uppercase tracking-wide text-muted">{tr('Good next steps')}</p>
          <div className="mt-2 grid gap-2">
            <button type="button" onClick={() => go('/try')} className="flex items-center gap-3 rounded-xl border border-line px-3.5 py-3 text-left transition hover:border-brand hover:bg-surface2/60">
              <span className="grid h-9 w-9 shrink-0 place-items-center rounded-lg bg-brand-soft text-brand-ink"><Play className="h-4 w-4" /></span>
              <span className="min-w-0 flex-1"><span className="block text-sm font-bold">{tr('Try your assistant')}</span><span className="text-xs text-muted">{tr('Chat with it as a customer would')}</span></span>
              <ArrowRight className="h-4 w-4 text-muted" />
            </button>
            {link && (
              <button type="button" onClick={share} className="flex items-center gap-3 rounded-xl border border-line px-3.5 py-3 text-left transition hover:border-brand hover:bg-surface2/60">
                <span className="grid h-9 w-9 shrink-0 place-items-center rounded-lg bg-brand-soft text-brand-ink"><Share2 className="h-4 w-4" /></span>
                <span className="min-w-0 flex-1"><span className="block text-sm font-bold">{tr('Copy your business link')}</span><span className="block truncate text-xs text-muted">{link}</span></span>
              </button>)}
            <button type="button" onClick={() => go('/chats')} className="flex items-center gap-3 rounded-xl border border-line px-3.5 py-3 text-left transition hover:border-brand hover:bg-surface2/60">
              <span className="grid h-9 w-9 shrink-0 place-items-center rounded-lg bg-brand-soft text-brand-ink"><MessageCircle className="h-4 w-4" /></span>
              <span className="min-w-0 flex-1"><span className="block text-sm font-bold">{tr('See your chats')}</span><span className="text-xs text-muted">{tr('Every customer conversation, as it happens')}</span></span>
              <ArrowRight className="h-4 w-4 text-muted" />
            </button>
          </div>
          <button type="button" autoFocus onClick={close} className="btn btn-primary btn-lg mt-5 w-full">{tr('Go to my dashboard')}</button>
        </div>
      </div>
    </div>,
    document.body,
  )
}
