import { inTelegram, startParam } from './telegram'
import type { Meeting, MeetingCreate, MeetingSummary, Progress, User } from './types'

const BASE = (import.meta.env.VITE_API_URL as string | undefined) ?? ''
const TOKEN_KEY = 'z2.token'

/** In a browser you stay signed in until you sign out. Telegram signs in again each time, so there it's per tab. */
const storage = () => (inTelegram() ? sessionStorage : localStorage)

let token: string | null = null
try {
  token = storage().getItem(TOKEN_KEY)
} catch {
  /* storage unavailable (private mode / some web views) — stay in memory */
}

export const getToken = () => token

export function setToken(t: string | null): void {
  token = t
  try {
    if (t) storage().setItem(TOKEN_KEY, t)
    else storage().removeItem(TOKEN_KEY)
  } catch {
    /* ignore */
  }
}

let signedOut: (() => void) | null = null

/** Called when the server no longer accepts our sign-in, for example after it expired. */
export function onSignedOut(cb: () => void): void {
  signedOut = cb
}

export class ApiError extends Error {
  constructor(public status: number, message: string) {
    super(message)
  }
}

async function request<T>(method: string, path: string, body?: unknown): Promise<T> {
  const headers: Record<string, string> = {}
  if (body !== undefined) headers['Content-Type'] = 'application/json'
  if (token) headers.Authorization = `Bearer ${token}`
  const res = await fetch(`${BASE}/api${path}`, {
    method,
    headers,
    body: body === undefined ? undefined : JSON.stringify(body),
  })
  if (res.status === 401 && token) {
    setToken(null)
    signedOut?.()
  }
  if (!res.ok) {
    let detail = res.statusText
    try {
      const data = await res.json()
      // A string, or a list of what was wrong with the input.
      const message = typeof data.detail === 'string' ? data.detail : data.detail?.[0]?.msg
      if (message) detail = message.replace(/^Value error, /, '')
    } catch {
      /* non-JSON error */
    }
    throw new ApiError(res.status, detail)
  }
  return res.status === 204 ? (undefined as T) : ((await res.json()) as T)
}

interface TokenOut {
  token: string
  user: User
}

async function authenticate(path: string, body: Record<string, unknown>): Promise<User> {
  // The server keeps a link's src_<name> from the first sign-in, to count which channels bring people.
  const out = await request<TokenOut>('POST', path, { ...body, start: startParam() })
  setToken(out.token)
  return out.user
}

export interface Config {
  community_group: boolean
  group_recap: boolean
  email_login: boolean
}

let configRequest: Promise<Config> | null = null

export const api = {
  loginTelegramWebApp: (init_data: string) => authenticate('/auth/telegram-webapp', { init_data }),
  loginTelegramWidget: (data: Record<string, unknown>) => authenticate('/auth/telegram-login', data),
  loginDev: (name: string) => authenticate('/auth/dev', { name }),

  emailCode: (email: string) => request<void>('POST', '/auth/email/code', { email }),
  /** Null: the code is right but they're new, so ask for a name and call this again with it. */
  loginEmail: async (email: string, code: string, name?: string): Promise<User | null> => {
    const out = await request<TokenOut | { needs_name: true; token: null }>('POST', '/auth/email/login', {
      email, code, name, start: startParam(),
    })
    if (out.token === null) return null
    setToken(out.token)
    return out.user
  },

  /** Doesn't change while the app is open, so it's asked for once. */
  config: (): Promise<Config> =>
    (configRequest ??= request<Config>('GET', '/config').catch((e) => {
      configRequest = null
      throw e
    })),

  me: () => request<User>('GET', '/me'),
  progress: () => request<Progress>('GET', '/me/progress'),
  updateMe: (patch: Partial<User>) => request<User>('PATCH', '/me', patch),
  confirmAdult: () => request<User>('POST', '/me/adult'),
  /** Sends only the outcome of the self-check, never the answers. */
  safetyCheck: (needs_clearance: boolean) => request<User>('POST', '/me/safety-check', { needs_clearance }),
  setHrConsent: (granted: boolean) => request<User>('PUT', '/me/hr-consent', { granted }),
  outdoorNoticeSeen: () => request<User>('POST', '/me/outdoor-notice'),

  meetings: (mine = false) => request<Meeting[]>('GET', `/meetings${mine ? '?mine=true' : ''}`),
  meeting: (id: number, inviteCode?: string) =>
    request<Meeting>('GET', `/meetings/${id}${inviteCode ? `?invite_code=${encodeURIComponent(inviteCode)}` : ''}`),
  createMeeting: (body: MeetingCreate) => request<Meeting>('POST', '/meetings', body),
  join: (id: number, invite_code?: string) => request<Meeting>('POST', `/meetings/${id}/join`, { invite_code }),
  /** Host only, before the start. Everyone who joined is told on Telegram. */
  cancel: (id: number) => request<Meeting>('POST', `/meetings/${id}/cancel`),
  leave: (id: number) => request<void>('POST', `/meetings/${id}/leave`),
  summary: (id: number) => request<MeetingSummary>('GET', `/meetings/${id}/summary`),
}

export function liveUrl(meetingId: number): string {
  const origin = BASE || location.origin
  const wsOrigin = origin.replace(/^http/, 'ws')
  return `${wsOrigin}/api/meetings/${meetingId}/live?token=${encodeURIComponent(token ?? '')}`
}
