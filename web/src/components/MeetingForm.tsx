import { useEffect, useRef, useState } from 'react'
import { api } from '../api'
import { allowReminders, inviteLinks } from '../telegram'
import type { Activity, Category, Meeting, User, Visibility } from '../types'
import type { View } from '../App'
import { ACTIVITY_LABEL, CATEGORY_LABEL } from '../zones'

const VISIBILITY_LABEL: Record<Visibility, string> = { public: 'Anyone', private: 'Invite link only' }

/**
 * A public group name (with or without @), or a link with or without https://.
 * The server (_expand_group_name in schemas.py) accepts the same forms and turns a name into a voice chat link.
 */
const GROUP_PATTERN =
  '\\s*(@?[A-Za-z][A-Za-z0-9_]{3,31}|https?://[^\\s.\\/:]+(\\.[^\\s.\\/:]+)+\\S*|[^\\s.\\/:]+(\\.[^\\s.\\/:]+)+\\/\\S+)\\s*'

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
  const [category, setCategory] = useState<Category | null>(null)
  const [topic, setTopic] = useState('')
  const [start, setStart] = useState(defaultStart)
  const [duration, setDuration] = useState(45)
  // Easy mode (a "yes" on the safety self-check) defaults to walking.
  const [activity, setActivity] = useState<Activity>(me.easy_mode ? 'walk' : 'bike')
  const [visibility, setVisibility] = useState<Visibility>('public')
  const [voiceChat, setVoiceChat] = useState(true)
  const [ownGroup, setOwnGroup] = useState(false)
  const [group, setGroup] = useState('')
  // Null until we know whether this deployment has a community group.
  const [hasCommunityGroup, setHasCommunityGroup] = useState<boolean | null>(null)
  const [error, setError] = useState<string | null>(null)
  const [created, setCreated] = useState<Meeting | null>(null)

  useEffect(() => {
    // If we can't tell, ask for a group rather than promise one.
    api.config().then((c) => setHasCommunityGroup(c.community_group), () => setHasCommunityGroup(false))
  }, [])

  // The community group is open to everyone, so a private session always needs its own chat.
  const offersCommunityGroup = visibility === 'public' && hasCommunityGroup !== false
  const asksForGroup = voiceChat && (ownGroup || !offersCommunityGroup)

  const submit = async (e: React.FormEvent) => {
    e.preventDefault()
    setError(null)
    try {
      const m = await api.createMeeting({
        title: title.trim(),
        topic: topic.trim(),
        category,
        starts_at: new Date(start).toISOString(),
        duration_min: duration,
        activity,
        visibility,
        voice_chat: voiceChat,
        voice_link: asksForGroup ? group.trim() : null,
      })
      allowReminders()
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
        Session name
        <input value={title} onChange={(e) => setTitle(e.target.value)} required maxLength={140} placeholder="Founders ride" />
      </label>
      <fieldset>
        <legend>Topic</legend>
        <div className="choices">
          {([[null, 'Any topic'], ...Object.entries(CATEGORY_LABEL)] as [Category | null, string][]).map(([k, v]) => (
            <button key={v} type="button" className={category === k ? 'active' : ''} aria-pressed={category === k}
              onClick={() => setCategory(k)}>{v}</button>
          ))}
        </div>
      </fieldset>
      <label>
        What you'll talk about (optional)
        <textarea value={topic} onChange={(e) => setTopic(e.target.value)} maxLength={2000} rows={3}
          placeholder="Add 2–3 questions to get people talking." />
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
      <fieldset className="card stack-sm">
        <label className="check">
          <input type="checkbox" checked={voiceChat} onChange={(e) => setVoiceChat(e.target.checked)} />
          <span>
            <strong>Voice chat</strong>
            <span className="muted small block">
              {!voiceChat ? 'Off: this session has no voice chat.'
                : asksForGroup ? 'You start it, in your own Telegram group or call.'
                : 'In the Rozomove group on Telegram. Nothing to set up here.'}
            </span>
          </span>
        </label>
        {voiceChat && offersCommunityGroup && (
          <div className="choices">
            {[false, true].map((own) => (
              <button key={String(own)} type="button" className={ownGroup === own ? 'active' : ''}
                aria-pressed={ownGroup === own} onClick={() => setOwnGroup(own)}>
                {own ? 'My own' : 'Rozomove group'}
              </button>
            ))}
          </div>
        )}
        {asksForGroup && (
          <label>
            Your Telegram group or call link
            <input value={group} onChange={(e) => setGroup(e.target.value)} required maxLength={512}
              autoCapitalize="none" autoCorrect="off" spellCheck={false} placeholder="mygroup"
              pattern={GROUP_PATTERN} title="A group name like mygroup, or a link" />
            <span className="muted small">
              {visibility === 'private' && hasCommunityGroup && 'The Rozomove group is open to everyone, so a private session needs its own. '}
              Type the group's public name, or paste its invite link. A Google Meet or Zoom link works too, also for
              people without Telegram.
            </span>
          </label>
        )}
      </fieldset>
      {error && <p className="error">{error}</p>}
      <button className="primary" disabled={!title.trim() || hasCommunityGroup === null}>
        Create session
      </button>
    </form>
  )
}
