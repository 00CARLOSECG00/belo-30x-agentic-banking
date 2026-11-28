'use client'

import Link from 'next/link'
import { usePathname } from 'next/navigation'
import { Activity, ArrowDownLeft, ArrowUpRight, Bell, ChevronDown, CircleHelp, Command, CreditCard, Fingerprint, Gauge, LayoutDashboard, LogOut, Menu, Plus, Search, Settings2, ShieldCheck, Sparkles, Wallet, X } from 'lucide-react'
import { useEffect, useState } from 'react'
import { config } from '@/config/env'
import { apiRequest } from '@/lib/api'

const navigation = [
  { label: 'Inicio / Eventos', href: '/', icon: LayoutDashboard },
  { label: 'Propuestas', href: '/proposals', icon: ShieldCheck, count: '2' },
  { label: 'Reglas', href: '/rules', icon: Settings2 },
  { label: 'Auditoría', href: '/audit/demo-001', icon: Activity },
]

export function TokenIcon({ ticker, chain }: { ticker: string; chain?: string }) {
  const [src, setSrc] = useState(`${config.assets.tokens}/${ticker.toLowerCase()}.svg`)
  const [chainSrc, setChainSrc] = useState(`${config.assets.chains}/${chain?.toLowerCase()}.svg`)
  const [tokenFailed, setTokenFailed] = useState(false)
  const [chainFailed, setChainFailed] = useState(false)
  return <span className="token-wrap"><span className="token-icon">{!tokenFailed ? <img src={src} alt="" onError={() => src.endsWith('.svg') ? setSrc(`${config.assets.tokens}/${ticker.toLowerCase()}.png`) : setTokenFailed(true)} /> : <span>{ticker.slice(0, 1)}</span>}</span>{chain && <span className="chain-icon">{!chainFailed ? <img src={chainSrc} alt={chain} onError={() => chainSrc.endsWith('.svg') ? setChainSrc(`${config.assets.chains}/${chain.toLowerCase()}.png`) : setChainFailed(true)} /> : chain.slice(0, 1).toUpperCase()}</span>}</span>
}

export function AppShell({ children }: { children: React.ReactNode }) {
  const path = usePathname()
  const [handle, setHandle] = useState('$belotag')
  const [menuOpen, setMenuOpen] = useState(false)
  const [ready, setReady] = useState(false)
  const [connected, setConnected] = useState(false)
  useEffect(() => {
    apiRequest(config.endpoints.health).then(() => setConnected(true)).catch(() => setConnected(false))
    const stored = localStorage.getItem('user')
    if (stored) { try { setHandle(JSON.parse(stored).belotag || JSON.parse(stored).username || '$belotag') } catch {} }
    const token = localStorage.getItem('token')
    if (token) apiRequest<{ belotag?: string; username?: string }>(config.endpoints.authMe).then(user => { localStorage.setItem('user', JSON.stringify(user)); setHandle(user.belotag || user.username || '$belotag') }).catch(() => { localStorage.removeItem('token'); localStorage.removeItem('user') }).finally(() => setReady(true))
    else setReady(true)
  }, [])
  const isAuth = path === '/login' || path === '/register'
  if (isAuth) return <>{children}</>
  return <div className="app-shell">
    <aside className="sidebar">
      <Link href="/" className="brand"><span className="brand-mark">b.</span><span>belo<span className="brand-dot">●</span></span></Link>
      <div className="workspace-label">TU ESPACIO</div>
      <div className="profile-card"><div className="avatar">{handle.replace('$','').slice(0,1).toUpperCase()}</div><div className="profile-copy"><strong>{handle}</strong><small>Cuenta personal</small></div><ChevronDown size={15} /></div>
      <nav className="side-nav" aria-label="Navegación principal">{navigation.map(({label,href,icon:Icon,count})=><Link key={href} href={href} className={`nav-item ${path===href || (href==='/audit/demo-001'&&path.startsWith('/audit'))?'active':''}`}><Icon size={18}/><span>{label}</span>{count&&<b>{count}</b>}</Link>)}</nav>
      <div className="sidebar-bottom"><div className="connection"><span className="connection-dot"/><span>Conexión segura</span><ShieldCheck size={15}/></div><button className="nav-item sidebar-button"><CircleHelp size={18}/>Ayuda y soporte</button><button className="nav-item sidebar-button"><Settings2 size={18}/>Configuración</button><Link href="/login" className="nav-item"><LogOut size={18}/>Cerrar sesión</Link><div className="sidebar-foot"><span>Hecho para moverte libre.</span><span>v1.4.0</span></div></div>
    </aside>
    <div className="main-column"><header className="topbar"><button className="mobile-menu icon-button" aria-label="Abrir menú" onClick={()=>setMenuOpen(!menuOpen)}>{menuOpen?<X size={19}/>:<Menu size={19}/>}</button><div className="breadcrumb">Mi cuenta <span>/</span> <b>{navigation.find(n=>path===n.href || (n.href.startsWith('/audit')&&path.startsWith('/audit')))?.label || 'Aprobación móvil'}</b></div><div className="top-actions"><div className={`live-pill ${connected?'':'disconnected'}`}><span/> {connected?'API conectada':'API sin conexión'}</div><button className="icon-button" aria-label="Buscar"><Search size={18}/></button><button className="icon-button notification" aria-label="Notificaciones"><Bell size={18}/><i/></button><div className="top-avatar">{handle.replace('$','').slice(0,1).toUpperCase()}</div></div></header>
      {menuOpen&&<nav className="mobile-drawer">{navigation.map(({label,href,icon:Icon})=><Link onClick={()=>setMenuOpen(false)} key={href} href={href}><Icon size={17}/>{label}</Link>)}</nav>}
      <main className="page-content">{ready?children:<div className="skeleton-panel" aria-label="Cargando"><div className="skeleton-line"/><div className="skeleton-line short"/><div className="skeleton-card"/></div>}</main>
      <nav className="bottom-nav" aria-label="Navegación móvil">{navigation.map(({label,href,icon:Icon})=><Link key={href} href={href} className={path===href || (href.startsWith('/audit')&&path.startsWith('/audit'))?'selected':''}><Icon size={19}/><span>{label.split(' / ')[0]}</span></Link>)}</nav>
    </div>
  </div>
}
