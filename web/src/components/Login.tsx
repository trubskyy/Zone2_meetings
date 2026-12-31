import { useEffect, useRef, useState } from 'react'
import { api } from '../api'
import { inTelegram, telegramBotUsername } from '../telegram'
import type { User } from '../types'
import EmailLogin from './EmailLogin'
import ZoneBars from './ZoneBars'

const DEV_LOGIN = import.meta.env.VITE_DEV_LOGIN === 'true'

declare global {
  interface Window {
    onTelegramAuth?: (user: Record<string, unknown>) => void
  }
}

/** Standalone sign-in: Telegram Login Widget (same identity as the Mini App), a code by email, and dev login. */
export default function Login({ onLogin, error }: { onLogin: (u: User) => void; error: string | null }) {
  const widget = useRef<HTMLDivElement>(null)
  const [name, setName] = useState('')
  const [failure, setFailure] = useState<string | null>(null)
  const [emailLogin, setEmailLogin] = useState(false)
  const bot = telegramBotUsername()

  useEffect(() => {
    if (!inTelegram()) api.config().then((c) => setEmailLogin(c.email_login), () => {})
  }, [])

  useEffect(() => {
    if (!bot || !widget.current || inTelegram()) return
    window.onTelegramAuth = (data) => {
      api.loginTelegramWidget(data).then(onLogin, (e: Error) => setFailure(e.message))
    }
    const s = document.createElement('script')
    s.src = 'https://telegram.org/js/telegram-widget.js?22'
    s.async = true
    s.dataset.telegramLogin = bot
    s.dataset.size = 'large'
    s.dataset.onauth = 'onTelegramAuth(user)'
    s.dataset.requestAccess = 'write'
    widget.current.replaceChildren(s)
    return () => {
      delete window.onTelegramAuth
    }
  }, [bot, onLogin])

  const devLogin = async (e: React.FormEvent) => {
    e.preventDefault()
    try {
      onLogin(await api.loginDev(name.trim()))
    } catch (err) {
      setFailure((err as Error).message)
    }
  }

  return (
    <main className="center stack welcome">
      <ZoneBars />
      <p className="brand">Rozomove</p>
      <h1>Talk while you move.</h1>
      <p className="lead">A community of Zone 2 movers. Take your calls on a bike, a walking pad or a walk, at a pace where you can still talk.</p>
      {(error || failure) && <p className="error">{error || failure}</p>}
      {bot ? <div ref={widget} /> : !DEV_LOGIN && !emailLogin && <p className="muted">Open this app from Telegram to sign in.</p>}
      {emailLogin && <EmailLogin onLogin={onLogin} />}
      {DEV_LOGIN && (
        <form className="card stack" onSubmit={devLogin}>
          <label>
            Dev login name
            <input value={name} onChange={(e) => setName(e.target.value)} required maxLength={64} />
          </label>
          <button className="primary" disabled={!name.trim()}>
            Continue
          </button>
        </form>
      )}
    </main>
  )
}
