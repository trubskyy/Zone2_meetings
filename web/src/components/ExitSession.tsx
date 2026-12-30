import { useState } from 'react'
import { api } from '../api'
import { forgetInvite } from '../telegram'
import type { Meeting } from '../types'
import { isLiveNow } from './MeetingList'

interface Props {
  meeting: Meeting
  isHost: boolean
  /** They have a reading in this session, so leaving would delete minutes. */
  tracking: boolean
  onExit: () => void
}

/** Before the start: guests can give up their place, and the host can cancel the session for everyone. */
export default function ExitSession({ meeting, isHost, tracking, onExit }: Props) {
  const [confirming, setConfirming] = useState(false)
  const [busy, setBusy] = useState(false)
  const [error, setError] = useState<string | null>(null)

  if (Date.parse(meeting.starts_at) <= Date.now()) return null

  const exit = async () => {
    setBusy(true)
    setError(null)
    try {
      await (isHost ? api.cancel(meeting.id) : api.leave(meeting.id))
      forgetInvite(meeting.id)
      onExit()
    } catch (e) {
      setError((e as Error).message)
      setBusy(false)
    }
  }

  if (!confirming)
    return (
      <button onClick={() => setConfirming(true)}>{isHost ? 'Cancel session' : "Can't make it? Leave session"}</button>
    )

  return (
    <div className="notice stack-sm">
      <p className="small">
        {isHost ? (
          <>
            Cancel this session for everyone? You can't undo this. We'll tell the people who joined on Telegram, if
            they allow messages from the bot. They'll also see it marked as cancelled in the app.
          </>
        ) : (
          <>
            Give up your place? You won't get a reminder.{' '}
            {meeting.visibility === 'private' ? 'To come back, you need the invite link.' : 'You can join again any time.'}
            {(tracking || isLiveNow(meeting)) && ' Minutes from before the start are deleted; Finish session keeps them.'}
          </>
        )}
      </p>
      {error && <p className="error small">{error}</p>}
      <div className="row">
        <button disabled={busy} onClick={() => setConfirming(false)}>{isHost ? 'Keep it' : 'Stay'}</button>
        <button className="danger" disabled={busy} onClick={() => void exit()}>{isHost ? 'Cancel for everyone' : 'Leave'}</button>
      </div>
    </div>
  )
}
