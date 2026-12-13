import { useState } from 'react'
import { useMutation, useQueryClient } from '@tanstack/react-query'
import { api, ok } from '@/api/client'
import { Field, Spinner, useToast } from '@/ui'
import { tr } from '@/i18n/tr'

const EMAIL = /^[^@\s,;<>]+@[^@\s,;<>]+\.[^@\s,;<>]+$/

/* The business email (ADR 0084): one address for everything about the business (payments and invoices, plan and usage, support, account),
   never chats, hand-overs or pings. Kept only once proven: a code goes to the address from authenticator@ and must come back here.
   Used by Settings → Business and by onboarding. `onDone` runs after the address is confirmed. */
export function BusinessEmailEditor({ current, onDone, onCancel }: { current?: string | null; onDone?: (email: string) => void; onCancel?: () => void }) {
  const toast = useToast(); const qc = useQueryClient()
  const [email, setEmail] = useState(current ?? '')
  const [sentTo, setSentTo] = useState<string | null>(null)
  const [code, setCode] = useState('')
  const valid = EMAIL.test(email.trim())
  const send = useMutation({
    mutationFn: () => ok(api.POST('/api/v1/business/email/code', { body: { email: email.trim() } })),
    onSuccess: (r) => { setSentTo(r.email); setCode(''); toast(tr('Code sent to {email}', { email: r.email })) },
    onError: (e) => toast((e as Error).message, 'error'),
  })
  const verify = useMutation({
    mutationFn: () => ok(api.POST('/api/v1/business/email/verify', { body: { email: sentTo ?? '', code: code.trim() } })),
    onSuccess: (r) => { qc.invalidateQueries({ queryKey: ['business'] }); toast(tr('Business email confirmed')); onDone?.(r.billing_email) },
    onError: (e) => toast((e as Error).message, 'error'),
  })
  if (sentTo) return (
    <div className="space-y-3">
      <p className="text-sm text-muted">{tr('We sent a 6-digit code to')} <b className="text-ink">{sentTo}</b> {tr('from authenticator@. It works for 10 minutes. Check spam if you do not see it.')}</p>
      <Field label={tr('Code from the email')}>
        <input inputMode="numeric" autoComplete="one-time-code" maxLength={6} className="input max-w-[12rem] text-center text-lg font-bold tracking-[0.3em]" autoFocus
          value={code} onChange={(e) => setCode(e.target.value.replace(/\D/g, ''))} onKeyDown={(e) => { if (e.key === 'Enter' && code.length === 6) verify.mutate() }} />
      </Field>
      <div className="flex flex-wrap gap-2">
        <button type="button" className="btn btn-primary" disabled={code.length !== 6 || verify.isPending} onClick={() => verify.mutate()}>{verify.isPending ? <Spinner /> : null}{tr('Confirm email')}</button>
        <button type="button" className="btn btn-outline" disabled={send.isPending} onClick={() => send.mutate()}>{tr('Send a new code')}</button>
        <button type="button" className="btn btn-ghost" onClick={() => { setSentTo(null); setCode('') }}>{tr('Use another address')}</button>
      </div>
    </div>
  )
  return (
    <div className="space-y-3">
      <Field label={tr('Email address')} error={email.trim() && !valid ? tr('That does not look like an email address') : undefined}>
        <input type="email" autoComplete="email" maxLength={254} className="input" value={email} onChange={(e) => setEmail(e.target.value)} placeholder={tr('you@example.com')}
          onKeyDown={(e) => { if (e.key === 'Enter' && valid) { e.preventDefault(); send.mutate() } }} />
      </Field>
      <div className="flex flex-wrap gap-2">
        <button type="button" className="btn btn-primary" disabled={!valid || send.isPending || email.trim().toLowerCase() === (current ?? '').toLowerCase()} onClick={() => send.mutate()}>
          {send.isPending ? <Spinner /> : null}{tr('Send code')}</button>
        {onCancel && <button type="button" className="btn btn-outline" onClick={onCancel}>{tr('Cancel')}</button>}
      </div>
    </div>
  )
}
