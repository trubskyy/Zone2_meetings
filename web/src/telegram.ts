// Thin wrapper over the Telegram Mini App SDK (loaded in index.html).
// Every function is safe to call outside Telegram, where it falls back to plain web behaviour.
// SDK reference: https://core.telegram.org/bots/webapps

interface TelegramWebApp {
  initData: string
  initDataUnsafe: { start_param?: string; user?: { allows_write_to_pm?: boolean } }
  colorScheme: 'light' | 'dark'
  onEvent(event: 'themeChanged', cb: () => void): void
  setHeaderColor(color: string): void
  setBackgroundColor(color: string): void
  ready(): void
  expand(): void
  openLink(url: string): void
  openTelegramLink(url: string): void
  requestWriteAccess?(callback?: (allowed: boolean) => void): void
  BackButton: { show(): void; hide(): void; onClick(cb: () => void): void; offClick(cb: () => void): void }
  HapticFeedback?: { impactOccurred(style: 'light' | 'medium' | 'heavy'): void }
}

declare global {
  interface Window {
    Telegram?: { WebApp?: TelegramWebApp }
  }
}

const webApp = (): TelegramWebApp | undefined => window.Telegram?.WebApp

/** True only when actually running inside Telegram (the SDK script alone isn't enough). */
export const inTelegram = (): boolean => Boolean(webApp()?.initData)

export const initData = (): string => webApp()?.initData ?? ''

export function initTelegram(): void {
  const tg = webApp()
  if (!inTelegram() || !tg) return
  tg.ready()
  tg.expand()
  applyTheme(tg)
  tg.onEvent('themeChanged', () => applyTheme(tg))
}

/** Our colours, in Telegram's light or dark mode, including the bars Telegram draws around the app. */
function applyTheme(tg: TelegramWebApp): void {
  document.documentElement.dataset.theme = tg.colorScheme
  const bg = getComputedStyle(document.documentElement).getPropertyValue('--bg').trim()
  // Separate tries: older Telegram versions may refuse one and accept the other.
  try {
    tg.setHeaderColor(bg)
  } catch {
    /* keeps Telegram's own header colour */
  }
  try {
    tg.setBackgroundColor(bg)
  } catch {
    /* keeps Telegram's own background colour */
  }
}

/** Deep-link payload: t.me/<bot>/<app>?startapp=... in Telegram, or ?start=... on the web. */
export function startParam(): string | null {
  const fromTelegram = inviteForgotten() ? undefined : webApp()?.initDataUnsafe.start_param
  return fromTelegram ?? new URLSearchParams(location.search).get('start')
}

const FORGOTTEN_KEY = 'z2.forgottenLaunch'

/** Telegram repeats the payload when the page reloads. initData is new each time a link is opened. */
function inviteForgotten(): boolean {
  try {
    return inTelegram() && sessionStorage.getItem(FORGOTTEN_KEY) === initData()
  } catch {
    return false
  }
}

/** After leaving a session: a reload must not join it again. Opening its link again still does. */
export function forgetInvite(meetingId: number): void {
  if (!new RegExp(`^m${meetingId}(_|$)`).test(startParam() ?? '')) return
  const url = new URL(location.href)
  url.searchParams.delete('start')
  history.replaceState(history.state, '', url)
  try {
    if (inTelegram()) sessionStorage.setItem(FORGOTTEN_KEY, initData())
  } catch {
    /* storage unavailable: only a reload inside Telegram would join again */
  }
}

export function openLink(url: string): void {
  const tg = webApp()
  if (inTelegram() && tg) {
    if (/^https:\/\/t\.me\//.test(url)) tg.openTelegramLink(url)
    else tg.openLink(url)
  } else {
    window.open(url, '_blank', 'noopener')
  }
}

let askedToMessage = false

/**
 * Lets the bot send session reminders. People who came through a session link never pressed Start in the bot,
 * and Telegram blocks its messages until they agree. Asks at most once each time the app is opened.
 */
export function allowReminders(): void {
  const tg = webApp()
  if (!inTelegram() || !tg || askedToMessage || tg.initDataUnsafe.user?.allows_write_to_pm) return
  askedToMessage = true
  try {
    tg.requestWriteAccess?.()
  } catch {
    /* Telegram older than 6.9 can't ask */
  }
}

export function haptic(style: 'light' | 'medium' | 'heavy' = 'light'): void {
  webApp()?.HapticFeedback?.impactOccurred(style)
}

/** Shows Telegram's native back button while `onBack` is set; no-op on the web. Returns a cleanup. */
export function setBackButton(onBack: (() => void) | null): () => void {
  const tg = webApp()
  if (!inTelegram() || !tg) return () => {}
  if (!onBack) {
    tg.BackButton.hide()
    return () => {}
  }
  tg.BackButton.onClick(onBack)
  tg.BackButton.show()
  return () => {
    tg.BackButton.offClick(onBack)
    tg.BackButton.hide()
  }
}

const BOT = import.meta.env.VITE_TELEGRAM_BOT_USERNAME as string | undefined
const APP = import.meta.env.VITE_TELEGRAM_APP_SHORT_NAME as string | undefined

export const telegramBotUsername = (): string | undefined => BOT || undefined

/** Invite links for a meeting: a Telegram deep link (if configured) and a plain web link. */
export function inviteLinks(payload: string): { telegram?: string; web: string } {
  const web = `${location.origin}/?start=${encodeURIComponent(payload)}`
  return BOT && APP ? { telegram: `https://t.me/${BOT}/${APP}?startapp=${payload}`, web } : { web }
}
