import { useState } from 'react'
import { assetUrl, type Design } from './api'

const channel = (h: string, i: number) => { const c = parseInt(h.slice(i, i + 2), 16) / 255; return c <= 0.03928 ? c / 12.92 : ((c + 0.055) / 1.055) ** 2.4 }
/** Google chooses black or white text from the background. This follows the same idea. */
export const needsDarkText = (hex: string) => 0.2126 * channel(hex, 1) + 0.7152 * channel(hex, 3) + 0.0722 * channel(hex, 5) > 0.36

export const SAMPLE = { name: 'Jordan Lee', points: 1240 }

export function levelFor(points: number, levels: Record<string, number>) {
  return Object.entries(levels).sort((a, b) => a[1] - b[1]).filter(([, min]) => points >= min).at(-1)?.[0] ?? ''
}

/** Same order and row split as front_fields and card_rows in backend/app/services/google_wallet.py. */
export function cardRows(d: Design) {
  const all = [
    d.show_balance && { label: d.balance_label, value: SAMPLE.points.toLocaleString() },
    d.show_tier && { label: d.tier_label, value: levelFor(SAMPLE.points, d.tier_thresholds) },
    d.show_member_name && { label: 'Name', value: SAMPLE.name },
    d.show_member_since && { label: 'Member since', value: String(new Date().getFullYear()) },
    ...d.custom_fields,
  ].filter((f): f is { label: string; value: string } => Boolean(f)).slice(0, 6)
  const size = all.length > 4 || all.length === 3 ? 3 : 2
  return Array.from({ length: Math.ceil(all.length / size) }, (_, i) => all.slice(i * size, i * size + size))
}

function FakeQr() {
  // Decorative only: a fixed pattern, so nobody can scan the preview by mistake.
  const cells = []
  for (let y = 0; y < 21; y++) for (let x = 0; x < 21; x++) {
    const corner = (x < 7 && y < 7) || (x > 13 && y < 7) || (x < 7 && y > 13)
    if (!corner && (x * 7 + y * 13 + x * y * 3) % 5 < 2) cells.push(<rect key={`${x}-${y}`} x={x} y={y} width="1" height="1" />)
  }
  return <svg viewBox="0 0 21 21" shapeRendering="crispEdges" aria-hidden="true">{cells}{[[0, 0], [14, 0], [0, 14]].map(([x, y]) => <g key={`${x}${y}`}><path d={`M${x} ${y}h7v7h-7zM${x + 1} ${y + 1}v5h5v-5z`} fillRule="evenodd" /><rect x={x + 2} y={y + 2} width="3" height="3" /></g>)}</svg>
}

export default function PassPreview({ design: d }: { design: Design }) {
  const [broken, setBroken] = useState<string | null>(null)
  const logo = assetUrl(d.logo_asset), hero = assetUrl(d.hero_asset)
  const initials = d.brand_name.split(/\s+/).filter(Boolean).slice(0, 2).map((w) => w[0]).join('').toUpperCase() || '?'
  return <div className="pass" style={{ background: d.background_color, color: needsDarkText(d.background_color) ? '#1f1f1f' : '#fff' }} aria-label="Google Wallet pass preview">
    <div className="pass-top"><span className="pass-logo" style={{ background: d.background_color }}>{logo && broken !== logo ? <img src={logo} alt="" onError={() => setBroken(logo)} /> : initials}</span><span>{d.brand_name || 'Brand name'}</span></div>
    <div className="pass-title">{d.program_name || 'Program name'}</div>
    {cardRows(d).map((row, i) => <div className="pass-row" key={i}>{row.map((f, j) => <div key={j}><small>{f.label || 'Label'}</small><b>{f.value || 'Value'}</b></div>)}</div>)}
    <div className="pass-code"><FakeQr /><span>8f3a21c7</span></div>
    {hero && <img className="pass-hero" src={hero} alt="" />}
  </div>
}
