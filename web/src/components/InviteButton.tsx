import { useState } from 'react'
import { inTelegram, inviteLinks, openLink } from '../telegram'
import type { Meeting } from '../types'

/**
 * Our own, because Telegram's menu around the app differs between iPhone and Android.
 * For a private session only the host has the code, so only they see the button.
 */
export default function InviteButton({ meeting }: { meeting: Meeting }) {
  const [copied, setCopied] = useState(false)
  const [linkToCopy, setLinkToCopy] = useState<string | null>(null)

  if (meeting.visibility === 'private' && !meeting.invite_code) return null

  const invite = async () => {
    const links = inviteLinks(meeting.invite_code ? `m${meeting.id}_${meeting.invite_code}` : `m${meeting.id}`)
    const text = `Join me on Rozomove: ${meeting.title}`
    if (inTelegram()) {
      const query = `url=${encodeURIComponent(links.telegram ?? links.web)}&text=${encodeURIComponent(text)}`
      return openLink(`https://t.me/share/url?${query}`)
    }
    try {
      if (navigator.share) return await navigator.share({ text, url: links.web })
      await navigator.clipboard.writeText(links.web)
      setCopied(true)
    } catch (e) {
      if ((e as Error).name !== 'AbortError') setLinkToCopy(links.web) // AbortError: they closed the share menu
    }
  }

  return (
    <div className="stack-sm">
      <button onClick={() => void invite()}>{copied ? 'Link copied' : 'Invite someone'}</button>
      {linkToCopy && (
        <label>
          Copy this link
          <input readOnly value={linkToCopy} onFocus={(e) => e.target.select()} />
        </label>
      )}
    </div>
  )
}
