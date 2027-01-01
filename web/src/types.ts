export type Activity = 'bike' | 'treadmill' | 'walk' | 'run' | 'any'
export type Category = 'fitness' | 'triathlon' | 'nutrition' | 'politics' | 'ai'
export type Visibility = 'public' | 'private'
export type Effort = 'easy' | 'conversational' | 'short_sentences' | 'breathless'

export interface ZoneBound {
  zone: number
  low: number
  high: number
}

export interface UserPublic {
  id: number
  display_name: string
}

export interface User extends UserPublic {
  username: string | null
  photo_url: string | null
  email: string | null
  /** False for people who signed up by email: messages from the bot can't reach them. */
  on_telegram: boolean
  birth_year: number | null
  resting_hr: number | null
  max_hr: number | null
  zone2_low: number | null
  zone2_high: number | null
  share_bpm: boolean
  name_in_recap: boolean
  weekly_message: boolean
  /** When they confirmed they're 18 or older. */
  adult_confirmed_at: string | null
  safety_check_at: string | null
  easy_mode: boolean
  hr_consent: boolean
  /** Opted in to an older consent text; ask again. */
  hr_consent_lapsed: boolean
  outdoor_notice_at: string | null
  zones: { resting_hr: number; max_hr: number; estimated: boolean; zones: ZoneBound[] }
}

/** Your own week so far, and your weeks in a row. */
export interface Progress {
  streak: number
  sessions: number
  zone2_minutes: number
}

export interface Meeting {
  id: number
  title: string
  /** The host's own words. */
  topic: string
  /** Picked from the list. Null: any topic. */
  category: Category | null
  host: UserPublic
  starts_at: string
  duration_min: number
  activity: Activity
  visibility: Visibility
  voice_link: string | null
  attendee_count: number
  joined: boolean
  cancelled: boolean
  invite_code: string | null
}

export interface MeetingCreate {
  title: string
  /** The host's own words. */
  topic: string
  /** Picked from the list. Null: any topic. */
  category: Category | null
  starts_at: string
  duration_min: number
  activity: Activity
  visibility: Visibility
  voice_chat: boolean
  /** A Telegram group name or a link. Null: the community group for public sessions. */
  voice_link: string | null
}

export interface Attendance {
  user: UserPublic
  joined_at: string | null
  left_at: string | null
  avg_hr: number | null
  /** Null for other people, like the two times above: their minutes are only in the total. */
  tracked_seconds: number | null
  zone2_seconds: number | null
}

export interface MeetingSummary {
  meeting: Meeting
  attendees: Attendance[]
  /** Who took part, not everyone who joined. */
  people: number
  /** Null if it would be one other person's own minutes. */
  total_zone2_minutes: number | null
}

export interface LiveParticipant {
  user_id: number
  name: string
  zone: number | null
  bpm: number | null
  /** Only sent about yourself. */
  zone2_pct?: number | null
}
