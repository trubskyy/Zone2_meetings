import { useState } from 'react'
import { api } from '../api'
import {
  CLEARANCE_ADVICE,
  HR_CONSENT_CHANGED,
  HR_CONSENT_POINTS,
  HR_CONSENT_TITLE,
  HR_OFF_NOTE,
  NOT_MEDICAL,
  SAFETY_PRIVACY,
  SAFETY_QUESTIONS,
  START_EASY,
} from '../consentText'
import type { User } from '../types'

type Step = 'intro' | 'check' | 'result' | 'heart-rate'

const STEPS: Step[] = ['intro', 'check', 'result', 'heart-rate']

function Progress({ step }: { step: Step }) {
  const at = STEPS.indexOf(step)
  return <div className="steps" aria-hidden="true">{STEPS.map((s, i) => <i key={s} className={i <= at ? 'done' : ''} />)}</div>
}

/** One-time safety self-check plus the heart-rate consent choice. Shown until the self-check is done. */
export default function Onboarding({ user, onDone }: { user: User; onDone: (u: User) => void }) {
  const [step, setStep] = useState<Step>(user.safety_check_at && user.hr_consent_lapsed ? 'heart-rate' : 'intro')
  const [answers, setAnswers] = useState<(boolean | null)[]>(() => SAFETY_QUESTIONS.map(() => null))
  const [saved, setSaved] = useState<User>(user)
  const [adult, setAdult] = useState(false)
  const [busy, setBusy] = useState(false)
  const [error, setError] = useState<string | null>(null)

  const run = async (fn: () => Promise<void>) => {
    setBusy(true)
    setError(null)
    try {
      await fn()
    } catch (e) {
      setError((e as Error).message)
    } finally {
      setBusy(false)
    }
  }

  const submitCheck = () =>
    run(async () => {
      setSaved(await api.safetyCheck(answers.some((a) => a === true)))
      setStep('result')
    })

  // "No" is sent too: it erases any heart-rate numbers stored before this answer.
  const chooseHr = (granted: boolean) => run(async () => onDone(await api.setHrConsent(granted)))

  if (step === 'intro')
    return (
      <section className="stack">
        <Progress step={step} />
        <h2>Before your first session</h2>
        <p>Six quick yes-or-no questions, so we can set you up safely. It takes under a minute.</p>
        <p className="muted small">{NOT_MEDICAL}</p>
        <label className="check">
          <input type="checkbox" checked={adult} onChange={(e) => setAdult(e.target.checked)} />
          <span>I'm 18 or older. Rozomove is for adults only.</span>
        </label>
        <button className="primary" disabled={!adult} onClick={() => setStep('check')}>Start</button>
      </section>
    )

  if (step === 'check')
    return (
      <section className="stack">
        <Progress step={step} />
        <h2>Safety self-check</h2>
        {SAFETY_QUESTIONS.map((q, i) => (
          <fieldset key={q} className="card question">
            <legend>{q}</legend>
            <div className="grid2">
              {[true, false].map((v) => (
                <button key={String(v)} type="button" className={answers[i] === v ? 'active' : ''}
                  aria-pressed={answers[i] === v}
                  onClick={() => setAnswers(answers.map((a, j) => (j === i ? v : a)))}>
                  {v ? 'Yes' : 'No'}
                </button>
              ))}
            </div>
          </fieldset>
        ))}
        <p className="muted small">{SAFETY_PRIVACY}</p>
        {error && <p className="error small">{error}</p>}
        <button className="primary" disabled={busy || answers.includes(null)} onClick={() => void submitCheck()}>
          Continue
        </button>
      </section>
    )

  if (step === 'result')
    return (
      <section className="stack">
        <Progress step={step} />
        <h2>{saved.easy_mode ? 'Check with a doctor first' : 'You’re good to go'}</h2>
        {(saved.easy_mode ? CLEARANCE_ADVICE : START_EASY).map((line) => <p key={line}>{line}</p>)}
        {/* Someone retaking the check who already chose heart-rate use isn't asked again. */}
        <button className="primary" onClick={() => (saved.hr_consent ? onDone(saved) : setStep('heart-rate'))}>
          Continue
        </button>
      </section>
    )

  return (
    <section className="stack">
      <Progress step={step} />
      <h2>{HR_CONSENT_TITLE}</h2>
      {user.hr_consent_lapsed && <p>{HR_CONSENT_CHANGED}</p>}
      <ul className="points">
        {HR_CONSENT_POINTS.map((p) => <li key={p}>{p}</li>)}
      </ul>
      <p className="muted small">{HR_OFF_NOTE}</p>
      {error && <p className="error small">{error}</p>}
      <button className="primary" disabled={busy} onClick={() => void chooseHr(true)}>Yes, use my heart rate</button>
      <button disabled={busy} onClick={() => void chooseHr(false)}>No, talk test only</button>
    </section>
  )
}
