import { useEffect, useRef, useState } from 'react'
import { api } from '../api'
import { connectHeartRate, heartRateSupported, type HeartRateConnection } from '../heartRate'
import { allowReminders, haptic, inTelegram, openLink, telegramBotUsername } from '../telegram'
import type { Effort, Meeting, User } from '../types'
import type { View } from '../App'
import { useLive } from '../useLive'
import { ACTIVITY_LABEL, CATEGORY_LABEL, EFFORTS, ZONE_COACHING, ZONE_LABEL } from '../zones'
import Avatar from './Avatar'
import ExitSession from './ExitSession'
import InviteButton from './InviteButton'
import { opensAt, when } from './MeetingList'
import ZoneBars from './ZoneBars'
import { NOT_MEDICAL, OUTDOOR_NOTICE } from '../consentText'

// Activities that may happen outdoors; a treadmill never does.
const MAYBE_OUTDOOR = new Set(['walk', 'run', 'bike', 'any'])

// Telegram invite links open the group itself; only public groups can link straight to the voice chat.
const GROUP_INVITE = /^https:\/\/t\.me\/(\+|joinchat\/)/i

const STATUS_LABEL = { connecting: 'Connecting', live: 'Live', reconnecting: 'Reconnecting', closed: 'Disconnected', cancelled: 'Cancelled' }

interface Props {
  id: number
  me: User
  go: (v: View) => void
  onMe: (u: User) => void
}

export default function LiveMeeting({ id, me, go, onMe }: Props) {
  const [meeting, setMeeting] = useState<Meeting | null>(null)
  const { participants, status, setBpm, setEffort } = useLive(id)
  const [effort, setEffortState] = useState<Effort | null>(null)
  const [sensor, setSensor] = useState<HeartRateConnection | null>(null)
  const [myBpm, setMyBpm] = useState<number | null>(null)
  const [sensorError, setSensorError] = useState<string | null>(null)
  const [groupRecap, setGroupRecap] = useState(false)
  const sensorRef = useRef<HeartRateConnection | null>(null)

  useEffect(() => {
    api.meeting(id).then((m) => {
      setMeeting(m)
      // Invite links join and land here. Too late for a reminder once the session is about to start.
      if (Date.parse(m.starts_at) - Date.now() > 15 * 60_000) allowReminders()
    }, () => go({ name: 'list' }))
  }, [id, go])

  useEffect(() => {
    api.config().then((c) => setGroupRecap(c.group_recap), () => {})
  }, [])

  const left = useRef(false)
  useEffect(() => {
    left.current = false
    return () => {
      left.current = true
      sensorRef.current?.disconnect()
    }
  }, [])

  // Too early for minutes to count. Checked again now and then, for people who wait here.
  const [early, setEarly] = useState(false)
  useEffect(() => {
    if (!meeting) return
    const check = () => setEarly(Date.now() < opensAt(meeting))
    check()
    const t = window.setInterval(check, 5000)
    return () => window.clearInterval(t)
  }, [meeting])

  const self = participants.find((p) => p.user_id === me.id)
  const others = participants.filter((p) => p.user_id !== me.id)
  const alsoGoing = (meeting?.attendee_count ?? 0) - 1

  // A gentle buzz when you leave Zone 2, so you can course-correct without looking.
  const lastZone = useRef<number | null>(null)
  useEffect(() => {
    const z = self?.zone ?? null
    if (lastZone.current === 2 && z !== null && z !== 2) haptic('medium')
    lastZone.current = z
  }, [self?.zone])

  const connectSensor = async () => {
    setSensorError(null)
    try {
      const conn = await connectHeartRate(
        (bpm) => {
          setMyBpm(bpm)
          setBpm(bpm)
        },
        () => {
          setSensor(null)
          sensorRef.current = null
        },
      )
      if (left.current) return conn.disconnect() // they left while the sensor was connecting
      sensorRef.current = conn
      setSensor(conn)
    } catch (e) {
      setSensorError((e as Error).message)
    }
  }

  const pickEffort = (level: Effort) => {
    haptic()
    setEffortState(level)
    setEffort(level)
  }

  const finish = () => {
    sensorRef.current?.disconnect()
    go(early ? { name: 'list' } : { name: 'summary', id })
  }

  const ackOutdoor = () => {
    api.outdoorNoticeSeen().then(onMe, () => onMe({ ...me, outdoor_notice_at: new Date().toISOString() }))
  }

  const cancelled = status === 'cancelled' || Boolean(meeting?.cancelled)
  useEffect(() => {
    if (cancelled) sensorRef.current?.disconnect()
  }, [cancelled])

  if (!meeting) return <p className="muted">Loading…</p>
  if (cancelled)
    return (
      <section className="stack">
        <h2>{meeting.title}</h2>
        <p className="notice" role="alert">This session was cancelled by its host.</p>
        <button className="primary" onClick={() => go({ name: 'list' })}>See other sessions</button>
      </section>
    )

  const showOutdoor = !me.outdoor_notice_at && MAYBE_OUTDOOR.has(meeting.activity)

  const zone = self?.zone ?? null
  const say = zone
    ? me.easy_mode && zone === 1
      ? 'Nice and easy. That’s just right.'
      : ZONE_COACHING[zone]
    : me.hr_consent && !me.easy_mode
      ? 'Connect a heart-rate sensor or tap how talking feels.'
      : 'Tap how talking feels right now.'

  return (
    <section className="stack">
      <div className="stack-sm">
        <div className="row">
          <span className="kicker">
            {ACTIVITY_LABEL[meeting.activity]}{meeting.category && ` · ${CATEGORY_LABEL[meeting.category]}`}
          </span>
          <span className={`pill ${status === 'live' ? 'live' : ''}`}>{STATUS_LABEL[status]}</span>
        </div>
        <h2>{meeting.title}</h2>
        {meeting.topic && <p className="muted">{meeting.topic}</p>}
      </div>

      {early && (
        <p className="notice small" role="note">
          {meeting.joined && <><strong>You're signed up:</strong> {when(meeting.starts_at)}{alsoGoing > 0 && `, with ${alsoGoing} other${alsoGoing === 1 ? '' : 's'}`}. </>}
          You're early, so feel free to try things out. Your minutes count from 10 minutes before the start.
        </p>
      )}
      {showOutdoor && (
        <div className="notice stack-sm" role="note">
          <strong>{OUTDOOR_NOTICE[0]}</strong>
          {OUTDOOR_NOTICE.slice(1).map((line) => <p key={line} className="small">{line}</p>)}
          <button onClick={ackOutdoor}>Got it</button>
        </div>
      )}
      {me.easy_mode && (
        <p className="notice small" role="note">
          Easy mode: keep it to an easy walk and use the talk test. Please check with a doctor before going harder.
        </p>
      )}

      <div className={`zone-panel zone-${zone ?? 0}`}>
        <div className="row" style={{ alignItems: 'flex-start' }}>
          <div className="stack-sm grow">
            <div className="big">{zone ? ZONE_LABEL[zone] : 'How’s your pace?'}</div>
            {myBpm !== null && sensor && <div className="say">{myBpm} bpm</div>}
          </div>
          <ZoneBars zone={zone} />
        </div>
        <p className="say" aria-live="polite">{say}</p>
        {self?.zone2_pct != null && (
          <div className="stack-sm">
            <div className="meter"><i style={{ width: `${self.zone2_pct}%` }} /></div>
            <span className="small">{self.zone2_pct}% of this session in Zone 2</span>
          </div>
        )}
      </div>

      <div className="stack-sm">
        <h3>Talk test: how does talking feel right now?</h3>
        <div className="grid2">
          {EFFORTS.map((e, i) => (
            <button key={e.level} className={`effort zone-${i + 1} ${effort === e.level ? 'active' : ''}`}
              aria-pressed={effort === e.level} onClick={() => pickEffort(e.level)}>
              <span className="name">{e.label}</span>
              <span className="hint">{e.hint}</span>
            </button>
          ))}
        </div>
      </div>

      {meeting.voice_link ? (
        <div className="stack-sm">
          <button className="primary" onClick={() => openLink(meeting.voice_link!)}>Open voice chat</button>
          {GROUP_INVITE.test(meeting.voice_link) && (
            <p className="muted small">This opens the Telegram group. Tap Join at the top when the voice chat is on.</p>
          )}
          {inTelegram() && meeting.voice_link.startsWith('https://t.me/') && (
            <p className="muted small">
              To come back here: {groupRecap && !early && meeting.visibility === 'public' && (
                <>tap <strong>Open session</strong> in the bot's message in the Rozomove group, or{' '}</>
              )}
              go to @{telegramBotUsername() ?? 'RozomoveBot'} and tap <strong>Open Rozomove</strong>, then your session.
            </p>
          )}
        </div>
      ) : (
        <p className="muted small">This session has no voice chat.</p>
      )}

      <div className="stack-sm">
        <h3>{others.length ? `Moving with you (${others.length})` : 'Moving with you'}</h3>
        {others.length === 0 ? (
          <p className="muted small">No one else is here yet.</p>
        ) : (
          <ul className="card people">
            {others.map((p) => (
              <li key={p.user_id}>
                <Avatar name={p.name} />
                <span className="name">{p.name}</span>
                {p.bpm !== null && <span className="muted small">{p.bpm} bpm</span>}
                <span className={`zone-pill zone-${p.zone ?? 0}`}>{p.zone ? ZONE_LABEL[p.zone] : 'No reading'}</span>
              </li>
            ))}
          </ul>
        )}
        <InviteButton meeting={meeting} />
      </div>

      <div className="stack-sm">
        <h3>Heart rate</h3>
        {!me.hr_consent ? (
          <p className="muted small">
            Heart-rate use is off, so we only use the talk test.{' '}
            <button className="link inline small" onClick={() => go({ name: 'profile' })}>Turn it on in your profile</button>
          </p>
        ) : sensor ? (
          <div className="row">
            <span className="small">Connected: {sensor.deviceName}</span>
            <button onClick={() => { sensor.disconnect(); setSensor(null); sensorRef.current = null }}>Disconnect</button>
          </div>
        ) : heartRateSupported() ? (
          <button onClick={() => void connectSensor()}>Connect Bluetooth heart-rate sensor</button>
        ) : (
          <p className="muted small">
            Bluetooth sensors aren't available in this browser (for example on iPhone). Use the talk test instead.
          </p>
        )}
        {sensorError && <p className="error small">{sensorError}</p>}
      </div>

      <button onClick={finish}>{early ? 'Back to sessions' : 'Finish session'}</button>
      <ExitSession meeting={meeting} isHost={meeting.host.id === me.id}
        onExit={() => { sensorRef.current?.disconnect(); go({ name: 'list' }) }} />
      {groupRecap && meeting.visibility === 'public' && (
        <p className="muted small">
          Afterwards, the Rozomove group gets a short recap: {me.name_in_recap ? 'first names' : 'first names (not yours)'}{' '}
          and everyone's Zone 2 minutes added together.{' '}
          <button className="link inline small" onClick={() => go({ name: 'profile' })}>Change this in your profile</button>
        </p>
      )}
      <p className="muted small">{NOT_MEDICAL}</p>
    </section>
  )
}
