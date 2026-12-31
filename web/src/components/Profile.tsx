import { useState } from 'react'
import { api } from '../api'
import { HR_CONSENT_POINTS, NOT_MEDICAL } from '../consentText'
import { inTelegram, openLink, telegramBotUsername } from '../telegram'
import type { User } from '../types'
import { ZONE_LABEL } from '../zones'

type NumField = 'birth_year' | 'resting_hr' | 'max_hr' | 'zone2_low' | 'zone2_high'
type HrField = Exclude<NumField, 'birth_year'>

const HR_FIELDS: { key: HrField; label: string; hint?: string }[] = [
  { key: 'resting_hr', label: 'Resting HR' },
  { key: 'max_hr', label: 'Max HR' },
  { key: 'zone2_low', label: 'Zone 2 from', hint: 'From a lab or field test. Overrides the estimate.' },
  { key: 'zone2_high', label: 'Zone 2 to' },
]

const toForm = (u: User) =>
  Object.fromEntries(
    (['birth_year', ...HR_FIELDS.map((f) => f.key)] as NumField[]).map((k) => [k, u[k]?.toString() ?? '']),
  ) as Record<NumField, string>

interface Props {
  user: User
  onSaved: (u: User) => void
  onRetakeCheck: () => void
  onSignOut: () => void
}

export default function Profile({ user, onSaved, onRetakeCheck, onSignOut }: Props) {
  const [form, setForm] = useState<Record<NumField, string>>(() => toForm(user))
  const [shareBpm, setShareBpm] = useState(user.share_bpm)
  const [nameInRecap, setNameInRecap] = useState(user.name_in_recap)
  const [weeklyMessage, setWeeklyMessage] = useState(user.weekly_message)
  const [status, setStatus] = useState<string | null>(null)
  const [confirmOff, setConfirmOff] = useState(false)
  const num = (k: NumField) => (form[k] ? Number(form[k]) : null)

  const apply = (u: User) => {
    onSaved(u)
    setForm(toForm(u))
    setShareBpm(u.share_bpm)
    setNameInRecap(u.name_in_recap)
    setWeeklyMessage(u.weekly_message)
  }

  const attempt = async (fn: () => Promise<User>, done: string) => {
    try {
      apply(await fn())
      setStatus(done)
    } catch (err) {
      setStatus((err as Error).message)
    }
  }

  const save = (e: React.FormEvent) => {
    e.preventDefault()
    const patch: Partial<User> = {
      birth_year: num('birth_year'),
      name_in_recap: nameInRecap,
      weekly_message: weeklyMessage,
    }
    if (user.hr_consent) {
      patch.share_bpm = shareBpm
      for (const f of HR_FIELDS) patch[f.key] = num(f.key)
    }
    void attempt(() => api.updateMe(patch), 'Saved')
  }

  const setConsent = (granted: boolean) => {
    setConfirmOff(false)
    void attempt(
      () => api.setHrConsent(granted),
      granted ? 'Heart-rate use is on.' : 'Heart-rate use is off, and your heart-rate numbers are deleted.',
    )
  }

  return (
    <form className="stack" onSubmit={save}>
      <h2>Your zones</h2>
      <ol className="ladder">
        {user.zones.zones.map((z) => (
          <li key={z.zone} className={`zone-${z.zone}`}>
            <span>{ZONE_LABEL[z.zone]}</span>
            <span>{z.low}–{z.high} bpm</span>
          </li>
        ))}
      </ol>
      <p className="muted small">
        These are estimates.
        {user.zones.estimated && !user.birth_year && ' Add your birth year to make them more personal.'}
        {user.hr_consent && user.zones.estimated && ' Your resting and max heart rate, or tested Zone 2 numbers, make them more accurate.'}
      </p>

      <label>
        Birth year
        <input type="number" inputMode="numeric" value={form.birth_year}
          onChange={(e) => setForm({ ...form, birth_year: e.target.value })} />
        <span className="muted small">Used to estimate your zones</span>
      </label>

      <h2>Group recap</h2>
      <label className="check">
        <input type="checkbox" checked={nameInRecap} onChange={(e) => setNameInRecap(e.target.checked)} />
        <span>
          Show my first name in the recap of public sessions
          <span className="muted small block">
            The Rozomove group on Telegram sees who took part and everyone's Zone 2 minutes added together, never
            your own. If this is off, you're counted without your name.
          </span>
        </span>
      </label>

      {user.on_telegram && (
        <>
          <h2>Weekly message</h2>
          <label className="check">
            <input type="checkbox" checked={weeklyMessage} onChange={(e) => setWeeklyMessage(e.target.checked)} />
            <span>
              Send me my week on Telegram
              <span className="muted small block">
                On Mondays, after a week with at least one session: your sessions, Zone 2 minutes and weeks in a row.
                Only you get it.
              </span>
            </span>
          </label>
        </>
      )}

      <h2>Heart rate</h2>
      {user.hr_consent ? (
        <>
          <div className="grid2">
            {HR_FIELDS.map((f) => (
              <label key={f.key}>
                {f.label}
                <input type="number" inputMode="numeric" value={form[f.key]}
                  onChange={(e) => setForm({ ...form, [f.key]: e.target.value })} />
                {f.hint && <span className="muted small">{f.hint}</span>}
              </label>
            ))}
          </div>
          <label className="check">
            <input type="checkbox" checked={shareBpm} onChange={(e) => setShareBpm(e.target.checked)} />
            Show my exact heart rate to others in a session (otherwise they only see my zone)
          </label>
        </>
      ) : (
        <ul className="points small">
          {HR_CONSENT_POINTS.map((p) => <li key={p}>{p}</li>)}
        </ul>
      )}

      {status && <p className="small">{status}</p>}
      <button className="primary">Save</button>

      {user.hr_consent ? (
        confirmOff ? (
          <div className="notice stack-sm">
            <p className="small">
              Turn off heart-rate use? We delete your heart-rate numbers and the average heart rate of past
              sessions. Your Zone 2 minutes stay.
            </p>
            <div className="row">
              <button type="button" onClick={() => setConfirmOff(false)}>Keep it on</button>
              <button type="button" className="danger" onClick={() => setConsent(false)}>Turn off and delete</button>
            </div>
          </div>
        ) : (
          <button type="button" onClick={() => setConfirmOff(true)}>Turn off heart-rate use</button>
        )
      ) : (
        <button type="button" onClick={() => setConsent(true)}>Yes, use my heart rate</button>
      )}

      <h2>Safety</h2>
      <p className="small">
        {user.easy_mode
          ? 'You’re set up for easy walking and the talk test. Please check with a doctor before exercising harder than an easy walk.'
          : 'You’ve done the safety self-check.'}
      </p>
      <button type="button" onClick={onRetakeCheck}>Retake the self-check</button>
      <p className="muted small">
        {NOT_MEDICAL} Check with a doctor before starting exercise if you have a heart condition or symptoms.
      </p>

      {inTelegram() && telegramBotUsername() && (
        <>
          <h2>Messages</h2>
          <p className="small">Reminders come from @{telegramBotUsername()}. You can open Rozomove from that chat too.</p>
          <button type="button" onClick={() => openLink(`https://t.me/${telegramBotUsername()}`)}>Open the bot's chat</button>
        </>
      )}

      {/* Inside Telegram the app would sign you straight back in. */}
      {!inTelegram() && (
        <>
          <h2>Account</h2>
          <p className="small">{user.email ? `Signed in as ${user.email}.` : 'Signed in with Telegram.'}</p>
          <button type="button" onClick={onSignOut}>Sign out</button>
        </>
      )}
    </form>
  )
}
