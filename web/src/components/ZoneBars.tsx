const HEIGHTS = [42, 100, 72, 50]

/** The Rozomove mark: four effort bars. The bar of the given zone lights up; as a logo, that's Zone 2. */
export default function ZoneBars({ zone = 2, className = '' }: { zone?: number | null; className?: string }) {
  const lit = zone === null ? 0 : Math.min(zone, HEIGHTS.length)
  return (
    <span className={`bars ${className}`} aria-hidden="true">
      {HEIGHTS.map((h, i) => (
        <i key={h} className={lit === i + 1 ? 'lit' : ''} style={{ height: `${h}%` }} />
      ))}
    </span>
  )
}
