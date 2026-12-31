import { useCallback, useEffect, useState } from 'react'
import { api, ApiError, getToken, onSignedOut, setToken } from './api'
import { initData, inTelegram, setBackButton, startParam } from './telegram'
import type { User } from './types'
import Login from './components/Login'
import MeetingList from './components/MeetingList'
import MeetingForm from './components/MeetingForm'
import LiveMeeting from './components/LiveMeeting'
import Summary from './components/Summary'
import Profile from './components/Profile'
import Onboarding from './components/Onboarding'
import Avatar from './components/Avatar'
import ZoneBars from './components/ZoneBars'

export type View =
  | { name: 'list' }
  | { name: 'create' }
  | { name: 'profile' }
  | { name: 'live'; id: number }
  | { name: 'summary'; id: number }

interface Invite { id: number; code?: string }

/** Invite payload "m<id>" or "m<id>_<inviteCode>" (from t.me ?startapp= or web ?start=). */
function parseInvite(p: string | null): Invite | null {
  const m = p?.match(/^m(\d+)(?:_(.+))?$/)
  return m ? { id: Number(m[1]), code: m[2] } : null
}

export default function App() {
  const [user, setUser] = useState<User | null>(null)
  const [booting, setBooting] = useState(true)
  const [error, setError] = useState<string | null>(null)
  const [view, setView] = useState<View>({ name: 'list' })
  const [retakeCheck, setRetakeCheck] = useState(false)
  // An invite link opened by someone who still has to confirm their age and do the self-check.
  const [waitingInvite, setWaitingInvite] = useState<Invite | null>(null)

  const showLogin = useCallback((message: string | null) => {
    setUser(null)
    setRetakeCheck(false)
    setWaitingInvite(null)
    setView({ name: 'list' })
    setError(message)
  }, [])

  const joinInvite = useCallback(async (invite: Invite) => {
    try {
      await api.join(invite.id, invite.code)
      setView({ name: 'live', id: invite.id })
    } catch (e) {
      if (e instanceof ApiError && e.status === 401) return // onSignedOut shows the sign-in screen
      const gone = e instanceof ApiError && e.status === 410 // cancelled or over
      setError(gone ? e.message : 'That invite link is invalid or has expired.')
    }
  }, [])

  const afterLogin = useCallback(async (u: User) => {
    setError(null)
    setUser(u)
    const invite = parseInvite(startParam())
    if (!invite) return
    if (u.adult_confirmed_at && u.safety_check_at) await joinInvite(invite)
    else setWaitingInvite(invite)
  }, [joinInvite])

  const afterOnboarding = async (u: User) => {
    if (waitingInvite) {
      await joinInvite(waitingInvite)
      setWaitingInvite(null)
      if (!getToken()) return // signed out meanwhile
    }
    setUser(u)
    setRetakeCheck(false)
  }

  useEffect(() => onSignedOut(() => showLogin('Please sign in again.')), [showLogin])

  // Sign in automatically inside Telegram, or resume a stored session on the web.
  useEffect(() => {
    const boot = async () => {
      try {
        if (inTelegram()) await afterLogin(await api.loginTelegramWebApp(initData()))
        else if (getToken()) await afterLogin(await api.me())
      } catch (e) {
        // Expired on the web: onSignedOut has already shown the sign-in screen.
        if (inTelegram() || !(e instanceof ApiError && e.status === 401)) setError(`Sign-in failed: ${(e as Error).message}`)
      } finally {
        setBooting(false)
      }
    }
    void boot()
  }, [afterLogin])

  const signOut = () => {
    setToken(null)
    showLogin(null)
  }

  useEffect(() => setBackButton(view.name === 'list' ? null : () => setView({ name: 'list' })), [view])

  if (booting) return <main className="center muted" style={{ textAlign: 'center' }}>Loading…</main>
  if (!user) return <Login onLogin={afterLogin} error={error} />
  // Also asks for heart-rate consent again when its text has changed.
  // The age question and the safety self-check come before anything else, including joining through an invite link.
  if (!user.adult_confirmed_at || !user.safety_check_at || user.hr_consent_lapsed || retakeCheck)
    return (
      <main>
        <Onboarding user={user} onDone={afterOnboarding} />
      </main>
    )

  return (
    <main>
      <header className="topbar">
        <button className="link brand" onClick={() => setView({ name: 'list' })}>
          <ZoneBars /> Rozomove
        </button>
        <button className="link me-link" onClick={() => setView({ name: 'profile' })}>
          <span>{user.display_name}</span>
          <Avatar name={user.display_name} />
        </button>
      </header>
      {error && <p className="error">{error}</p>}
      {view.name === 'list' && <MeetingList go={setView} />}
      {view.name === 'create' && <MeetingForm go={setView} me={user} />}
      {view.name === 'profile' && (
        <Profile user={user} onSaved={setUser} onRetakeCheck={() => setRetakeCheck(true)} onSignOut={signOut} />
      )}
      {view.name === 'live' && <LiveMeeting id={view.id} me={user} go={setView} onMe={setUser} />}
      {view.name === 'summary' && <Summary id={view.id} me={user} go={setView} />}
    </main>
  )
}
