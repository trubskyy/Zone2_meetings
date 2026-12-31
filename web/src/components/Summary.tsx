import { useEffect, useState } from 'react'
import { api } from '../api'
import type { MeetingSummary, User } from '../types'
import type { View } from '../App'

const mins = (s: number) => Math.round(s / 60)

export default function Summary({ id, me, go }: { id: number; me: User; go: (v: View) => void }) {
  const [summary, setSummary] = useState<MeetingSummary | null>(null)
  const [error, setError] = useState<string | null>(null)

  useEffect(() => {
    // Give the server a moment to persist our live totals after the socket closes.
    const t = window.setTimeout(() => api.summary(id).then(setSummary, (e: Error) => setError(e.message)), 500)
    return () => window.clearTimeout(t)
  }, [id])

  if (error) return <p className="error">{error}</p>
  if (!summary) return <p className="muted">Saving your session…</p>

  const mine = summary.attendees.find((a) => a.user.id === me.id)
  const zone2 = mine?.zone2_seconds ?? 0
  const pct = mine?.tracked_seconds ? Math.round((100 * zone2) / mine.tracked_seconds) : null

  return (
    <section className="stack">
      <div className="stack-sm">
        <span className="kicker">{summary.meeting.title}</span>
        <h2>Nice work</h2>
      </div>
      {mine && (
        <div className="result stack">
          <div>
            <div className="big">{mins(zone2)}</div>
            <strong>{mins(zone2) === 1 ? 'minute' : 'minutes'} in Zone 2</strong>
          </div>
          {pct !== null && (
            <div className="stack-sm">
              <div className="meter"><i style={{ width: `${pct}%` }} /></div>
              <span className="small">{pct}% of your tracked time</span>
            </div>
          )}
          {mine.avg_hr !== null && <div className="small">Average heart rate: {Math.round(mine.avg_hr)} bpm</div>}
        </div>
      )}
      {summary.people > 1 && summary.total_zone2_minutes !== null && (
        <p className="card">
          Together, {summary.people} people logged{' '}
          <strong>{Math.round(summary.total_zone2_minutes)} Zone 2 minutes</strong>.
        </p>
      )}
      <button className="primary" onClick={() => go({ name: 'list' })}>
        Back to sessions
      </button>
    </section>
  )
}
