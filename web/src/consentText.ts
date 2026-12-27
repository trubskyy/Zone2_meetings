// Safety and consent copy. Health wording follows the company repo's brain/claims.md:
// general wellness only, nothing that diagnoses, treats or detects a condition.
// If HR_CONSENT_POINTS changes in substance, bump HR_CONSENT_VERSION in backend/app/consent.py
// so that everyone is asked again.

export const NOT_MEDICAL =
  "Zone 2 Club isn't a medical device and doesn't give medical advice. Zones are estimates, not medical readings."

/** Own wording, after the ACSM 2018 pre-participation logic (not the PAR-Q+ form itself). */
export const SAFETY_QUESTIONS = [
  'Has a doctor ever told you that you have a heart condition or high blood pressure?',
  'Do you get chest pain or pressure at rest, in daily life, or when you’re active?',
  'In the last 12 months, have you lost your balance because of dizziness, or passed out?',
  'Do you have diabetes, kidney disease, or another long-term condition affecting your heart, lungs or metabolism?',
  'Do you take medicine for your heart or blood pressure?',
  'Has a doctor told you to exercise only under medical supervision?',
]

export const SAFETY_PRIVACY =
  'Your answers stay on this device. We only save whether to set you up for easy walking.'

export const CLEARANCE_ADVICE = [
  'Please check with a doctor before exercising harder than an easy walk.',
  'This isn’t a diagnosis. A “yes” just means a quick check with a doctor is a good idea first.',
  'Until then we’ve set you up for easy walking and the talk test. You can still join any session at your own pace.',
]

export const START_EASY = [
  'Start easy anyway. If you can talk in full sentences but couldn’t sing, you’re probably at an easy aerobic intensity.',
  'Slow down or stop if you feel chest pain, dizziness or unusual breathlessness.',
]

export const HR_CONSENT_TITLE = 'Use your heart rate?'

export const HR_CONSENT_CHANGED =
  'We’ve changed how we use heart rate, so we’re asking again. If you say no, we delete your heart-rate numbers.'

export const HR_CONSENT_POINTS = [
  'Heart rate is health data, so we only use it if you say yes.',
  'We use it to show your zone during a session and to count your Zone 2 minutes afterwards.',
  'Others see your zone, not your heart rate, unless you choose to share the number.',
  'We never store the raw readings. We keep your average heart rate per session and any heart-rate numbers you add to your profile.',
  'You can turn this off any time in your profile. We then delete those heart-rate numbers. Your Zone 2 minutes stay.',
]

export const HR_OFF_NOTE = 'No problem: the talk test works on every phone, no sensor needed.'

export const OUTDOOR_NOTICE = [
  'Heading outside?',
  'Stay aware of traffic and keep one ear free, or use open-ear headphones.',
  'You never need to look at the screen: follow the voice chat, and follow local laws.',
]
