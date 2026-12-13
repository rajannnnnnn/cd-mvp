import { useEffect, useMemo, useRef, useState, type ReactNode } from 'react'
import { useNavigate, useSearchParams } from 'react-router-dom'
import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query'
import { ArrowLeft, ArrowRight, Check, CheckCircle2, LogOut, MessageCircle, PartyPopper, Phone, Rocket, Sparkles, Store, Tag } from 'lucide-react'
import { api, ok, type Schemas } from '@/api/client'
import { useAuth } from '@/auth/AuthProvider'
import { usePublicConfig } from '@/api/hooks'
import { startEmbeddedSignup } from '@/features/settings/signup'
import { blank, DURATIONS, fieldErrors, toPolicy, variantFields, type Draft, type ItemKind } from '@/features/catalog/draft'
import { SimplePricing } from '@/features/catalog/Products'
import { AboutFields, HoursEditor, hoursErrors, hoursPayload, parseHours, PayChips, type DayHours } from '@/features/settings/business-fields'
import { CategoryField } from '@/features/catalog/CategoryField'
import { categoriesOf } from '@/features/catalog/category'
import { shopUrl } from '@/lib/slug'
import { cx } from '@/lib/format'
import { Badge, Field, focusFirstInvalid, Logo, Segmented, SignOutConfirm, Spinner, Switch, useToast } from '@/ui'
import { tr } from '@/i18n/tr'
import { FormSkeleton } from '@/ui/skeletons'
import { clearDraftGroup, useDraft } from '@/lib/drafts'
import { Pictures } from '@/features/catalog/Pictures'
import { BusinessEmailEditor } from '@/features/settings/BusinessEmail'

type Onb = Schemas['OnboardingOut']
type StepKey = Onb['steps'][number]['key']
const ORDER: StepKey[] = ['business', 'details', 'products', 'whatsapp', 'live']
const ICON: Record<StepKey, ReactNode> = {
  business: <Store className="h-4 w-4" />, details: <Tag className="h-4 w-4" />, products: <Tag className="h-4 w-4" />, whatsapp: <Phone className="h-4 w-4" />,
  live: <Rocket className="h-4 w-4" />,
}
const SHORT: Record<StepKey, string> = { business: 'Your business', details: 'All about your business', products: 'What you offer', whatsapp: 'WhatsApp', live: 'Go live' }
type Offering = 'products' | 'services' | 'both'
const OFFERING: { value: Offering; label: string }[] = [{ value: 'products', label: 'Products' }, { value: 'services', label: 'Services' }, { value: 'both', label: 'Both' }]

/** "Step 2 of 5": every step says where it is. */
function StepHead({ k, title, sub }: { k: StepKey; title: string; sub: string }) {
  const i = ORDER.indexOf(k)
  return (
    <div>
      <div className="flex items-center gap-2 text-xs font-bold uppercase tracking-wide text-muted">
        <span>{tr('Step')} {i + 1} {tr('of')} {ORDER.length}</span>
      </div>
      <div className="mt-2 h-1.5 overflow-hidden rounded-full bg-surface2"><div className="h-full rounded-full bg-brand transition-all" style={{ width: `${((i + 1) / ORDER.length) * 100}%` }} /></div>
      <h2 className="mt-5 font-display text-[26px] font-extrabold leading-tight">{title}</h2>
      <p className="mt-1.5 text-[15px] text-muted">{sub}</p>
    </div>
  )
}

function useOnboarding() { return useQuery({ queryKey: ['onboarding'], queryFn: () => ok(api.GET('/api/v1/onboarding')) }) }

function Nav({ back, next, nextLabel, busy, nextDisabled }: { back?: () => void; next?: () => void; nextLabel?: string; busy?: boolean; nextDisabled?: boolean }) {
  return (
    <div className="mt-8 flex flex-wrap items-center gap-3">
      {back && <button type="button" className="btn btn-ghost" onClick={back}><ArrowLeft className="h-4 w-4" /> {tr('Back')}</button>}
      <div className="flex-1" />
      {next && <button type="button" className="btn btn-primary btn-lg" disabled={busy || nextDisabled} onClick={next}>{busy ? <Spinner /> : null}{nextLabel ?? tr('Continue')} <ArrowRight className="h-4 w-4" /></button>}
    </div>
  )
}

/* ------------------------------------------------------------------ 1. the business (creates it) */
function BusinessStep({ onLeave }: { onLeave: () => void }) {
  const { adopt } = useAuth(); const toast = useToast()
  const cats = useQuery({ queryKey: ['ob-cats'], queryFn: () => ok(api.GET('/api/v1/onboarding/categories')), staleTime: Infinity })
  const [name, setName] = useDraft('setup.name', ''); const [owner, setOwner] = useDraft('setup.owner', ''); const [category, setCategory] = useDraft('setup.category', ''); const [address, setAddress] = useDraft('setup.address', '')
  const [offering, setOffering] = useDraft<Offering | ''>('setup.offering', '')
  const [slug, setSlug] = useState(''); const [slugTouched, setSlugTouched] = useState(false)
  const [check, setCheck] = useState<Schemas['SlugCheck'] | null>(null)
  useEffect(() => { if (!slugTouched) setSlug(name.toLowerCase().normalize('NFKD').replace(/[^a-z0-9]+/g, '-').replace(/^-|-$/g, '').slice(0, 34)) }, [name, slugTouched])
  useEffect(() => {
    if (slug.length < 2) { setCheck(null); return }
    const id = setTimeout(() => { ok(api.GET('/api/v1/onboarding/slug', { params: { query: { slug } } })).then(setCheck).catch(() => setCheck(null)) }, 350)
    return () => clearTimeout(id)
  }, [slug])
  const create = useMutation({
    mutationFn: async () => {
      const r = await ok(api.POST('/api/v1/onboarding/business', { body: { name: name.trim(), owner_name: owner.trim(), category: category || null, address: address.trim() || null, slug: check?.available ? check.slug : (check?.suggestion ?? null), offering: offering || null } }))
      clearDraftGroup('setup.')
      await adopt(r)
      const me = await ok(api.GET('/api/v1/auth/me'))
      window.location.assign(shopUrl(me.business!.slug!, '/onboarding?step=details'))      // the shop's own address from here on
    },
    onError: (e) => toast((e as Error).message, 'error'),
  })
  const [tried, setTried] = useState(false)
  const form = useRef<HTMLFormElement>(null)
  const errs = {
    name: name.trim().length >= 2 ? undefined : tr('Enter your business name'),
    owner: owner.trim().length >= 1 ? undefined : tr('Enter your name'),
    slug: slug.length >= 2 ? undefined : tr('Choose a web address'),
  }
  const valid = !errs.name && !errs.owner && !errs.slug
  const go = () => { setTried(true); if (!valid) { setTimeout(() => focusFirstInvalid(form.current), 30); return } create.mutate() }
  return (
    <form ref={form} onSubmit={(e) => { e.preventDefault(); go() }}>
      <StepHead k="business" title={tr('Tell us about your business')} sub={tr('For any business: a store, a pharmacy, a clinic, a salon, a coaching centre, an online seller or a service provider.')} />
      <div className="mt-6 space-y-4">
        <Field label={tr('Business name')} hint={tr('The name your customers know')} required error={tried ? errs.name : undefined}><input maxLength={80} className="input" autoFocus autoComplete="organization" value={name} onChange={(e) => setName(e.target.value)} placeholder={tr('Business name')} /></Field>
        <Field label={tr('Your name')} required error={tried ? errs.owner : undefined}><input maxLength={80} className="input" autoComplete="name" value={owner} onChange={(e) => setOwner(e.target.value)} placeholder={tr('Your name')} /></Field>
        <div className="grid gap-4 sm:grid-cols-2">
          <Field label={tr('Type of business')}><select className="select" value={category} onChange={(e) => setCategory(e.target.value)}><option value="" disabled hidden>{tr('Choose…')}</option>{cats.data?.map((c) => <option key={c}>{c}</option>)}</select></Field>
          <Field label={tr('Do you sell products, offer services, or both?')}><Segmented value={offering as Offering} onChange={setOffering} options={OFFERING.map((o) => ({ ...o, label: tr(o.label) }))} /></Field>
        </div>
        <Field label={tr('Address')} hint={tr('Your full address, with a landmark if it helps people find you')}><textarea maxLength={500} rows={3} className="textarea" autoComplete="street-address" value={address} onChange={(e) => setAddress(e.target.value)} placeholder={tr('Full address')} /></Field>
        <Field label={tr('Your web address')} hint={check && !check.available ? (check.reason ?? undefined) : undefined} required error={tried ? errs.slug : undefined}>
          <div className="flex items-stretch overflow-hidden rounded-xl border border-line bg-surface focus-within:border-brand focus-within:ring-4 focus-within:ring-brand/15">
            <span className="grid place-items-center border-r border-line bg-surface2 px-3 text-sm text-muted">{window.location.host}/</span>
            <input maxLength={40} className="min-w-0 flex-1 bg-transparent px-3 py-3 font-semibold outline-none" value={slug} onChange={(e) => { setSlugTouched(true); setSlug(e.target.value.toLowerCase().replace(/[^a-z0-9-]/g, '')) }} aria-label={tr('Your web address')} />
            {check && <span className={cx('grid place-items-center px-3 text-xs font-bold', check.available ? 'text-brand-ink' : 'text-danger')}>{check.available ? tr('Available') : tr('Taken')}</span>}
          </div>
          {check && !check.available && <p className="mt-1.5 text-xs text-muted">{tr('We’ll use')} <b>{check.suggestion}</b> {tr('unless you change it.')}</p>}
        </Field>
      </div>
      <Nav next={go} busy={create.isPending} nextLabel={tr('Create my business')} />
      <div className="mt-5 text-center"><button type="button" className="text-sm font-semibold text-muted underline hover:text-ink" onClick={onLeave}>{tr('Cancel and sign out')}</button></div>
    </form>
  )
}

/* ------------------------------------------------------------------ 2. shop details */
/* The first section again, once the shop exists (Back from "Shop details"): the same form with what was entered, saved only when Next is pressed. The web address stays as it is. */
function BusinessEdit({ onNext }: { onNext: () => void }) {
  const toast = useToast(); const qc = useQueryClient()
  const cats = useQuery({ queryKey: ['ob-cats'], queryFn: () => ok(api.GET('/api/v1/onboarding/categories')), staleTime: Infinity })
  const biz = useQuery({ queryKey: ['business'], queryFn: () => ok(api.GET('/api/v1/business')) })
  const [name, setName] = useState(''); const [category, setCategory] = useState(''); const [address, setAddress] = useState('')
  const [offering, setOffering] = useState<Offering | ''>(''); const [seeded, setSeeded] = useState(false); const [tried, setTried] = useState(false)
  useEffect(() => {
    if (biz.data && !seeded) {
      const p = (biz.data.profile ?? {}) as Record<string, any>
      setName(biz.data.name); setCategory(p.category ?? ''); setAddress(p.address ?? p.city ?? ''); setOffering(p.offering ?? ''); setSeeded(true)
    }
  }, [biz.data])   // eslint-disable-line react-hooks/exhaustive-deps
  const save = useMutation({
    mutationFn: async () => {
      await ok(api.PATCH('/api/v1/business', { body: { name: name.trim(), profile: { category: category || null, address: address.trim() || null, offering: offering || null } } }))
      await qc.invalidateQueries({ queryKey: ['business'] }); await qc.invalidateQueries({ queryKey: ['onboarding'] })
    },
    onSuccess: onNext, onError: (e) => toast((e as Error).message, 'error'),
  })
  const nameErr = name.trim().length >= 2 ? undefined : tr('Enter your business name')
  const press = () => { setTried(true); if (!nameErr) save.mutate() }
  return (
    <form onSubmit={(e) => { e.preventDefault(); press() }}>
      <StepHead k="business" title={tr('Tell us about your business')} sub={tr('You can change all of this later in Settings.')} />
      {biz.isLoading ? <FormSkeleton fields={4} /> : (
        <div className="mt-6 space-y-4">
          <Field label={tr('Business name')} hint={tr('The name your customers know')} required error={tried ? nameErr : undefined}><input maxLength={80} className="input" value={name} onChange={(e) => setName(e.target.value)} placeholder={tr('Business name')} /></Field>
          <div className="grid gap-4 sm:grid-cols-2">
            <Field label={tr('Type of business')}><select className="select" value={category} onChange={(e) => setCategory(e.target.value)}><option value="" disabled hidden>{tr('Choose…')}</option>{cats.data?.map((c) => <option key={c}>{c}</option>)}</select></Field>
            <Field label={tr('Do you sell products, offer services, or both?')}><Segmented value={offering as Offering} onChange={setOffering} options={OFFERING.map((o) => ({ ...o, label: tr(o.label) }))} /></Field>
          </div>
          <Field label={tr('Address')} hint={tr('Your full address, with a landmark if it helps people find you')}><textarea maxLength={500} rows={3} className="textarea" value={address} onChange={(e) => setAddress(e.target.value)} placeholder={tr('Full address')} /></Field>
          <Field label={tr('Your web address')} hint={tr('Change it in Settings')}>
            <div className="flex items-stretch overflow-hidden rounded-xl border border-line bg-surface2/60"><span className="grid place-items-center border-r border-line px-3 text-sm text-muted">{window.location.host}/</span><span className="min-w-0 flex-1 px-3 py-3 font-semibold">{biz.data?.slug}</span></div>
          </Field>
        </div>)}
      <Nav next={press} busy={save.isPending} nextLabel={tr('Continue')} />
    </form>
  )
}

function DetailsStep({ onDone, onBack }: { onDone: () => void; onBack: () => void }) {
  const toast = useToast(); const qc = useQueryClient()
  const biz = useQuery({ queryKey: ['business'], queryFn: () => ok(api.GET('/api/v1/business')) })
  const p = (biz.data?.profile ?? {}) as Record<string, any>
  // What is typed is kept on this device (drafts) until it is saved, so a reload or a closed tab loses nothing. Saved values fill in only fields with no draft.
  const [about, setAbout] = useDraft('onb.details.about', ''); const [details, setDetails] = useDraft('onb.details.details', '')
  const [pay, setPay] = useDraft<string[]>('onb.details.pay', []); const [hours, setHours] = useDraft<DayHours>('onb.details.hours2', parseHours(null))
  const [byAppointment, setByAppointment] = useDraft('onb.details.appt', false); const [seeded, setSeeded] = useState(false)
  const [changingEmail, setChangingEmail] = useState(false)
  useEffect(() => {
    if (biz.data && !seeded) {
      setAbout((v) => v || (p.about ?? '')); setDetails((v) => v || (p.details ?? '')); setPay((v) => (v.length ? v : p.payment_modes ?? []))
      if (p.hours && typeof p.hours === 'object') { setHours(parseHours(p.hours)); setByAppointment(!!p.hours.appointment_only) }
      setSeeded(true)
    }
  }, [biz.data])   // eslint-disable-line react-hooks/exhaustive-deps
  const errs = hoursErrors(hours); const bad = Object.values(errs).some(Boolean)
  const save = useMutation({
    mutationFn: async () => {
      await ok(api.PATCH('/api/v1/business', { body: { profile: { about: about.trim() || null, details: details.trim() || null, payment_modes: pay, hours: hoursPayload(hours, byAppointment) } } }))
      clearDraftGroup('onb.details.')
      await qc.invalidateQueries({ queryKey: ['onboarding'] }); await qc.invalidateQueries({ queryKey: ['business'] })
    },
    onSuccess: onDone, onError: (e) => toast((e as Error).message, 'error'),
  })
  return (
    <div>
      <StepHead k="details" title={tr('All about your business')} sub={tr('The assistant answers customers only from what you write here and from what you offer.')} />
      <div className="mt-6 space-y-5">
        <AboutFields about={about} setAbout={setAbout} details={details} setDetails={setDetails} />
        <Field label={tr('Working hours')}>
          <div className="rounded-2xl border border-line/70 px-4 py-1"><HoursEditor hours={hours} setHours={(f) => setHours((h) => f(h))} errs={errs} canEdit /></div>
          <label className="mt-3 flex items-center gap-3 text-sm font-semibold"><Switch checked={byAppointment} onChange={setByAppointment} label={tr('By appointment only')} />{tr('By appointment only')}</label>
        </Field>
        <Field label={tr('How customers can pay')}><PayChips value={pay} onChange={setPay} /></Field>
        <Field label={tr('Pictures of your business')}><Pictures /></Field>
        <Field label={tr('Business email')} hint={tr('Optional. Payments, invoices, plan and support mail go here, never chats or alerts. We send a code to confirm it.')}>
          {biz.data?.billing_email && !changingEmail
            ? <div className="flex flex-wrap items-center gap-3 rounded-xl border border-line px-4 py-3"><span className="font-medium">{biz.data.billing_email}</span><Badge tone="green">{tr('Confirmed')}</Badge>
                <button type="button" className="ml-auto text-sm font-semibold text-muted underline hover:text-ink" onClick={() => setChangingEmail(true)}>{tr('Change')}</button></div>
            : <BusinessEmailEditor current={biz.data?.billing_email} onDone={() => setChangingEmail(false)} onCancel={biz.data?.billing_email ? () => setChangingEmail(false) : undefined} />}
        </Field>
      </div>
      <Nav back={onBack} next={() => save.mutate()} busy={save.isPending} nextDisabled={bad} />
    </div>
  )
}

/* ------------------------------------------------------------------ 3. products */
function ProductsStep({ onDone, onBack }: { onDone: () => void; onBack: () => void }) {
  const toast = useToast(); const qc = useQueryClient()
  const list = useQuery({ queryKey: ['products'], queryFn: () => ok(api.GET('/api/v1/products', { params: { query: { limit: 100 } } })) })
  const biz = useQuery({ queryKey: ['business'], queryFn: () => ok(api.GET('/api/v1/business')) })
  const offering = ((biz.data?.profile ?? {}) as Record<string, any>).offering
  // Kept on this device until saved; the private lowest price is never stored (dropped before the draft is written).
  const [kind, setKind] = useDraft<ItemKind | ''>('onb.item.kind', '')
  const item: ItemKind = kind || (offering === 'services' ? 'service' : 'product')
  const [name, setName] = useDraft('onb.item.name', ''); const [category, setCategory] = useDraft('onb.item.category', '')
  const fresh = (): Draft => ({ ...blank(true), disclosure: 'on_request' })
  const [d, setD] = useDraft<Draft>('onb.item.draft2', fresh(), (x) => ({ ...x, floor_price: '' }))
  const set = (p: Partial<Draft>) => setD((x) => ({ ...x, ...p }))
  const [priceErr, setPriceErr] = useState<string | null>(null)
  const [tried, setTried] = useState(false); const [form, setForm] = useState(0)          // form: bumped to start a clean form (the price box keeps its own text)
  const card = useRef<HTMLDivElement>(null)
  const found = fieldErrors(d)
  const nameErr = name.trim() ? undefined : tr('Give it a name')
  const problems = (nameErr ? 1 : 0) + Object.keys(found).length + (priceErr ? 1 : 0)
  const clear = () => { setTried(false); clearDraftGroup('onb.item.'); setName(''); setCategory(''); setKind(''); setD(fresh()); setPriceErr(null); setForm((n) => n + 1) }
  const press = () => { setTried(true); if (problems > 0) { setTimeout(() => focusFirstInvalid(card.current), 30); return } add.mutate() }
  const add = useMutation({
    mutationFn: () => ok(api.POST('/api/v1/products', { body: { kind: item, name: name.trim(), category: category.trim() || null, description: null, active: true, attributes: {},
      variants: [{ name: 'Standard', ...variantFields(d, item), is_default: true, active: true, attributes: {}, policy: toPolicy(d) }] } })),
    onSuccess: () => { clear(); qc.invalidateQueries({ queryKey: ['products'] }); qc.invalidateQueries({ queryKey: ['onboarding'] }); toast(tr('Saved')) },
    onError: (e) => toast((e as Error).message, 'error'),
  })
  const items = list.data?.items ?? []
  return (
    <div>
      <StepHead k="products" title={tr('What do you offer?')} sub={tr('Add at least one. Only the name is needed; add the rest later from the Products & services page.')} />
      {items.length > 0 && (
        <ul className="mt-5 divide-y divide-line/60 rounded-2xl border border-line/70 bg-surface">
          {items.map((p) => <li key={p.id} className="flex items-center gap-3 px-4 py-3"><CheckCircle2 className="h-4 w-4 text-brand" /><span className="flex-1 font-semibold">{p.name}</span><span className="rounded-full bg-surface2 px-2 py-0.5 text-[11px] font-bold text-muted">{p.kind === 'service' ? tr('Service') : tr('Product')}</span></li>)}
        </ul>)}
      <div className="mt-5 rounded-2xl border border-line/70 bg-surface2/50 p-4" ref={card}>
        <div className="mb-3 flex flex-wrap items-center justify-between gap-3"><span className="text-sm font-bold">{tr('New item')}</span>
          <Segmented value={item} onChange={(v) => setKind(v as ItemKind)} options={[{ value: 'product', label: tr('Product') }, { value: 'service', label: tr('Service') }]} /></div>
        <div className="grid gap-3 sm:grid-cols-2">
          <Field label={tr('Name')} required error={tried ? nameErr : undefined}><input maxLength={120} className="input" value={name} onChange={(e) => setName(e.target.value)} placeholder={item === 'service' ? tr('e.g. Haircut, Home cleaning, Consultation') : tr('Name')} /></Field>
          <Field label={tr('Category')}><CategoryField value={category} onChange={setCategory} options={categoriesOf(items)} placeholder={tr('Category')} /></Field>
          {item === 'service'
            ? <Field label={tr('How long it takes')}><select className="select" value={d.duration_min} onChange={(e) => set({ duration_min: e.target.value })}>{DURATIONS.map((o) => <option key={o.value} value={o.value}>{tr(o.label)}</option>)}</select></Field>
            : <Field label={tr('Availability')}><select className="select" value={d.availability} onChange={(e) => set({ availability: e.target.value })}><option value="in_stock">{tr('In stock')}</option><option value="limited">{tr('Limited')}</option><option value="made_to_order">{tr('Made to order')}</option><option value="out_of_stock">{tr('Out of stock')}</option></select></Field>}
        </div>
        <SimplePricing key={form} d={d} set={set} setKind={(k) => set({ disclosure: k })} errors={tried ? found : {}} onParseError={setPriceErr} />
        <div className="mt-4 flex justify-end gap-2 border-t border-line/60 pt-4">
          <button type="button" className="btn btn-ghost" onClick={clear}>{tr('Clear')}</button>
          <button type="button" className="btn btn-soft border border-brand/40" disabled={add.isPending} onClick={press}>{add.isPending ? <Spinner /> : <Check className="h-4 w-4" />} {item === 'service' ? tr('Save this service') : tr('Save this product')}</button>
        </div>
      </div>
      <Nav back={onBack} next={onDone} nextDisabled={items.length === 0} />
      {items.length === 0 && <p className="mt-2 text-right text-xs text-muted">{tr('Save at least one to continue.')}</p>}
    </div>
  )
}

/* ------------------------------------------------------------------ 4. WhatsApp */
function WhatsAppStep({ onDone, onBack }: { onDone: () => void; onBack: () => void }) {
  const toast = useToast(); const qc = useQueryClient(); const cfg = usePublicConfig()
  const biz = useQuery({ queryKey: ['business'], queryFn: () => ok(api.GET('/api/v1/business')) })
  const numbers = biz.data?.numbers ?? []
  const signup = (cfg.data as any)?.embedded_signup as { app_id: string; config_id: string; graph_version: string } | null | undefined
  const sim = !!cfg.data?.simulator_enabled
  const [busy, setBusy] = useState(false)
  const refresh = () => { qc.invalidateQueries({ queryKey: ['business'] }); qc.invalidateQueries({ queryKey: ['onboarding'] }) }
  const connect = async () => {
    if (!signup) return
    setBusy(true)
    try {
      const r = await startEmbeddedSignup(signup)
      await ok(api.POST('/api/v1/numbers/connect', { body: { code: r.code, waba_id: r.waba_id, phone_number_id: r.phone_number_id, coexistence: r.coexistence } }))
      refresh(); toast(tr('WhatsApp number connected'))
    } catch (e) { toast((e as Error).message, 'error') } finally { setBusy(false) }
  }
  const testNumber = useMutation({ mutationFn: () => ok(api.POST('/api/v1/numbers/test')), onSuccess: () => { refresh(); toast(tr('Test number added')) }, onError: (e) => toast((e as Error).message, 'error') })
  const skip = useMutation({ mutationFn: () => ok(api.POST('/api/v1/onboarding/steps', { body: { step: 'whatsapp', action: 'skip' } })), onSuccess: () => { qc.invalidateQueries({ queryKey: ['onboarding'] }); onDone() } })
  return (
    <div>
      <StepHead k="whatsapp" title={tr('Connect your WhatsApp number')} sub={tr('Your own WhatsApp Business app keeps working next to the assistant.')} />
      {numbers.length > 0 && (
        <ul className="mt-5 space-y-2">{numbers.map((n) => <li key={n.id} className="flex items-center gap-3 rounded-2xl border border-brand/40 bg-brand-soft/50 p-4"><CheckCircle2 className="h-5 w-5 text-brand" /><div className="flex-1"><b className="tnum">{n.display_phone}</b><div className="text-xs text-muted">{n.channel === 'simulator' ? tr('Test number') : tr('WhatsApp Business')} · {n.status}</div></div></li>)}</ul>)}
      <div className="mt-5 grid gap-3 sm:grid-cols-2">
        <button type="button" disabled={!signup || busy} onClick={connect} className="rounded-2xl border border-line bg-surface p-4 text-left transition hover:border-brand disabled:opacity-60">
          <MessageCircle className="h-6 w-6 text-brand" /><div className="mt-2 font-bold">{tr('Connect with Meta')}</div>
          <div className="text-[13px] text-muted">{signup ? tr('A short Facebook popup lets you choose your WhatsApp Business number.') : tr('Not switched on yet. We will connect your number with you.')}</div>
          {busy && <Spinner className="mt-2" />}
        </button>
        {sim && (
          <button type="button" disabled={testNumber.isPending} onClick={() => testNumber.mutate()} className="rounded-2xl border border-dashed border-line bg-surface p-4 text-left transition hover:border-brand">
            <Sparkles className="h-6 w-6 text-accent" /><div className="mt-2 font-bold">{tr('Use a test number')}</div>
            <div className="text-[13px] text-muted">{tr('Try the assistant with a simulated customer, without a real WhatsApp number.')}</div>
          </button>)}
      </div>
      <Nav back={onBack} next={() => (numbers.length ? onDone() : skip.mutate())} />
    </div>
  )
}

/* ------------------------------------------------------------------ 5. go live */
function LiveStep({ data, onBack, goto }: { data: Onb; onBack: () => void; goto: (k: StepKey) => void }) {
  const toast = useToast(); const qc = useQueryClient(); const nav = useNavigate()
  const live = useMutation({
    mutationFn: () => ok(api.POST('/api/v1/onboarding/go-live')),
    onSuccess: async () => { await qc.invalidateQueries(); toast(tr('You’re live!')); nav('/home', { replace: true }) },
    onError: (e) => toast((e as Error).message, 'error'),
  })
  const rows = data.steps.filter((s) => s.key !== 'live')
  const noNumber = !data.steps.find((s) => s.key === 'whatsapp')?.done
  return (
    <div>
      <StepHead k="live" title={tr('Ready when you are')} sub={tr('Your 14-day free trial starts now. No card needed, and you can pause the assistant any time. How the assistant talks, sells and bargains is in Settings → Assistant.')} />
      <ul className="mt-6 divide-y divide-line/60 rounded-2xl border border-line/70 bg-surface">
        {rows.map((s) => (
          <li key={s.key} className="flex items-center gap-3 px-4 py-3">
            {s.done ? <CheckCircle2 className="h-5 w-5 text-brand" /> : <span className="grid h-5 w-5 place-items-center rounded-full border border-line text-[11px] text-muted">{''}</span>}
            <div className="flex-1"><div className="text-sm font-semibold">{tr(s.title)}</div><div className="text-xs text-muted">{s.done ? tr('Done') : tr('Not done yet')}</div></div>
            {!s.done && <button className="btn btn-ghost btn-sm" onClick={() => goto(s.key)}>{tr('Do it now')}</button>}
          </li>))}
      </ul>
      {noNumber && <p className="mt-3 rounded-xl bg-accent-soft px-3.5 py-2.5 text-[13px] font-medium text-[rgb(150_92_0)]">{tr('No WhatsApp number is connected yet, so the assistant will start answering as soon as you connect one.')}</p>}
      <Nav back={onBack} next={() => live.mutate()} busy={live.isPending} nextDisabled={!data.ready_to_go_live} nextLabel={tr('Go live')} />
    </div>
  )
}

/* ------------------------------------------------------------------ the wizard */
export default function Onboarding() {
  const q = useOnboarding()
  const [sp, setSp] = useSearchParams()
  const nav = useNavigate()
  const { logout } = useAuth()
  const [askOut, setAskOut] = useState(false)
  const leave = async () => { await logout(); nav('/login', { replace: true }) }
  const data = q.data
  const firstOpen = useMemo(() => {
    if (!data) return 'business' as StepKey
    if (!data.has_business) return 'business' as StepKey
    return (data.steps.find((s) => !s.done && !s.skipped && s.key !== 'business')?.key ?? 'live') as StepKey
  }, [data])
  const asked = sp.get('step') as StepKey | null
  const active: StepKey = !data ? 'business' : !data.has_business ? 'business' : asked && ORDER.includes(asked) ? asked : firstOpen
  const idx = ORDER.indexOf(active)
  const go = (k: StepKey) => setSp({ step: k }, { replace: false })
  const next = () => go(ORDER[Math.min(ORDER.length - 1, idx + 1)])
  const back = () => go(ORDER[Math.max(0, idx - 1)])
  const stepState = (k: StepKey) => data?.steps.find((s) => s.key === k)
  useEffect(() => { if (data?.complete && !sp.get('step')) nav('/home', { replace: true }) }, [data?.complete])   // eslint-disable-line react-hooks/exhaustive-deps
  // Pin the step in the address. Without it the wizard followed the data: the first product added, or a number connected, marked the step done and the page moved on by itself.
  // The person moves on only by pressing Next (or Continue, or Skip).
  useEffect(() => { if (data?.has_business && !data.complete && !sp.get('step')) setSp({ step: firstOpen }, { replace: true }) }, [data?.has_business, data?.complete, firstOpen, sp])   // eslint-disable-line react-hooks/exhaustive-deps

  return (
    <div className="min-h-dvh bg-bg">
      <header className="mx-auto flex max-w-[1040px] items-center justify-between gap-3 px-5 py-5"><Logo /><div className="flex min-w-0 items-center gap-3"><span className="hidden truncate text-sm text-muted sm:inline">{data?.business?.name ?? ''}</span><button type="button" className="btn btn-outline btn-sm shrink-0" onClick={() => setAskOut(true)}><LogOut className="h-4 w-4" />{tr('Sign out')}</button></div></header>
      <div className="mx-auto grid max-w-[1040px] grid-cols-[minmax(0,1fr)] gap-8 px-5 pb-16 lg:grid-cols-[240px_minmax(0,1fr)]">
        <nav aria-label={tr('Setup steps')} className="min-w-0 lg:sticky lg:top-6 lg:self-start">
          <ol className="flex gap-2 overflow-x-auto pb-1 lg:flex-col lg:gap-1 lg:overflow-visible">
            {ORDER.map((k, i) => {
              const st = stepState(k); const done = k === 'business' ? !!data?.has_business : !!st?.done; const here = k === active
              const locked = !data?.has_business && k !== 'business'
              return (
                <li key={k}>
                  <button type="button" disabled={locked} onClick={() => go(k)} aria-current={here ? 'step' : undefined}
                    className={cx('flex w-full items-center gap-3 whitespace-nowrap rounded-xl px-3 py-2.5 text-left text-sm font-semibold transition', here ? 'bg-brand-soft text-brand-ink' : 'text-muted hover:bg-surface2', locked && 'opacity-50')}>
                    <span className={cx('grid h-6 w-6 shrink-0 place-items-center rounded-full text-[11px] font-bold', done ? 'bg-brand text-white' : here ? 'bg-brand-ink text-white' : 'bg-surface2')}>{done ? <Check className="h-3.5 w-3.5" /> : i + 1}</span>
                    <span className="flex-1">{tr(SHORT[k])}</span>
                  </button>
                </li>)
            })}
          </ol>
        </nav>
        <main className="card min-w-0 p-5 sm:p-8">
          {q.isLoading && <FormSkeleton fields={5} />}
          {data && !data.has_business && active === 'business' && <BusinessStep onLeave={() => setAskOut(true)} />}
          {data && data.has_business && active === 'business' && <BusinessEdit onNext={next} />}
          {data && active === 'details' && <DetailsStep onDone={next} onBack={back} />}
          {data && active === 'products' && <ProductsStep onDone={next} onBack={back} />}
          {data && active === 'whatsapp' && <WhatsAppStep onDone={next} onBack={back} />}
          {data && active === 'live' && <LiveStep data={data} onBack={back} goto={go} />}
        </main>
      </div>
      <SignOutConfirm open={askOut} onClose={() => setAskOut(false)} onConfirm={leave} />
    </div>
  )
}
