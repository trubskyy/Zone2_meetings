import { useState } from 'react'
import { api } from '../api'
import type { User } from '../types'

type Step = 'email' | 'code' | 'name'

/** Sign in with a six-digit code sent by email. New people are asked for a name once the code is right. */
export default function EmailLogin({ onLogin }: { onLogin: (u: User) => void }) {
  const [step, setStep] = useState<Step>('email')
  const [email, setEmail] = useState('')
  const [code, setCode] = useState('')
  const [name, setName] = useState('')
  const [busy, setBusy] = useState(false)
  const [note, setNote] = useState<string | null>(null)
  const [error, setError] = useState<string | null>(null)

  const run = async (fn: () => Promise<void>) => {
    setBusy(true)
    setNote(null)
    setError(null)
    try {
      await fn()
    } catch (e) {
      setError((e as Error).message)
    } finally {
      setBusy(false)
    }
  }

  const sendCode = () =>
    run(async () => {
      await api.emailCode(email.trim())
      setCode('')
      setNote(step === 'email' ? null : 'We sent a new code.')
      setStep('code')
    })

  const logIn = () =>
    run(async () => {
      const user = await api.loginEmail(email.trim(), code, step === 'name' ? name.trim() : undefined)
      if (user) onLogin(user)
      else setStep('name')
    })

  const submit = (e: React.FormEvent) => {
    e.preventDefault()
    void (step === 'email' ? sendCode() : logIn())
  }

  const startOver = () => {
    setStep('email')
    setCode('')
    setNote(null)
    setError(null)
  }

  return (
    <form className="card stack" onSubmit={submit}>
      {step === 'email' && (
        <label>
          Or sign in by email
          <input type="email" value={email} onChange={(e) => setEmail(e.target.value)} required maxLength={254}
            autoComplete="email" autoCapitalize="none" placeholder="you@example.com" />
          <span className="muted small">We'll send you a code. No password needed.</span>
        </label>
      )}
      {step === 'code' && (
        <label>
          Code from your email
          <input value={code} onChange={(e) => setCode(e.target.value.replace(/\D/g, '').slice(0, 6))} required autoFocus
            inputMode="numeric" autoComplete="one-time-code" pattern="[0-9]{6}" title="The six digits from the email" />
          <span className="muted small">Sent to {email.trim()}. It works for 10 minutes. Check spam too.</span>
        </label>
      )}
      {step === 'name' && (
        <label>
          Your first name
          <input value={name} onChange={(e) => setName(e.target.value)} required autoFocus maxLength={64}
            autoComplete="given-name" />
          <span className="muted small">Others in a session see it.</span>
        </label>
      )}
      {error && <p className="error small" role="alert">{error}</p>}
      {note && <p className="small" role="status">{note}</p>}
      <button className="primary" disabled={busy || (step === 'name' && !name.trim())}>
        {step === 'email' ? 'Send me a code' : step === 'code' ? 'Sign in' : 'Continue'}
      </button>
      {step === 'email' && email.trim() && (
        // For example after switching to the mail app, when the browser reloaded this page.
        <button type="button" className="link small" disabled={busy} onClick={() => { setError(null); setStep('code') }}>
          I already have a code
        </button>
      )}
      {step !== 'email' && (
        <div className="row">
          <button type="button" className="link small" disabled={busy} onClick={() => void sendCode()}>Send a new code</button>
          <button type="button" className="link small" disabled={busy} onClick={startOver}>Use another email</button>
        </div>
      )}
    </form>
  )
}
