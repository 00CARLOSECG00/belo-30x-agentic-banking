'use client'

import { useEffect, useRef, useState } from 'react'
import { Bot, Send, Sparkles, X } from 'lucide-react'
import { config } from '@/config/env'
import { apiRequest } from '@/lib/api'

interface ChatMessage {
  role: 'user' | 'assistant'
  content: string
}

const QUICK_QUESTIONS = [
  '¿Cómo están las tasas hoy?',
  '¿Cuáles son mis límites actuales?',
  '¿Cómo funciona la validación de comprobantes?',
]

function renderInlineBold(line: string) {
  const parts = line.split(/(\*\*[^*]+\*\*)/g)
  return parts.map((part, i) => {
    if (part.startsWith('**') && part.endsWith('**') && part.length > 4) {
      return (
        <strong key={i} className="font-semibold text-white" style={{ fontWeight: 600, color: '#ffffff' }}>
          {part.slice(2, -2)}
        </strong>
      )
    }
    return <span key={i}>{part}</span>
  })
}

function renderFormattedMessage(text: string) {
  const lines = text.split(/\r?\n/)
  return (
    <div style={{ display: 'flex', flexDirection: 'column', gap: 5 }}>
      {lines.map((rawLine, idx) => {
        const trimmed = rawLine.trim()
        if (!trimmed) {
          return <div key={idx} style={{ height: 4 }} />
        }
        const bulletMatch = trimmed.match(/^(?:[-*]|\u2022)\s+(.*)$/)
        if (bulletMatch) {
          return (
            <div
              key={idx}
              style={{
                display: 'flex',
                alignItems: 'flex-start',
                gap: 7,
                paddingLeft: 2,
                lineHeight: 1.5,
              }}
            >
              <span style={{ color: '#b497ff', flexShrink: 0 }} aria-hidden="true">
                •
              </span>
              <span>{renderInlineBold(bulletMatch[1])}</span>
            </div>
          )
        }
        return (
          <p key={idx} style={{ margin: 0, lineHeight: 1.5 }}>
            {renderInlineBold(rawLine)}
          </p>
        )
      })}
    </div>
  )
}

export function SupportChatDrawer({
  open,
  onClose,
}: {
  open: boolean
  onClose: () => void
}) {
  const [messages, setMessages] = useState<ChatMessage[]>([
    {
      role: 'assistant',
      content:
        'Hola, soy el asistente de Soporte Belo. Puedo ayudarte con tus saldos, límites, tickets abiertos, tasas del día y dudas sobre cómo funciona la app.',
    },
  ])
  const [input, setInput] = useState('')
  const [busy, setBusy] = useState(false)
  const [error, setError] = useState('')
  const bottomRef = useRef<HTMLDivElement | null>(null)

  useEffect(() => {
    if (!open) return
    const onKeyDown = (e: KeyboardEvent) => {
      if (e.key === 'Escape') onClose()
    }
    window.addEventListener('keydown', onKeyDown)
    return () => window.removeEventListener('keydown', onKeyDown)
  }, [open, onClose])

  useEffect(() => {
    bottomRef.current?.scrollIntoView({ behavior: 'smooth' })
  }, [messages, busy, open])

  async function sendMessage(text: string) {
    const trimmed = text.trim()
    if (!trimmed || busy) return
    const nextHistory = [...messages, { role: 'user' as const, content: trimmed }]
    setMessages(nextHistory)
    setInput('')
    setError('')
    setBusy(true)
    try {
      const res = await apiRequest<{ reply: string }>(config.endpoints.supportChat, {
        method: 'POST',
        body: JSON.stringify({
          message: trimmed,
          history: messages,
        }),
      })
      setMessages((prev) => [...prev, { role: 'assistant', content: res.reply }])
    } catch (e) {
      setError(
        e instanceof Error
          ? e.message
          : 'No se pudo consultar al asistente de soporte.',
      )
    } finally {
      setBusy(false)
    }
  }

  if (!open) return null

  return (
    <div
      role="presentation"
      onClick={onClose}
      style={{
        position: 'fixed',
        inset: 0,
        background: 'rgba(6, 6, 12, 0.72)',
        backdropFilter: 'blur(4px)',
        zIndex: 80,
        display: 'flex',
        justifyContent: 'flex-end',
      }}
    >
      <aside
        role="dialog"
        aria-modal="true"
        aria-label="Asistente de Soporte Belo"
        onClick={(e) => e.stopPropagation()}
        style={{
          width: 'min(440px, 100vw)',
          height: '100%',
          background: '#13121b',
          borderLeft: '1px solid rgba(255,255,255,0.08)',
          display: 'flex',
          flexDirection: 'column',
          boxShadow: '-12px 0 40px rgba(0,0,0,0.45)',
        }}
      >
        <div
          style={{
            padding: '16px 18px',
            borderBottom: '1px solid rgba(255,255,255,0.08)',
            display: 'flex',
            alignItems: 'center',
            justifyContent: 'space-between',
            gap: 12,
          }}
        >
          <div style={{ display: 'flex', alignItems: 'center', gap: 10 }}>
            <span
              style={{
                width: 34,
                height: 34,
                borderRadius: 10,
                background: 'rgba(148, 107, 255, 0.16)',
                color: '#b497ff',
                display: 'grid',
                placeItems: 'center',
              }}
            >
              <Bot size={18} />
            </span>
            <div>
              <strong style={{ display: 'block', fontSize: 14 }}>Soporte Belo</strong>
              <small style={{ color: '#858596', fontSize: 11 }}>
                Asistente agéntico con contexto en vivo
              </small>
            </div>
          </div>
          <button
            type="button"
            className="icon-button"
            onClick={onClose}
            aria-label="Cerrar soporte"
          >
            <X size={18} />
          </button>
        </div>

        <div
          style={{
            padding: '10px 16px',
            borderBottom: '1px solid rgba(255,255,255,0.06)',
            display: 'flex',
            flexWrap: 'wrap',
            gap: 6,
          }}
        >
          {QUICK_QUESTIONS.map((q) => (
            <button
              key={q}
              type="button"
              disabled={busy}
              onClick={() => void sendMessage(q)}
              style={{
                background: 'rgba(148, 107, 255, 0.12)',
                border: '1px solid rgba(148, 107, 255, 0.28)',
                color: '#dfd5ff',
                borderRadius: 999,
                padding: '5px 10px',
                fontSize: 11,
                cursor: 'pointer',
                display: 'inline-flex',
                alignItems: 'center',
                gap: 5,
              }}
            >
              <Sparkles size={11} /> {q}
            </button>
          ))}
        </div>

        <div
          style={{
            flex: 1,
            overflowY: 'auto',
            padding: '16px',
            display: 'flex',
            flexDirection: 'column',
            gap: 10,
          }}
        >
          {messages.map((msg, idx) => {
            const isUser = msg.role === 'user'
            return (
              <div
                key={idx}
                style={{
                  alignSelf: isUser ? 'flex-end' : 'flex-start',
                  maxWidth: '88%',
                  padding: '10px 13px',
                  borderRadius: 14,
                  fontSize: 13,
                  lineHeight: 1.5,
                  whiteSpace: 'pre-wrap',
                  background: isUser ? '#6c47ff' : '#1d1b28',
                  color: isUser ? '#ffffff' : '#e6e4f0',
                  border: isUser ? 'none' : '1px solid rgba(255,255,255,0.07)',
                }}
              >
                {isUser ? msg.content : renderFormattedMessage(msg.content)}
              </div>
            )
          })}
          {busy && (
            <div
              style={{
                alignSelf: 'flex-start',
                padding: '10px 13px',
                borderRadius: 14,
                fontSize: 12,
                color: '#9998a9',
                background: '#1d1b28',
                border: '1px solid rgba(255,255,255,0.07)',
              }}
            >
              Consultando tu cuenta y tasas…
            </div>
          )}
          {error && (
            <div className="inline-error" role="alert">
              {error}
            </div>
          )}
          <div ref={bottomRef} />
        </div>

        <form
          onSubmit={(e) => {
            e.preventDefault()
            void sendMessage(input)
          }}
          style={{
            padding: '12px 16px',
            borderTop: '1px solid rgba(255,255,255,0.08)',
            display: 'flex',
            gap: 8,
            alignItems: 'center',
          }}
        >
          <input
            value={input}
            onChange={(e) => setInput(e.target.value)}
            placeholder="Escribí tu consulta de soporte…"
            disabled={busy}
            style={{
              flex: 1,
              background: '#1b1926',
              border: '1px solid rgba(255,255,255,0.1)',
              borderRadius: 10,
              padding: '10px 12px',
              color: '#f2f0fa',
              fontSize: 13,
            }}
          />
          <button
            type="submit"
            className="approve-button"
            disabled={busy || !input.trim()}
            aria-label="Enviar consulta"
            style={{ padding: '10px 14px' }}
          >
            <Send size={15} />
          </button>
        </form>
      </aside>
    </div>
  )
}
