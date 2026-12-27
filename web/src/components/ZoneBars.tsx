const LOGO = [42, 100, 72, 50]
const ZONES = [...LOGO, 34] // one bar per zone, 1 to 5

/** The Rozomove mark: four bars with Zone 2 lit. Pass `zone` to show a live zone instead (null: none lit yet). */
export default function ZoneBars({ zone, className = '' }: { zone?: number | null; className?: string }) {
  const heights = zone === undefined ? LOGO : ZONES
  const lit = zone === undefined ? 2 : zone
  return (
    <span className={`bars ${className}`} aria-hidden="true">
      {heights.map((h, i) => (
        <i key={h} className={lit === i + 1 ? 'lit' : ''} style={{ height: `${h}%` }} />
      ))}
    </span>
  )
}
