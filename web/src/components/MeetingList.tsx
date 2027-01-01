import { useEffect, useState } from 'react'
import { api } from '../api'
import { allowReminders, haptic } from '../telegram'
import type { Category, Meeting, Progress } from '../types'
import type { View } from '../App'
import { ACTIVITY_LABEL, CATEGORY_LABEL } from '../zones'
import ZoneBars from './ZoneBars'

const dayFmt = new Intl.DateTimeFormat(undefined, { weekday: 'short', day: 'numeric', month: 'short' })
const timeFmt = new Intl.DateTimeFormat(undefined, { hour: 'numeric', minute: '2-digit' })

export function when(iso: string): string {
  const d = new Date(iso)
  const tomorrow = new Date()
  tomorrow.setDate(tomorrow.getDate() + 1)
  const day =
    d.toDateString() === new Date().toDateString() ? 'Today'
    : d.toDateString() === tomorrow.toDateString() ? 'Tomorrow'
    : dayFmt.format(d)
  return `${day}, ${timeFmt.format(d)}`
}

/** The live room counts no time before this. Same as WARM_UP in backend/app/live.py. */
export const opensAt = (m: Meeting) => Date.parse(m.starts_at) - 10 * 60_000

export function isLiveNow(m: Meeting, now = Date.now()): boolean {
  const start = Date.parse(m.starts_at)
  return now >= opensAt(m) && now <= start + m.duration_min * 60_000
}

/** So that nobody without Telegram joins and can't hear the others. */
function voiceLabel(link: string | null): string {
  if (!link) return 'No voice chat'
  return /^https?:\/\/t\.me\//i.test(link) ? 'Voice on Telegram' : 'Voice by link'
}

/** Only you see this. Nothing before your first session, or after a streak ends. */
function Streak({ p }: { p: Progress }) {
  return (
    <p className="streak">
      <strong>{p.streak === 1 ? '1 week' : `${p.streak} weeks in a row`}</strong>
      <span className="small">
        {p.sessions
          ? `This week: ${p.sessions} ${p.sessions === 1 ? 'session' : 'sessions'}, ${p.zone2_minutes} Zone 2 min`
          : `Join a session this week to make it ${p.streak + 1} in a row`}
      </span>
    </p>
  )
}

export default function MeetingList({ go }: { go: (v: View) => void }) {
  const [mine, setMine] = useState(false)
  const [meetings, setMeetings] = useState<Meeting[] | null>(null)
  const [picked, setPicked] = useState<Category | null>(null)
  const [progress, setProgress] = useState<Progress | null>(null)
  const [error, setError] = useState<string | null>(null)

  useEffect(() => {
    api.progress().then(setProgress, () => {}) // the list matters more than the streak
  }, [])

  useEffect(() => {
    setMeetings(null)
    api.meetings(mine).then(setMeetings, (e: Error) => setError(e.message))
  }, [mine])

  // Only topics that have a session, and no filter when there's nothing to choose between.
  const topics = (Object.keys(CATEGORY_LABEL) as Category[]).filter((c) => meetings?.some((m) => m.category === c))
  const canFilter = topics.length > 1 || (topics.length === 1 && !!meetings?.some((m) => !m.category))
  const topic = canFilter && picked && topics.includes(picked) ? picked : null
  const shown = topic ? meetings?.filter((m) => m.category === topic) : meetings

  const join = async (m: Meeting) => {
    haptic()
    setError(null)
    try {
      const updated = await api.join(m.id)
      setMeetings((ms) => ms?.map((x) => (x.id === m.id ? updated : x)) ?? null)
      allowReminders()
    } catch (e) {
      setError((e as Error).message)
      api.meetings(mine).then(setMeetings, () => {}) // it may have been cancelled since the list loaded
    }
  }

  return (
    <section className="stack">
      <h2>Sessions</h2>
      {progress !== null && progress.streak > 0 && <Streak p={progress} />}
      <div className="row">
        <div className="tabs">
          <button className={!mine ? 'active' : ''} onClick={() => setMine(false)}>
            Upcoming
          </button>
          <button className={mine ? 'active' : ''} onClick={() => setMine(true)}>
            Mine
          </button>
        </div>
        <button className="primary compact" onClick={() => go({ name: 'create' })}>
          Host
        </button>
      </div>

      {error && <p className="error">{error}</p>}
      {meetings === null && !error && <p className="muted">Loading…</p>}
      {meetings?.length === 0 && (
        <div className="card empty">
          <ZoneBars />
          <h3>{mine ? 'Nothing planned yet' : 'No sessions yet'}</h3>
          <p className="muted">
            {mine ? 'Sessions you join or host show up here.' : 'Host the first one: pick a topic and a time.'}
          </p>
        </div>
      )}

      {canFilter && (
        <div className="choices" role="group" aria-label="Topic">
          {[null, ...topics].map((c) => (
            <button key={c ?? 'all'} className={topic === c ? 'active' : ''} aria-pressed={topic === c}
              onClick={() => setPicked(c)}>{c ? CATEGORY_LABEL[c] : 'All topics'}</button>
          ))}
        </div>
      )}

      {shown?.map((m) => {
        const live = !m.cancelled && isLiveNow(m)
        return (
          <article key={m.id} className={`card session ${live ? 'now' : ''}`}>
            <div className="row">
              <span className="when">{when(m.starts_at)}</span>
              <span className="pills">
                {m.visibility === 'private' && <span className="pill">Private</span>}
                {m.cancelled && <span className="pill">Cancelled</span>}
                {live && <span className="pill live">Live now</span>}
              </span>
            </div>
            <div className="stack-sm">
              {m.category && <span className="kicker">{CATEGORY_LABEL[m.category]}</span>}
              <h3>{m.title}</h3>
              {m.topic && <p>{m.topic}</p>}
              <p className="muted small">{ACTIVITY_LABEL[m.activity]} · {m.duration_min} min · {voiceLabel(m.voice_link)}</p>
            </div>
            <div className="row foot">
              <span className="small grow">
                Hosted by {m.host.display_name}
                {!m.cancelled && <span className="muted block">
                  {m.attendee_count} signed up{m.joined && ', including you'}
                </span>}
              </span>
              {m.cancelled ? null : m.joined ? (
                <button className={`compact ${live ? 'primary' : ''}`} onClick={() => go({ name: 'live', id: m.id })}>
                  {live ? 'Enter' : 'Open'}
                </button>
              ) : (
                <button className="primary compact" onClick={() => void join(m)}>{live ? 'Join' : 'Sign up'}</button>
              )}
            </div>
          </article>
        )
      })}
    </section>
  )
}
