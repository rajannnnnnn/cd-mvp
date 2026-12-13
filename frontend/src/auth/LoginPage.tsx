import { cleanPhone, isPhone, toE164 } from '@/lib/phone'
import { useEffect, useMemo, useRef, useState } from 'react'
import { Navigate, useNavigate } from 'react-router-dom'
import { useQuery } from '@tanstack/react-query'
import { ArrowRight, Building2, CheckCheck, Globe, Lock, MessageCircle, ShieldCheck, Sparkles } from 'lucide-react'
import { useAuth } from './AuthProvider'
import { useT } from '@/i18n'
import { Logo, PhoneFrame, Spinner } from '@/ui'
import { api, ok, ApiError } from '@/api/client'
import { usePublicConfig } from '@/api/hooks'
import { cx } from '@/lib/format'
import { tr } from '@/i18n/tr'

const DEMO = [{ label: 'Demo business', phone: '9999900001' }]

function OtpBoxes({ value, onChange, disabled, autoFocus }: { value: string; onChange: (v: string) => void; disabled?: boolean; autoFocus?: boolean }) {
  const refs = useRef<(HTMLInputElement | null)[]>([])
  const digits = Array.from({ length: 6 }, (_, i) => value[i] ?? '')
  useEffect(() => { if (autoFocus) refs.current[0]?.focus() }, [autoFocus])
  const set = (i: number, d: string) => {
    const arr = digits.slice(); arr[i] = d; onChange(arr.join('').slice(0, 6))
    if (d && i < 5) refs.current[i + 1]?.focus()
  }
  return (
    <div className="flex justify-between gap-2" onPaste={(e) => { const p = e.clipboardData.getData('text').replace(/\D/g, '').slice(0, 6); if (p) { e.preventDefault(); onChange(p); refs.current[Math.min(5, p.length)]?.focus() } }}>
      {digits.map((d, i) => (
        <input key={i} ref={(el) => (refs.current[i] = el)} value={d} disabled={disabled} inputMode="numeric" autoComplete={i === 0 ? 'one-time-code' : 'off'} maxLength={1} aria-label={tr('Digit {v}', { v: i + 1 })}
          onChange={(e) => { const v = e.target.value.replace(/\D/g, ''); if (v) set(i, v[v.length - 1]) }}
          onKeyDown={(e) => { if (e.key === 'Backspace') { e.preventDefault(); if (digits[i]) set(i, ''); else if (i > 0) { refs.current[i - 1]?.focus(); set(i - 1, '') } } if (e.key === 'ArrowLeft' && i > 0) refs.current[i - 1]?.focus(); if (e.key === 'ArrowRight' && i < 5) refs.current[i + 1]?.focus() }}
          className={cx('tnum h-14 w-full min-w-0 rounded-xl border bg-surface text-center font-display text-2xl font-bold transition focus:border-brand focus:outline-none focus:ring-4 focus:ring-brand/15', d ? 'border-brand/50' : 'border-line')} />
      ))}
    </div>
  )
}

export default function LoginPage() {
  const { status, requestOtp, verifyOtp, selectBusiness, role } = useAuth()
  const { t } = useT()
  const nav = useNavigate()
  const cfg = usePublicConfig()
  const dev = !!cfg.data?.simulator_enabled
  const [step, setStep] = useState<'phone' | 'code' | 'choose'>('phone')
  const [local, setLocal] = useState(() => { try { return localStorage.getItem('chatdeal.lastPhone') ?? '' } catch { return '' } })
  const [code, setCode] = useState('')
  const [busy, setBusy] = useState(false)
  const [err, setErr] = useState<string | null>(null)
  const [wait, setWait] = useState(0)
  const [choose, setChoose] = useState<{ businesses: { id: string; name: string; role: string }[]; ticket: string } | null>(null)
  const [autofilled, setAutofilled] = useState(false)
  const [baseline, setBaseline] = useState(0)          // newest login code already in the simulated inbox when this request began
  const full = useMemo(() => (isPhone(local) ? toE164(local) : ''), [local])

  useEffect(() => { if (wait <= 0) return; const id = setTimeout(() => setWait((w) => w - 1), 1000); return () => clearTimeout(id) }, [wait])

  // development simulator: the "WhatsApp" phone on screen shows the code arriving, and autofills it
  const inbox = useQuery({
    queryKey: ['sim-inbox', full], enabled: dev && step === 'code' && !!full, refetchInterval: 1200, retry: false,
    queryFn: () => ok(api.GET('/api/v1/sim/inbox', { params: { query: { phone: full } } })),
  })
  const msgs = (inbox.data ?? []).filter((m) => m.template_name === 'otp_login' && m.id > baseline)
  const latest = msgs[msgs.length - 1]
  useEffect(() => {
    const m = latest?.body?.match(/\b(\d{6})\b/)
    if (m && dev && step === 'code' && !code) { setCode(m[1]); setAutofilled(true) }
  }, [latest?.id])    // eslint-disable-line react-hooks/exhaustive-deps

  const send = async () => {
    setErr(null); setBusy(true)
    try {
      let base = 0
      if (dev) { try { const all = await ok(api.GET('/api/v1/sim/inbox', { params: { query: { phone: full } } })); base = Math.max(0, ...all.filter((m) => m.template_name === 'otp_login').map((m) => m.id)) } catch { /* inbox unavailable */ } }
      await requestOtp(full); try { localStorage.setItem('chatdeal.lastPhone', local) } catch { /* ignore */ }; setBaseline(base); setStep('code'); setCode(''); setAutofilled(false); setWait(30)
    }
    catch (e) { setErr((e as ApiError).message) } finally { setBusy(false) }
  }
  const verify = async (c = code) => {
    if (c.length !== 6 || busy) return
    setErr(null); setBusy(true)
    try {
      const r = await verifyOtp(full, c)
      if (r.choose) { setChoose(r.choose); setStep('choose') } else nav('/', { replace: true })
    } catch (e) { setErr((e as ApiError).message); setCode('') } finally { setBusy(false) }
  }
  useEffect(() => { if (code.length === 6 && step === 'code') verify(code) }, [code])   // eslint-disable-line react-hooks/exhaustive-deps

  if (status === 'authed') return <Navigate to="/" replace />

  return (
    <div className="grid min-h-dvh lg:grid-cols-[1.05fr_1fr]">
      {/* ---------------- brand panel (soft colours) */}
      <section className="relative hidden overflow-hidden border-r border-line/60 lg:flex lg:flex-col lg:justify-between lg:p-12" style={{ background: 'linear-gradient(160deg, rgb(var(--brand-soft)) 0%, rgb(var(--surface)) 55%, rgb(var(--accent-soft) / .6) 100%)' }}>
        <div className="pointer-events-none absolute -left-24 -top-24 h-72 w-72 rounded-full bg-brand/10 blur-3xl" />
        <div className="pointer-events-none absolute -bottom-24 right-10 h-72 w-72 rounded-full bg-accent/15 blur-3xl" />
        <div className="relative"><Logo /></div>
        <div className="relative max-w-lg">
          <h1 className="font-display text-[42px] font-extrabold leading-[1.08]">{tr("Your business’s best salesperson,")} <span className="text-brand-ink">{tr('on WhatsApp.')}</span></h1>
          <p className="mt-5 max-w-md text-[17px] leading-relaxed text-muted">{tr('Answers customers in your voice, quotes only the prices you allow, and brings you in when it matters, even while you are serving someone else.')}</p>
          <div className="mt-8 grid max-w-md gap-3 text-sm">
            {[[ShieldCheck, 'Never quotes a price you didn’t allow'], [MessageCircle, 'Runs from your phone: reply, pause or confirm on WhatsApp']].map(([I, s]: any, i) => (
              <div key={i} className="flex items-center gap-3 rounded-2xl border border-line/60 bg-surface/80 px-3.5 py-3 shadow-card"><span className="grid h-8 w-8 shrink-0 place-items-center rounded-lg bg-brand-soft"><I className="h-4 w-4 text-brand-ink" /></span><span className="font-medium text-ink/85">{s}</span></div>))}
          </div>
        </div>
        <div className="relative flex items-center gap-6 text-xs text-muted"><span>{tr('© ChatDeal')}</span><a className="hover:text-ink" href="/privacy.html">{tr('Privacy')}</a><a className="hover:text-ink" href="/terms.html">{tr('Terms')}</a></div>
        {/* phone */}
        <div className="absolute -right-10 top-1/2 hidden -translate-y-1/2 scale-[.82] xl:block">
          <PhoneFrame title={tr('ChatDeal · Login code')} subtitle={tr('WhatsApp Business account · verified')}>
            <div className="chat-bg flex flex-1 flex-col justify-end gap-2 p-3 pb-6">
              {step === 'code' && dev && latest ? (
                <div className="bubble bubble-in animate-fadeUp !max-w-[92%] text-ink"><div className="mb-1 text-[11px] font-bold uppercase tracking-wide text-brand-ink">{tr('Authentication')}</div>{latest.body}<div className="bubble-meta">{tr('now')}</div></div>
              ) : (
                <div className="bubble bubble-in !max-w-[92%] text-ink opacity-80">{dev ? tr('Your login code will appear here when you tap “Send code”.') : tr('Login codes are delivered to your WhatsApp.')}</div>)}
              <div className="mt-2 flex items-center justify-center gap-1.5 text-[11px] text-ink/60"><Lock className="h-3 w-3" />{tr('End-to-end encrypted')}</div>
            </div>
          </PhoneFrame>
        </div>
      </section>

      {/* ---------------- form */}
      <section className="flex flex-col px-5 py-6 sm:px-10">
        <div className="flex items-center justify-between lg:justify-end">
          <div className="lg:hidden"><Logo /></div>
        </div>
        <div className="mx-auto flex w-full max-w-[400px] flex-1 flex-col justify-center py-8">
          {step === 'phone' && (
            <div className="animate-fadeUp">
              <h2 className="font-display text-[28px] font-extrabold leading-tight">{t('login.title', 'Sign in or create your account')}</h2>
              <p className="mt-2 text-[15px] text-muted">{t('login.subtitle', 'Enter your WhatsApp number. New here? We’ll set up your business in a few minutes. No password to remember.')}</p>
              <form className="mt-8" onSubmit={(e) => { e.preventDefault(); if (full) send() }}>
                <label className="field-label" htmlFor="phone">{t('login.phone', 'Mobile number')}<span aria-hidden="true" className="ml-0.5 font-bold text-danger"> *</span></label>
                <div className={cx('flex items-stretch overflow-hidden rounded-xl border bg-surface transition focus-within:border-brand focus-within:ring-4 focus-within:ring-brand/15', err ? 'border-danger' : 'border-line')}>
                  <span className="grid place-items-center border-r border-line bg-surface2 px-3.5 text-sm font-semibold">🇮🇳 +91</span>
                  <input id="phone" autoFocus type="tel" inputMode="numeric" autoComplete="tel-national" placeholder={tr('Mobile number')} value={local.length > 5 ? `${local.slice(0, 5)} ${local.slice(5)}` : local} onChange={(e) => setLocal(cleanPhone(e.target.value))} maxLength={20} className="tnum min-w-0 flex-1 bg-transparent px-3.5 py-3.5 text-lg font-semibold outline-none placeholder:font-normal placeholder:text-muted/60" />
                </div>
                {err && <p className="mt-2 text-sm font-medium text-danger">{err}</p>}
                <button className="btn btn-primary btn-lg mt-5 w-full" disabled={!full || busy}>{busy ? <Spinner /> : <MessageCircle className="h-5 w-5" />}{t('login.send', 'Continue with WhatsApp')}</button>
              </form>
              {dev && (
                <div className="mt-8 rounded-2xl border border-dashed border-line p-4">
                  <div className="mb-2 flex items-center gap-2 text-xs font-bold uppercase tracking-wide text-muted"><Sparkles className="h-3.5 w-3.5 text-accent" />{tr('Development simulator')}</div>
                  <p className="mb-3 text-xs text-muted">{tr('WhatsApp isn’t connected yet. Codes are delivered to a simulated phone. Pick a demo account:')}</p>
                  <div className="flex flex-wrap gap-2">{DEMO.map((d) => <button key={d.phone} className="chip" onClick={() => setLocal(d.phone)}>{tr(d.label)}</button>)}</div>
                </div>)}
            </div>)}

          {step === 'code' && (
            <div className="animate-fadeUp">
              <button className="mb-5 text-sm font-semibold text-brand-ink hover:underline" onClick={() => { setStep('phone'); setErr(null) }}>← {t('login.changeNumber', 'Change number')}</button>
              <h2 className="font-display text-[28px] font-extrabold leading-tight">{t('login.code', 'Enter the 6-digit code')}</h2>
              <p className="mt-2 flex items-center gap-2 text-[15px] text-muted"><CheckCheck className="h-4 w-4 text-brand" />{t('login.sent', 'Sent to your WhatsApp')} · <b className="tnum text-ink">{full}</b></p>
              <div className="mt-8"><OtpBoxes value={code} onChange={(v) => { setCode(v); setAutofilled(false) }} disabled={busy} autoFocus /></div>
              {!!cfg.data?.otp_accept_any && <p className="mt-3 rounded-xl bg-accent-soft px-3 py-2 text-xs font-semibold text-[rgb(150_92_0)]">Demo mode: any 6 digits will sign you in.</p>}
              {autofilled && <p className="mt-3 flex items-center gap-2 text-xs font-medium text-brand-ink"><Sparkles className="h-3.5 w-3.5" />{tr('Auto-filled from the simulated WhatsApp (development only)')}</p>}
              {err && <p className="mt-3 text-sm font-medium text-danger">{err}</p>}
              <button className="btn btn-primary btn-lg mt-6 w-full" disabled={code.length !== 6 || busy} onClick={() => verify()}>{busy ? <Spinner /> : <ShieldCheck className="h-5 w-5" />}{t('login.verify', 'Continue')}</button>
              <button className="btn btn-ghost mt-3 w-full" disabled={wait > 0 || busy} onClick={send}>{wait > 0 ? `${t('login.resend', 'Resend code')} (${wait}s)` : t('login.resend', 'Resend code')}</button>
            </div>)}

          {step === 'choose' && choose && (
            <div className="animate-fadeUp">
              <h2 className="font-display text-[28px] font-extrabold leading-tight">{t('login.choose', 'Which business?')}</h2>
              <p className="mt-2 text-[15px] text-muted">{tr('This number belongs to more than one business.')}</p>
              <div className="mt-6 space-y-2.5">
                {choose.businesses.map((b) => (
                  <button key={b.id} className="flex w-full items-center gap-4 rounded-2xl border border-line bg-surface p-4 text-left transition hover:border-brand hover:shadow-card"
                    onClick={async () => { setBusy(true); try { await selectBusiness(choose.ticket, b.id); nav('/', { replace: true }) } catch (e) { setErr((e as Error).message) } finally { setBusy(false) } }}>
                    <span className="grid h-11 w-11 place-items-center rounded-xl bg-brand-soft text-brand-ink"><Building2 className="h-5 w-5" /></span>
                    <span className="flex-1"><span className="block font-semibold">{b.name}</span><span className="text-xs text-muted">{b.role}</span></span><ArrowRight className="h-4 w-4 text-muted" />
                  </button>))}
              </div>
              {err && <p className="mt-3 text-sm font-medium text-danger">{err}</p>}
            </div>)}
        </div>
        <p className="mx-auto max-w-[400px] text-center text-xs text-muted">{tr('By continuing you agree to the')} <a className="underline" href="/terms.html">{tr('Terms')}</a> {tr('and')} <a className="underline" href="/privacy.html">{tr('Privacy Policy')}</a>.</p>
      </section>
    </div>
  )
}
