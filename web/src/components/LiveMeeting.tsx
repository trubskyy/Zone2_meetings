import { useEffect, useRef, useState } from 'react'
import { api } from '../api'
import { connectHeartRate, heartRateSupported, type HeartRateConnection } from '../heartRate'
import { allowReminders, forgetInvite, haptic, openLink } from '../telegram'
import type { Effort, Meeting, User } from '../types'
import type { View } from '../App'
import { useLive } from '../useLive'
import { ACTIVITY_LABEL, EFFORTS, ZONE_COACHING, ZONE_LABEL } from '../zones'
import Avatar from './Avatar'
import { isLiveNow } from './MeetingList'
import ZoneBars from './ZoneBars'
import { NOT_MEDICAL, OUTDOOR_NOTICE } from '../consentText'

// Activities that may happen outdoors; a treadmill never does.
const MAYBE_OUTDOOR = new Set(['walk', 'run', 'bike', 'any'])

// Telegram invite links open the group itself; only public groups can link straight to the voice chat.
const GROUP_INVITE = /^https:\/\/t\.me\/(\+|joinchat\/)/i

const STATUS_LABEL = { connecting: 'Connecting', live: 'Live', reconnecting: 'Reconnecting', closed: 'Disconnected' }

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
  const [confirmLeave, setConfirmLeave] = useState(false)
  const [leaveError, setLeaveError] = useState<string | null>(null)
  const sensorRef = useRef<HeartRateConnection | null>(null)

  useEffect(() => {
    api.meeting(id).then((m) => {
      setMeeting(m)
      // Invite links join and land here. Too late for a reminder once the session is about to start.
      if (Date.parse(m.starts_at) - Date.now() > 15 * 60_000) allowReminders()
    }, () => go({ name: 'list' }))
  }, [id, go])

  useEffect(() => () => sensorRef.current?.disconnect(), [])

  const self = participants.find((p) => p.user_id === me.id)
  const others = participants.filter((p) => p.user_id !== me.id)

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
    go({ name: 'summary', id })
  }

  const giveUpPlace = async () => {
    setLeaveError(null)
    try {
      await api.leave(id)
      forgetInvite(id)
      sensorRef.current?.disconnect()
      go({ name: 'list' })
    } catch (e) {
      setLeaveError((e as Error).message)
    }
  }

  const ackOutdoor = () => {
    api.outdoorNoticeSeen().then(onMe, () => onMe({ ...me, outdoor_notice_at: new Date().toISOString() }))
  }

  if (!meeting) return <p className="muted">Loading…</p>
  // Not the host: the session would be left without one.
  const canLeave = meeting.host.id !== me.id && Date.parse(meeting.starts_at) > Date.now()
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
          <span className="kicker">{ACTIVITY_LABEL[meeting.activity]}</span>
          <span className={`pill ${status === 'live' ? 'live' : ''}`}>{STATUS_LABEL[status]}</span>
        </div>
        <h2>{meeting.title}</h2>
        {meeting.topic && <p className="muted">{meeting.topic}</p>}
      </div>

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

      <button onClick={finish}>Finish session</button>
      {canLeave && (confirmLeave ? (
        <div className="notice stack-sm">
          <p className="small">
            Give up your place? You won't get a reminder.{' '}
            {meeting.visibility === 'private' ? 'To come back, you need the invite link.' : 'You can join again any time.'}
            {(zone !== null || isLiveNow(meeting)) && ' Minutes from before the start are deleted; Finish session keeps them.'}
          </p>
          {leaveError && <p className="error small">{leaveError}</p>}
          <div className="row">
            <button onClick={() => setConfirmLeave(false)}>Stay</button>
            <button className="danger" onClick={() => void giveUpPlace()}>Leave</button>
          </div>
        </div>
      ) : (
        <button onClick={() => setConfirmLeave(true)}>Can't make it? Leave session</button>
      ))}
      <p className="muted small">{NOT_MEDICAL}</p>
    </section>
  )
}
