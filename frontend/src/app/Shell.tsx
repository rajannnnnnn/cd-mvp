import { Suspense, useEffect, useMemo, useState } from 'react'
import { Link, NavLink, Outlet, useLocation, useNavigate } from 'react-router-dom'
import { useQueryClient } from '@tanstack/react-query'
import { BarChart3, Building2, ChevronDown, CreditCard, FileText, Home, Inbox, KanbanSquare, LogOut, Megaphone, MessageCircle, Mic2, Moon, MoreHorizontal, Package, Play, Settings, ShieldCheck, Sun, Users } from 'lucide-react'
import { useAuth } from '@/auth/AuthProvider'
import { useT } from '@/i18n'
import { Avatar, Badge, Logo, Skeleton, SignOutConfirm, Switch, Modal, useToast } from '@/ui'
import { cx } from '@/lib/format'
import { tokens } from '@/auth/tokens'
import { startLive } from '@/api/live'
import { useBusiness, useOverview, usePublicConfig } from '@/api/hooks'
import { api, ok } from '@/api/client'
import { currentTheme, setTheme, type Theme } from '@/lib/theme'
import { tr } from '@/i18n/tr'
import { useBilling } from '@/features/billing/hooks'
import { RouteSkeleton } from '@/ui/skeletons'
import { lastSalesView } from './ChatsLayout'
import { Welcome } from '@/features/onboarding/Welcome'

type Item = { to: string; icon: any; key: string; label: string; badge?: number; dev?: boolean; owner?: boolean; also?: string[] }

/** `booting`: we are still finding out who is signed in. The frame (menu, buttons) is drawn for real from the stored sign-in; only the names and the page area are placeholders. */
export default function Shell({ booting = false }: { booting?: boolean }) {
  const { me, role: authRole, logout, switchBusiness, reload } = useAuth()
  const role = authRole ?? tokens.get()?.role ?? 'owner'
  const { t } = useT()
  const qc = useQueryClient()
  const nav = useNavigate()
  const loc = useLocation()
  const toast = useToast()
  const cfg = usePublicConfig()
  const isOwner = role === 'owner' || role === 'staff'
  const biz = useBusiness(isOwner && !booting)
  const ov = useOverview(14, isOwner && !booting)
  const bill = useBilling(role === 'owner' && !booting)
  const [theme, setThemeState] = useState<Theme>(currentTheme())
  const [more, setMore] = useState(false)
  const [menu, setMenu] = useState(false)
  const [out, setOut] = useState(false)

  useEffect(() => (isOwner && !booting ? startLive(qc) : undefined), [qc, isOwner, booting])
  useEffect(() => { setMore(false); setMenu(false) }, [loc.pathname])

  const needs = (ov.data?.today.open_handoffs ?? 0) + (ov.data?.today.pending_deals ?? 0)
  const items: Item[] = useMemo(() => isOwner ? [
    { to: '/home', icon: Home, key: 'nav.home', label: tr('Home') },
    { to: '/chats', icon: MessageCircle, key: 'nav.sales', label: tr('Sales'), also: ['/pipeline', '/try'] },
    { to: '/inbox', icon: Inbox, key: 'nav.inbox', label: tr('For you'), badge: needs },
    { to: '/products', icon: Package, key: 'nav.products', label: tr('Products & services') },
    { to: '/offers', icon: Megaphone, key: 'nav.offers', label: tr('Offers') },
    { to: '/customers', icon: Users, key: 'nav.customers', label: tr('Customers') },
    { to: '/analytics', icon: BarChart3, key: 'nav.analytics', label: tr('Analytics'), also: ['/reports'] },
    { to: '/billing', icon: CreditCard, key: 'nav.billing', label: tr('Billing'), owner: true },
    { to: '/settings', icon: Settings, key: 'nav.settings', label: tr('Settings') },
  ] : [], [isOwner, needs])
  const sibling = (i: Item) => !!i.also?.some((p) => loc.pathname === p || loc.pathname.startsWith(`${p}/`))     // pages that live under this menu entry
  const visible = items.filter((i) => (!i.dev || cfg.data?.simulator_enabled) && (!i.owner || role === 'owner'))
  const mobile = isOwner ? visible.slice(0, 4) : visible
  const aiPaused = biz.data ? !biz.data.ai_enabled : false      // say nothing while the assistant works; only speak up when it is off
  const bd = bill.data
  const banner = !bd ? null : bd.state === 'trial_ended' || bd.state === 'canceled' ? { tone: 'bad', text: tr('Your plan has ended and the assistant is paused.') }
    : bd.status === 'past_due' ? { tone: 'warn', text: tr('A payment is overdue.') }
    : bd.status === 'trialing' && (bd.trial_days_left ?? 99) <= 3 ? { tone: 'warn', text: tr('{n} days left in your free trial.', { n: bd.trial_days_left ?? 0 }) } : null

  const flipTheme = () => { const n: Theme = theme === 'dark' ? 'light' : 'dark'; setTheme(n); setThemeState(n) }

  return (
    <div className="min-h-dvh lg:grid lg:grid-cols-[264px_minmax(0,1fr)]">
      <aside className="sticky top-0 hidden h-dvh flex-col gap-1 border-r border-line/70 bg-surface px-3 py-4 lg:flex">
        <div className="px-3 pb-4 pt-1"><Logo /></div>
        {isOwner && (
          <div className="mx-1 mb-3 rounded-2xl border border-line/70 bg-surface2/60 p-3">
            <div className="flex items-center justify-between gap-2">
              <div className="min-w-0">{booting ? <Skeleton className="h-4 w-32" /> : <div className="truncate text-sm font-bold">{me?.business?.name ?? '—'}</div>}
                <PlanBadge b={bill.data} />
                {aiPaused && <div className="flex items-center gap-1.5 text-xs text-muted"><span className="h-2 w-2 rounded-full bg-muted" />{t('ai.paused', 'AI assistant paused')}</div>}</div>
            </div>
          </div>)}
        <nav className="flex flex-1 flex-col gap-0.5 overflow-y-auto">
          {visible.map((i) => (
            <NavLink key={i.to} to={i.to === '/chats' ? lastSalesView() : i.to} className={({ isActive }) => cx('nav-item', (isActive || sibling(i)) && 'nav-item-active')}>
              <i.icon className="h-[18px] w-[18px]" /><span className="flex-1">{t(i.key, i.label)}</span>
              {!!i.badge && <span className="grid min-w-5 place-items-center rounded-full bg-danger px-1.5 text-[11px] font-bold text-white">{i.badge}</span>}
            </NavLink>))}
        </nav>
        <div className="mt-2 flex items-center gap-1 border-t border-line/70 pt-3">
          <button className="flex min-w-0 flex-1 items-center gap-3 rounded-xl px-2 py-2 text-left hover:bg-surface2" onClick={() => setMenu(true)}>
            {booting ? <Skeleton className="h-[34px] w-[34px] shrink-0 !rounded-full" /> : <Avatar name={me?.name ?? me?.phone} size={34} />}
            <div className="min-w-0 flex-1">{booting ? <div className="space-y-1.5"><Skeleton className="h-3.5 w-24" /><Skeleton className="h-3 w-28" /></div> : <><div className="truncate text-sm font-semibold">{me?.name ?? tr('You')}</div><div className="truncate text-xs text-muted">{me?.phone}</div></>}</div>
            <ChevronDown className="h-4 w-4 text-muted" />
          </button>
          <button className="btn btn-ghost btn-icon shrink-0" onClick={flipTheme} aria-label={tr('Theme')}>{theme === 'dark' ? <Sun className="h-[18px] w-[18px]" /> : <Moon className="h-[18px] w-[18px]" />}</button>
        </div>
      </aside>

      <div className="flex min-w-0 flex-col pb-[76px] lg:pb-0">
        <header className={cx('sticky top-0 z-30 flex items-center gap-3 border-b border-line/70 bg-bg/85 px-4 py-2.5 backdrop-blur lg:px-8', !me?.impersonated && 'lg:hidden')}>
          <div className="lg:hidden"><Logo size={28} wordmark={false} /></div>
          <div className="min-w-0 flex-1 lg:hidden">{booting ? <Skeleton className="h-4 w-40" /> : <div className="flex min-w-0 items-center gap-2"><div className="truncate text-sm font-bold">{me?.business?.name ?? t('nav.operator', 'Operator console')}</div><PlanBadge b={bill.data} compact /></div>}</div>
          <div className="hidden flex-1 lg:block" />
          <button className="btn btn-ghost btn-icon lg:hidden" onClick={flipTheme} aria-label={tr('Theme')}>{theme === 'dark' ? <Sun className="h-[18px] w-[18px]" /> : <Moon className="h-[18px] w-[18px]" />}</button>
          <button className="grid h-11 w-11 place-items-center lg:hidden" onClick={() => setMenu(true)} aria-label={tr('Account')}><Avatar name={me?.name ?? me?.phone} size={32} /></button>
        </header>
        {banner && <Link to="/billing" className={cx('block px-4 py-2 text-center text-[13px] font-semibold lg:px-8', banner.tone === 'bad' ? 'bg-danger text-white' : 'bg-accent-soft text-[rgb(150_92_0)]')}>{banner.text} <span className="underline">{tr('Open billing')}</span></Link>}
        <main className="min-w-0 flex-1">{booting ? <RouteSkeleton /> : <Suspense fallback={<RouteSkeleton />}><Outlet /></Suspense>}</main>
        {!booting && <Welcome />}
      </div>

      <nav className="fixed inset-x-0 bottom-0 z-40 grid border-t border-line/70 bg-surface/95 pb-[env(safe-area-inset-bottom)] backdrop-blur lg:hidden" style={{ gridTemplateColumns: `repeat(${isOwner ? 5 : 1}, 1fr)` }}>
        {mobile.map((i) => (
          <NavLink key={i.to} to={i.to === '/chats' ? lastSalesView() : i.to} className={({ isActive }) => cx('relative flex flex-col items-center gap-0.5 py-2.5 text-[11px] font-semibold', isActive || sibling(i) ? 'text-brand-ink' : 'text-muted')}>
            <i.icon className="h-5 w-5" />{t(i.key, i.label)}
            {!!i.badge && <span className="absolute right-[26%] top-1.5 grid min-w-4 place-items-center rounded-full bg-danger px-1 text-[11px] font-bold text-white">{i.badge}</span>}
          </NavLink>))}
        {isOwner && <button onClick={() => setMore(true)} className="flex flex-col items-center gap-0.5 py-2.5 text-[11px] font-semibold text-muted"><MoreHorizontal className="h-5 w-5" />{tr('More')}</button>}
      </nav>

      <Modal open={more} onClose={() => setMore(false)} title={tr('More')}>
        <div className="grid grid-cols-3 gap-3">
          {visible.filter((i) => !mobile.includes(i)).map((i) => (
            <NavLink key={i.to} to={i.to === '/chats' ? lastSalesView() : i.to} className="flex flex-col items-center gap-2 rounded-2xl bg-surface2 px-2 py-4 text-center text-xs font-semibold"><i.icon className="h-6 w-6 text-brand-ink" />{t(i.key, i.label)}</NavLink>))}
        </div>
      </Modal>

      <SignOutConfirm open={out} onClose={() => setOut(false)} onConfirm={async () => { await logout(); nav('/login') }} />
      <Modal open={menu} onClose={() => setMenu(false)} title={me?.name ?? tr('Account')}>
        <div className="space-y-4">
          <div className="flex items-center gap-3"><Avatar name={me?.name ?? me?.phone} size={46} /><div><div className="font-semibold">{me?.name}</div><div className="text-sm text-muted">{me?.phone} · {role}</div></div></div>
          {(me?.businesses?.length ?? 0) > 1 && (
            <div><div className="panel-title mb-2">{tr('Switch business')}</div>
              <div className="space-y-1.5">{me!.businesses.map((b) => (
                <button key={b.id} onClick={() => { switchBusiness(b.id); nav('/home') }} className={cx('flex w-full items-center gap-3 rounded-xl border px-3 py-2.5 text-left text-sm', b.id === me?.business?.id ? 'border-brand bg-brand-soft' : 'border-line')}><Building2 className="h-4 w-4" />{b.name}<span className="ml-auto text-xs text-muted">{b.role}</span></button>))}</div></div>)}
          <button className="btn btn-outline w-full" onClick={() => { setMenu(false); setOut(true) }}><LogOut className="h-4 w-4" />{t('common.signOut', 'Sign out')}</button>
        </div>
      </Modal>
    </div>
  )
}

/** Which plan the business is on, at a glance (owners only: billing is theirs). A trial shows the days left; an ended or unpaid plan says so in red. */
function PlanBadge({ b, compact }: { b?: { state: string; plan_name: string; trial_days_left?: number | null }; compact?: boolean }) {
  if (!b) return null
  const days = b.trial_days_left ?? 0
  const [text, tone] =
    b.state === 'trialing' ? [days <= 0 ? tr('Trial · ends today') : days === 1 ? tr('Trial · 1 day left') : tr('Trial · {n} days left', { n: days }), days <= 3 ? 'amber' : 'blue']
      : b.state === 'active' ? [b.plan_name, 'green']
        : b.state === 'past_due' ? [tr('{plan} · payment due', { plan: b.plan_name }), 'red']
          : b.state === 'trial_ended' ? [tr('Trial ended'), 'red']
            : b.state === 'canceled' ? [tr('Plan ended'), 'red'] : [b.plan_name, 'gray']
  return <Link to="/billing" className={cx('mt-1 inline-flex', compact && 'mt-0 shrink-0')} title={tr('Your plan')}><Badge tone={tone as 'green' | 'amber' | 'red' | 'blue' | 'gray'}>{text}</Badge></Link>
}
