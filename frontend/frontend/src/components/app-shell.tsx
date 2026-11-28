'use client'

import Link from 'next/link'
import { usePathname, useRouter } from 'next/navigation'
import {
  Activity,
  Bell,
  ChevronDown,
  CircleHelp,
  LayoutDashboard,
  LogOut,
  Menu,
  Search,
  Settings2,
  ShieldCheck,
  X,
} from 'lucide-react'
import { useEffect, useState } from 'react'
import { config } from '@/config/env'
import {
  ApiError,
  apiRequest,
  clearSession,
  getAccessToken,
  getStoredUser,
  isActionableStatus,
  saveSession,
} from '@/lib/api'
import type { ProposalResponse, SessionMeResponse } from '@/lib/types'
import { AlertCenter } from './alert-center'

export function TokenIcon({ ticker, chain }: { ticker: string; chain?: string }) {
  const safeTicker = (ticker || 'USDT').toLowerCase()
  const safeChain = chain ? chain.toLowerCase() : ''
  const [src, setSrc] = useState(`${config.assets.tokens}/${safeTicker}.svg`)
  const [chainSrc, setChainSrc] = useState(
    safeChain ? `${config.assets.chains}/${safeChain}.svg` : '',
  )
  const [tokenFailed, setTokenFailed] = useState(false)
  const [chainFailed, setChainFailed] = useState(false)

  useEffect(() => {
    setSrc(`${config.assets.tokens}/${safeTicker}.svg`)
    setTokenFailed(false)
  }, [safeTicker])

  useEffect(() => {
    setChainSrc(safeChain ? `${config.assets.chains}/${safeChain}.svg` : '')
    setChainFailed(false)
  }, [safeChain])

  return (
    <span className="token-wrap">
      <span className="token-icon">
        {!tokenFailed ? (
          <img
            src={src}
            alt={ticker}
            onError={() =>
              src.endsWith('.svg')
                ? setSrc(`${config.assets.tokens}/${safeTicker}.png`)
                : setTokenFailed(true)
            }
          />
        ) : (
          <span>{(ticker || 'T').slice(0, 1)}</span>
        )}
      </span>
      {safeChain && (
        <span className="chain-icon">
          {!chainFailed ? (
            <img
              src={chainSrc}
              alt={chain}
              onError={() =>
                chainSrc.endsWith('.svg')
                  ? setChainSrc(`${config.assets.chains}/${safeChain}.png`)
                  : setChainFailed(true)
              }
            />
          ) : (
            safeChain.slice(0, 1).toUpperCase()
          )}
        </span>
      )}
    </span>
  )
}

export function AppShell({ children }: { children: React.ReactNode }) {
  const path = usePathname()
  const router = useRouter()
  const [handle, setHandle] = useState('')
  const [fullName, setFullName] = useState('Cuenta personal')
  const [menuOpen, setMenuOpen] = useState(false)
  const [ready, setReady] = useState(false)
  const [connected, setConnected] = useState(false)
  const [pendingCount, setPendingCount] = useState<number>(0)
  const [latestProposalId, setLatestProposalId] = useState<string | null>(null)
  const [userId, setUserId] = useState('')

  const isAuthPage = path === '/login' || path === '/register'
  const isMobileApprove = path.startsWith('/approve/') || path === '/magic-approve'
  const isPublicRoute = isAuthPage || isMobileApprove

  useEffect(() => {
    let active = true

    async function verifySession() {
      apiRequest(config.endpoints.health)
        .then(() => {
          if (active) setConnected(true)
        })
        .catch(() => {
          if (active) setConnected(false)
        })

      if (isPublicRoute) {
        if (active) setReady(true)
        return
      }

      const token = getAccessToken()
      if (!token) {
        clearSession()
        if (active) setReady(false)
        router.replace('/login')
        return
      }

      const cachedUser = getStoredUser()
      if (cachedUser?.id && active) {
        setUserId(cachedUser.id)
        setHandle(cachedUser.belotag)
        setFullName(cachedUser.full_name || 'Cuenta personal')
        setReady(true)
      } else if (active) {
        setReady(false)
      }

      try {
        const me = await apiRequest<SessionMeResponse>(config.endpoints.authMe)
        if (!active) return
        saveSession({ user: me.user, rules: me.rules, balances: me.balances })
        setHandle(me.user.belotag)
        setFullName(me.user.full_name || 'Cuenta personal')
        setUserId(me.user.id)

        try {
          const list = await apiRequest<ProposalResponse[]>(
            config.endpoints.userProposals,
            {},
            { user_id: me.user.id },
          )
          if (active && Array.isArray(list)) {
            setPendingCount(list.filter((p) => isActionableStatus(p.status)).length)
            setLatestProposalId(list[0]?.id ?? null)
          }
        } catch {
          // Non-blocking sidebar count
        }

        if (active) setReady(true)
      } catch (err) {
        if (err instanceof ApiError && err.status === 401) {
          clearSession()
          if (active) setReady(false)
          router.replace('/login')
          return
        }
        // If we already have a cached user and it's only a transient network error, keep UI usable
        if (!cachedUser?.id) {
          clearSession()
          if (active) setReady(false)
          router.replace('/login')
        }
      }
    }

    void verifySession()

    const onSessionChange = () => {
      const user = getStoredUser()
      if (user) {
        setHandle(user.belotag)
        setFullName(user.full_name || 'Cuenta personal')
      }
    }
    window.addEventListener('belo-session-change', onSessionChange)
    return () => {
      active = false
      window.removeEventListener('belo-session-change', onSessionChange)
    }
  }, [isPublicRoute, path, router])

  if (isAuthPage || isMobileApprove) return <>{children}</>

  const auditHref = latestProposalId ? `/audit/${latestProposalId}` : '/proposals'
  const navigation = [
    { label: 'Inicio / Eventos', href: '/', icon: LayoutDashboard },
    {
      label: 'Propuestas',
      href: '/proposals',
      icon: ShieldCheck,
      count: pendingCount > 0 ? String(pendingCount) : undefined,
    },
    { label: 'Reglas', href: '/rules', icon: Settings2 },
    { label: 'Auditoría', href: auditHref, icon: Activity, matchPrefix: '/audit' },
  ]

  function handleLogout() {
    setUserId('')
    clearSession()
    router.replace('/login')
  }

  return (
    <div className="app-shell">
      <aside className="sidebar">
        <Link href="/" className="brand">
          <span className="brand-mark">b.</span>
          <span>
            belo<span className="brand-dot">●</span>
          </span>
        </Link>
        <div className="workspace-label">TU ESPACIO</div>
        <div className="profile-card">
          <div className="avatar">
            {(handle || 'B').replace('$', '').slice(0, 1).toUpperCase()}
          </div>
          <div className="profile-copy">
            <strong>{handle || 'Verificando…'}</strong>
            <small>{fullName}</small>
          </div>
          <ChevronDown size={15} />
        </div>
        <nav className="side-nav" aria-label="Navegación principal">
          {navigation.map(({ label, href, icon: Icon, count, matchPrefix }) => {
            const isActive = matchPrefix ? path.startsWith(matchPrefix) : path === href
            return (
              <Link key={label} href={href} className={`nav-item ${isActive ? 'active' : ''}`}>
                <Icon size={18} />
                <span>{label}</span>
                {count && <b>{count}</b>}
              </Link>
            )
          })}
        </nav>
        <div className="sidebar-bottom">
          <div className="connection">
            <span className="connection-dot" />
            <span>{connected ? 'Conexión segura' : 'Sin conexión'}</span>
            <ShieldCheck size={15} />
          </div>
          <Link href="/proposals" className="nav-item sidebar-button">
            <CircleHelp size={18} />
            Ayuda y soporte
          </Link>
          <Link href="/rules" className="nav-item sidebar-button">
            <Settings2 size={18} />
            Configuración
          </Link>
          <button type="button" onClick={handleLogout} className="nav-item sidebar-button">
            <LogOut size={18} />
            Cerrar sesión
          </button>
          <div className="sidebar-foot">
            <span>Hecho para moverte libre.</span>
            <span>v1.4.0</span>
          </div>
        </div>
      </aside>
      <div className="main-column">
        <header className="topbar">
          <button
            className="mobile-menu icon-button"
            aria-label="Abrir menú"
            onClick={() => setMenuOpen(!menuOpen)}
          >
            {menuOpen ? <X size={19} /> : <Menu size={19} />}
          </button>
          <div className="breadcrumb">
            Mi cuenta <span>/</span>{' '}
            <b>
              {navigation.find((n) =>
                n.matchPrefix ? path.startsWith(n.matchPrefix) : path === n.href,
              )?.label || 'Aprobación móvil'}
            </b>
          </div>
          <div className="top-actions">
            <div className={`live-pill ${connected ? '' : 'disconnected'}`}>
              <span /> {connected ? 'API conectada' : 'API sin conexión'}
            </div>
            <Link href="/proposals" className="icon-button" aria-label="Buscar propuestas">
              <Search size={18} />
            </Link>
            <Link href="/proposals" className="icon-button notification" aria-label="Notificaciones">
              <Bell size={18} />
              {pendingCount > 0 && <i />}
            </Link>
            <div className="top-avatar">
              {(handle || 'B').replace('$', '').slice(0, 1).toUpperCase()}
            </div>
          </div>
        </header>
        {menuOpen && (
          <nav className="mobile-drawer">
            {navigation.map(({ label, href, icon: Icon }) => (
              <Link onClick={() => setMenuOpen(false)} key={label} href={href}>
                <Icon size={17} />
                {label}
              </Link>
            ))}
          </nav>
        )}
        <main className="page-content">
          {ready ? (
            children
          ) : (
            <div className="skeleton-panel" aria-label="Verificando sesión">
              <div className="skeleton-line" />
              <div className="skeleton-line short" />
              <div className="skeleton-card" />
            </div>
          )}
        </main>
        <AlertCenter
          userId={userId}
          onUpdate={(count, latestId) => {
            setPendingCount(count)
            setLatestProposalId(latestId)
          }}
        />
        <nav className="bottom-nav" aria-label="Navegación móvil">
          {navigation.map(({ label, href, icon: Icon, matchPrefix }) => {
            const isSelected = matchPrefix ? path.startsWith(matchPrefix) : path === href
            return (
              <Link key={label} href={href} className={isSelected ? 'selected' : ''}>
                <Icon size={19} />
                <span>{label.split(' / ')[0]}</span>
              </Link>
            )
          })}
        </nav>
      </div>
    </div>
  )
}
