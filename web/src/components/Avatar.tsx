/** Initial in a circle. We don't load Telegram photo URLs, so opening the app makes no extra outside requests. */
export default function Avatar({ name }: { name: string }) {
  return <span className="avatar" aria-hidden="true">{[...name.trim()][0]?.toUpperCase() ?? '?'}</span>
}
