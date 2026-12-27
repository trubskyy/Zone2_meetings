import { useRef, useState } from 'react'
import { api } from '../api'
import { inviteLinks } from '../telegram'
import type { Activity, Meeting, User, Visibility } from '../types'
import type { View } from '../App'
import { ACTIVITY_LABEL } from '../zones'

const VISIBILITY_LABEL: Record<Visibility, string> = { public: 'Anyone', private: 'Invite link only' }

function CopyLink({ label, url }: { label: string; url: string }) {
  const [copied, setCopied] = useState(false)
  const input = useRef<HTMLInputElement>(null)
  const copy = async () => {
    try {
      await navigator.clipboard.writeText(url)
      setCopied(true)
    } catch {
      input.current?.select() // no clipboard access in this web view: leave it selected to copy by hand
    }
  }
  return (
    <div className="card stack-sm">
      <label>
        {label}
        <input ref={input} readOnly value={url} onFocus={(e) => e.target.select()} />
      </label>
      <button onClick={() => void copy()}>{copied ? 'Copied' : 'Copy link'}</button>
    </div>
  )
}

/** Value for <input type="datetime-local"> in local time, rounded up to the next quarter hour. */
function defaultStart(): string {
  const d = new Date(Date.now() + 15 * 60_000)
  d.setMinutes(Math.ceil(d.getMinutes() / 15) * 15, 0, 0)
  const pad = (n: number) => String(n).padStart(2, '0')
  return `${d.getFullYear()}-${pad(d.getMonth() + 1)}-${pad(d.getDate())}T${pad(d.getHours())}:${pad(d.getMinutes())}`
}

export default function MeetingForm({ go, me }: { go: (v: View) => void; me: User }) {
  const [title, setTitle] = useState('')
  const [topic, setTopic] = useState('')
  const [start, setStart] = useState(defaultStart)
  const [duration, setDuration] = useState(45)
  // Easy mode (a "yes" on the safety self-check) defaults to walking.
  const [activity, setActivity] = useState<Activity>(me.easy_mode ? 'walk' : 'bike')
  const [visibility, setVisibility] = useState<Visibility>('public')
  const [voiceLink, setVoiceLink] = useState('')
  const [error, setError] = useState<string | null>(null)
  const [created, setCreated] = useState<Meeting | null>(null)

  const submit = async (e: React.FormEvent) => {
    e.preventDefault()
    setError(null)
    try {
      const m = await api.createMeeting({
        title: title.trim(),
        topic: topic.trim(),
        starts_at: new Date(start).toISOString(),
        duration_min: duration,
        activity,
        visibility,
        voice_link: voiceLink.trim() || null,
      })
      if (m.visibility === 'private') setCreated(m)
      else go({ name: 'list' })
    } catch (err) {
      setError((err as Error).message)
    }
  }

  if (created) {
    const links = inviteLinks(`m${created.id}_${created.invite_code}`)
    return (
      <section className="stack">
        <h2>Private session created</h2>
        <p className="muted">Share one of these links. Only people with a link can join.</p>
        {links.telegram && <CopyLink label="For Telegram" url={links.telegram} />}
        <CopyLink label="For a browser" url={links.web} />
        <button className="primary" onClick={() => go({ name: 'list' })}>
          Done
        </button>
      </section>
    )
  }

  return (
    <form className="stack" onSubmit={submit}>
      <h2>Host a session</h2>
      <label>
        Title
        <input value={title} onChange={(e) => setTitle(e.target.value)} required maxLength={140} placeholder="Founders ride" />
      </label>
      <label>
        Topic
        <textarea value={topic} onChange={(e) => setTopic(e.target.value)} maxLength={2000} rows={3}
          placeholder="What will you talk about? Add 2–3 prompt questions." />
      </label>
      <div className="grid-time">
        <label>
          Starts
          <input type="datetime-local" value={start} onChange={(e) => setStart(e.target.value)} required />
        </label>
        <label>
          Minutes
          <input type="number" min={10} max={240} step={5} value={duration} onChange={(e) => setDuration(Number(e.target.value))} />
        </label>
      </div>
      <fieldset>
        <legend>Activity</legend>
        <div className="choices">
          {(Object.entries(ACTIVITY_LABEL) as [Activity, string][]).map(([k, v]) => (
            <button key={k} type="button" className={activity === k ? 'active' : ''} aria-pressed={activity === k}
              onClick={() => setActivity(k)}>{v}</button>
          ))}
        </div>
      </fieldset>
      <fieldset>
        <legend>Who can join</legend>
        <div className="choices">
          {(Object.entries(VISIBILITY_LABEL) as [Visibility, string][]).map(([k, v]) => (
            <button key={k} type="button" className={visibility === k ? 'active' : ''} aria-pressed={visibility === k}
              onClick={() => setVisibility(k)}>{v}</button>
          ))}
        </div>
      </fieldset>
      <label>
        Voice chat link
        <input type="url" maxLength={512} value={voiceLink} onChange={(e) => setVoiceLink(e.target.value)}
          placeholder="https://t.me/yourgroup?videochat" />
        <span className="muted small">
          Start a voice chat in your Telegram group and paste its invite link. Audio runs in Telegram.
        </span>
      </label>
      {error && <p className="error">{error}</p>}
      <button className="primary" disabled={!title.trim()}>
        Create session
      </button>
    </form>
  )
}
