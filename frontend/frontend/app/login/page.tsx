'use client'

import Link from 'next/link'
import { useState } from 'react'
import { useRouter } from 'next/navigation'
import { ArrowRight, Fingerprint, LockKeyhole, Sparkles } from 'lucide-react'
import { config } from '@/config/env'
import { apiRequest, saveSession } from '@/lib/api'
import type { AuthResponse } from '@/lib/types'

export default function Login() {
  const [identifier, setIdentifier] = useState('')
  const [password, setPassword] = useState('')
  const [belotag, setBelotag] = useState('')
  const [error, setError] = useState('')
  const [busy, setBusy] = useState(false)
  const router = useRouter()

  async function submit(e: React.FormEvent) {
    e.preventDefault()
    setBusy(true)
    setError('')
    try {
      const result = await apiRequest<AuthResponse>(config.endpoints.authLogin, {
        method: 'POST',
        body: JSON.stringify({ identifier: identifier.trim(), password }),
      })
      saveSession(result)
      router.push('/')
    } catch (e) {
      setError(e instanceof Error ? e.message : 'No pudimos iniciar sesión.')
    } finally {
      setBusy(false)
    }
  }

  async function quick() {
    if (!belotag.trim()) return
    setBusy(true)
    setError('')
    try {
      const normalized = belotag.trim().startsWith('$')
        ? belotag.trim()
        : `$${belotag.trim()}`
      const result = await apiRequest<AuthResponse>(config.endpoints.usersOnboard, {
        method: 'POST',
        body: JSON.stringify({ belotag: normalized }),
      })
      saveSession(result)
      router.push('/')
    } catch (e) {
      setError(e instanceof Error ? e.message : 'No pudimos encontrar tu cuenta.')
    } finally {
      setBusy(false)
    }
  }

  return (
    <div className="auth-screen">
      <Link href="/" className="brand auth-brand">
        <span className="brand-mark">b.</span>
        <span>
          belo<span className="brand-dot">●</span>
        </span>
      </Link>
      <div className="auth-card">
        <div className="auth-emblem">
          <Fingerprint size={24} />
        </div>
        <div className="section-kicker">
          <Sparkles size={13} /> TU DINERO, TUS REGLAS
        </div>
        <h1>
          Qué bueno verte
          <br />
          de nuevo.
        </h1>
        <p>Entrá a tu cuenta y seguí moviéndote a tu manera.</p>
        <form onSubmit={submit} className="auth-form">
          <label>
            Email o $belotag
            <input
              type="text"
              required
              autoComplete="username"
              placeholder="vos@ejemplo.com o $alias"
              value={identifier}
              onChange={(e) => setIdentifier(e.target.value)}
            />
          </label>
          <label>
            Contraseña o PIN
            <input
              type="password"
              required
              autoComplete="current-password"
              placeholder="Tu contraseña"
              value={password}
              onChange={(e) => setPassword(e.target.value)}
            />
          </label>
          <button className="approve-button auth-submit" disabled={busy}>
            {busy ? 'Ingresando…' : 'Ingresar'}
            <ArrowRight size={16} />
          </button>
        </form>
        <div className="auth-divider">
          <span />o entrá rápido con tu alias<span />
        </div>
        <div className="quick-auth">
          <input
            value={belotag}
            onChange={(e) => setBelotag(e.target.value)}
            placeholder="$belotag"
            aria-label="Alias belo"
          />
          <button
            type="button"
            className="button-secondary"
            onClick={() => void quick()}
            disabled={!belotag.trim() || busy}
          >
            Entrar
          </button>
        </div>
        {error && (
          <div className="inline-error" role="alert">
            {error}
          </div>
        )}
        <div className="auth-bottom">
          ¿Todavía no tenés cuenta?{' '}
          <Link href="/register">
            Crear una cuenta <ArrowRight size={14} />
          </Link>
        </div>
      </div>
      <div className="auth-secure">
        <LockKeyhole size={13} /> Conexión cifrada y segura
      </div>
    </div>
  )
}
