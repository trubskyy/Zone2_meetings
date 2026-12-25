import { useEffect, useRef, useState } from 'react'
import { api } from '../api'
import { connectHeartRate, heartRateSupported, type HeartRateConnection } from '../heartRate'
import { haptic, openLink } from '../telegram'
import type { Effort, Meeting, User } from '../types'
import type { View } from '../App'
import { useLive } from '../useLive'
import { EFFORTS, ZONE_COACHING, ZONE_LABEL } from '../zones'
import { NOT_MEDICAL, OUTDOOR_NOTICE } from '../consentText'

// Activities that may happen outdoors; a treadmill never does.
const MAYBE_OUTDOOR = new Set(['walk', 'run', 'bike', 'any'])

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
  const sensorRef = useRef<HeartRateConnection | null>(null)

  useEffect(() => {
    api.meeting(id).then(setMeeting, () => go({ name: 'list' }))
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

  const leave = () => {
    sensorRef.current?.disconnect()
    go({ name: 'summary', id })
  }

  const ackOutdoor = () => {
    api.outdoorNoticeSeen().then(onMe, () => onMe({ ...me, outdoor_notice_at: new Date().toISOString() }))
  }

  if (!meeting) return <p className="muted">Loading…</p>
  const showOutdoor = !me.outdoor_notice_at && MAYBE_OUTDOOR.has(meeting.activity)

  return (
    <section className="stack">
      <div className="row">
        <h2>{meeting.title}</h2>
        <span className={`pill ${status === 'live' ? 'live' : ''}`}>{status}</span>
      </div>
      {meeting.topic && <p className="small">{meeting.topic}</p>}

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

      {meeting.voice_link ? (
        <button className="primary" onClick={() => openLink(meeting.voice_link!)}>
          🎧 Open voice chat
        </button>
      ) : (
        <p className="muted small">The host hasn't added a voice chat link yet.</p>
      )}

      <div className={`card me zone-${self?.zone ?? 0}`}>
        <div className="big">{self?.zone ? ZONE_LABEL[self.zone] : 'Waiting for a reading'}</div>
        {myBpm !== null && sensor && <div className="muted">{myBpm} bpm</div>}
        <div className="small">
          {self?.zone
            ? me.easy_mode && self.zone === 1
              ? 'Nice and easy. That’s just right.'
              : ZONE_COACHING[self.zone]
            : me.hr_consent && !me.easy_mode
              ? 'Connect a heart-rate sensor or tap how talking feels.'
              : 'Tap how talking feels right now.'}
        </div>
        {self?.zone2_pct != null && <div className="muted small">{self.zone2_pct}% of this session in Zone 2</div>}
      </div>
      <p className="muted small">{NOT_MEDICAL}</p>

      <div className="stack-sm">
        <strong className="small">Heart rate</strong>
        {!me.hr_consent ? (
          <p className="muted small">
            Heart-rate use is off, so we only use the talk test.{' '}
            <button className="link inline small" onClick={() => go({ name: 'profile' })}>Turn it on in your profile</button>
          </p>
        ) : sensor ? (
          <div className="row">
            <span className="small">✅ {sensor.deviceName}</span>
            <button onClick={() => { sensor.disconnect(); setSensor(null); sensorRef.current = null }}>Disconnect</button>
          </div>
        ) : heartRateSupported() ? (
          <button onClick={() => void connectSensor()}>Connect Bluetooth heart-rate sensor</button>
        ) : (
          <p className="muted small">
            Bluetooth sensors aren't available in this browser (for example on iPhone). Use the talk test below.
          </p>
        )}
        {sensorError && <p className="error small">{sensorError}</p>}
      </div>

      <div className="stack-sm">
        <strong className="small">Talk test: how does talking feel right now?</strong>
        <div className="grid2">
          {EFFORTS.map((e) => (
            <button key={e.level} className={effort === e.level ? 'active' : ''} onClick={() => pickEffort(e.level)}>
              {e.label}
              <span className="muted small block">{e.hint}</span>
            </button>
          ))}
        </div>
      </div>

      <div className="stack-sm">
        <strong className="small">Riding with you ({others.length})</strong>
        <div className="grid2">
          {others.map((p) => (
            <div key={p.user_id} className={`card tile zone-${p.zone ?? 0}`}>
              <div>{p.name}</div>
              <div className="small">
                {p.zone ? ZONE_LABEL[p.zone] : '—'}
                {p.bpm !== null && ` · ${p.bpm} bpm`}
              </div>
            </div>
          ))}
        </div>
      </div>

      <button onClick={leave}>Finish session</button>
    </section>
  )
}
