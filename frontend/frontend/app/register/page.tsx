'use client'

import Link from 'next/link'
import { useState } from 'react'
import { useRouter } from 'next/navigation'
import { ArrowRight, Fingerprint, LockKeyhole, Sparkles } from 'lucide-react'
import { config } from '@/config/env'
import { apiRequest, saveSession } from '@/lib/api'
import type { AuthResponse } from '@/lib/types'

export default function Register() {
  const [form, setForm] = useState({ full_name: '', email: '', password: '', belotag: '' })
  const [error, setError] = useState('')
  const [busy, setBusy] = useState(false)
  const router = useRouter()

  async function submit(e: React.FormEvent) {
    e.preventDefault()
    setBusy(true)
    setError('')
    try {
      const normalizedBelotag = form.belotag.trim().startsWith('$')
        ? form.belotag.trim()
        : `$${form.belotag.trim()}`
      const result = await apiRequest<AuthResponse>(config.endpoints.authRegister, {
        method: 'POST',
        body: JSON.stringify({
          full_name: form.full_name.trim(),
          email: form.email.trim(),
          password: form.password,
          belotag: normalizedBelotag,
        }),
      })
      if (result.access_token && result.user) {
        saveSession(result)
      } else {
        const loginResult = await apiRequest<AuthResponse>(config.endpoints.authLogin, {
          method: 'POST',
          body: JSON.stringify({
            identifier: form.email.trim() || normalizedBelotag,
            password: form.password,
          }),
        })
        saveSession(loginResult)
      }
      router.replace('/')
    } catch (e) {
      setError(e instanceof Error ? e.message : 'No pudimos crear tu cuenta.')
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
          <Sparkles size={13} /> UNA NUEVA FORMA DE MOVERTE
        </div>
        <h1>
          Tu plata.
          <br />A tu manera.
        </h1>
        <p>Creá tu cuenta y empezá a poner tus reglas.</p>
        <form onSubmit={submit} className="auth-form">
          <label>
            Nombre completo
            <input
              required
              autoComplete="name"
              placeholder="Cómo te llamás"
              value={form.full_name}
              onChange={(e) => setForm({ ...form, full_name: e.target.value })}
            />
          </label>
          <label>
            Email
            <input
              type="email"
              required
              autoComplete="email"
              placeholder="vos@ejemplo.com"
              value={form.email}
              onChange={(e) => setForm({ ...form, email: e.target.value })}
            />
          </label>
          <label>
            Tu alias belo
            <input
              required
              placeholder="$tualias"
              value={form.belotag}
              onChange={(e) => setForm({ ...form, belotag: e.target.value })}
            />
          </label>
          <label>
            Contraseña o PIN
            <input
              type="password"
              required
              minLength={4}
              autoComplete="new-password"
              placeholder="Mínimo 4 caracteres"
              value={form.password}
              onChange={(e) => setForm({ ...form, password: e.target.value })}
            />
          </label>
          <button className="approve-button auth-submit" disabled={busy}>
            {busy ? 'Creando cuenta…' : 'Crear mi cuenta'}
            <ArrowRight size={16} />
          </button>
        </form>
        {error && (
          <div className="inline-error" role="alert">
            {error}
          </div>
        )}
        <div className="auth-bottom">
          ¿Ya tenés cuenta?{' '}
          <Link href="/login">
            Ingresar <ArrowRight size={14} />
          </Link>
        </div>
      </div>
      <div className="auth-secure">
        <LockKeyhole size={13} /> Conexión cifrada y segura
      </div>
    </div>
  )
}
