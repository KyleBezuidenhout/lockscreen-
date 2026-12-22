import { useRef, useState, type PointerEvent, type ReactNode } from 'react'
import { ImagePlus, Link as LinkIcon, Mail, MapPin, Phone } from 'lucide-react'
import { assetUrl, type Block, type Design, type ImageBlock, type LinkBlock, type TextBlock } from './api'
import { fill, isImage, SAMPLE, shown, type Spot, type Zone } from './design'

const channel = (h: string, i: number) => { const c = parseInt(h.slice(i, i + 2), 16) / 255; return c <= 0.03928 ? c / 12.92 : ((c + 0.055) / 1.055) ** 2.4 }
/** Google chooses black or white text from the background. This follows the same idea. */
export const needsDarkText = (hex: string) => 0.2126 * channel(hex, 1) + 0.7152 * channel(hex, 3) + 0.0722 * channel(hex, 5) > 0.36

/** Selecting and dragging. Left out, the pass is a plain picture (template thumbnails). */
export type Editing = {
  selected: string; dragging: Block | null; spot: Spot | null; problems: Set<string>; can: (z: Zone) => boolean
  select: (id: string) => void; grab: (e: PointerEvent, b: Block) => void; resize: (id: string, ratio: number) => void
}

function FakeCode({ type }: { type: Design['layout']['code']['type'] }) {
  // Decorative only: a fixed pattern, so nobody can scan the preview by mistake.
  const wide = type === 'PDF_417', w = wide ? 60 : 21, h = wide ? 16 : 21, cells = []
  for (let y = 0; y < h; y++) for (let x = 0; x < w; x++) {
    const corner = type === 'QR_CODE' && ((x < 7 && y < 7) || (x > 13 && y < 7) || (x < 7 && y > 13))
    const eye = type === 'AZTEC' && Math.max(Math.abs(x - 10), Math.abs(y - 10)) < 5
    if (eye ? Math.max(Math.abs(x - 10), Math.abs(y - 10)) % 2 === 0 : !corner && (x * 7 + (wide ? Math.floor(y / 2) : y) * 13 + x * (wide ? Math.floor(y / 2) : y) * 3) % 5 < 2) cells.push(<rect key={`${x}-${y}`} x={x} y={y} width="1" height="1" />)
  }
  return <svg viewBox={`0 0 ${w} ${h}`} shapeRendering="crispEdges" aria-hidden="true">{cells}{type === 'QR_CODE' && [[0, 0], [14, 0], [0, 14]].map(([x, y]) => <g key={`${x}${y}`}><path d={`M${x} ${y}h7v7h-7zM${x + 1} ${y + 1}v5h5v-5z`} fillRule="evenodd" /><rect x={x + 2} y={y + 2} width="3" height="3" /></g>)}</svg>
}

/** Same maths as crop() in backend/app/services/assets.py. */
function Picture({ b }: { b: ImageBlock }) {
  const src = assetUrl(b.asset), pos = `${b.x}% ${b.y}%`
  return src ? <img src={src} alt="" draggable={false} style={{ objectFit: b.fit, objectPosition: b.fit === 'cover' ? pos : 'center', ...(b.fit === 'cover' && b.zoom > 100 ? { transform: `scale(${b.zoom / 100})`, transformOrigin: pos } : {}) }} />
    : <span className="no-image"><ImagePlus size={18} />Add an image</span>
}
const LINK_ICON = { web: LinkIcon, phone: Phone, email: Mail, map: MapPin }

export default function PassPreview({ design: d, website = '', edit }: { design: Design; website?: string; edit?: Editing }) {
  const [broken, setBroken] = useState<string | null>(null)
  const start = useRef<{ y: number; h: number; w: number } | null>(null)
  const l = d.layout, logo = assetUrl(d.logo_asset), wide = l.logo_style === 'wide'
  const initials = d.brand_name.split(/\s+/).filter(Boolean).slice(0, 2).map((w) => w[0]).join('').toUpperCase() || '?'
  const on = (id: string) => (edit ? { 'aria-pressed': edit.selected === id, onClick: () => edit.select(id) } : {})

  const Shell = edit ? 'button' : 'div'
  const wrap = (b: Block, className: string, children: ReactNode, style?: object) => <div key={b.id} className={`blk ${className}`} style={style} data-block={edit ? b.id : undefined} data-bad={edit?.problems.has(b.id) || undefined} data-moving={edit?.dragging?.id === b.id || undefined}>
    <Shell {...(edit ? { type: 'button' as const, onPointerDown: (e: PointerEvent) => edit.grab(e, b) } : {})} className="blk-hit" {...on(b.id)}>{children}</Shell>
  </div>
  const words = (b: TextBlock, bare = false) => { const s = shown(b, d); return bare ? <span className="bare">{s.value || 'Text'}</span> : <><small>{s.label || 'Label'}</small><b>{s.value || 'Text'}</b></> }
  const picture = (b: ImageBlock, className: string) => <div key={b.id} className="sizable">{wrap(b, className, <Picture b={b} />, { aspectRatio: `1 / ${b.ratio}` })}
    {edit?.selected === b.id && <span className="grip" role="presentation" title="Drag to change the height" onPointerDown={(e) => { e.preventDefault(); e.currentTarget.setPointerCapture(e.pointerId); const r = e.currentTarget.parentElement!.getBoundingClientRect(); start.current = { y: e.clientY, h: r.height, w: r.width } }}
      onPointerMove={(e) => { const s = start.current; if (s) edit.resize(b.id, Math.min(1.5, Math.max(0.15, Math.round((s.h + e.clientY - s.y) / s.w * 1000) / 1000))) }} onPointerUp={() => { start.current = null }} />}</div>
  const strip = (b: TextBlock | ImageBlock) => (isImage(b) ? wrap(b, 'strip', <Picture b={b} />, { aspectRatio: `1 / ${b.ratio}` }) : wrap(b, 'beside', words(b, true)))

  const line = <i className="drop-line" key="line" />
  const withLine = (nodes: ReactNode[], here: boolean, at: number) => (here ? [...nodes.slice(0, at), line, ...nodes.slice(at)] : nodes)
  const at = (zone: Zone, row?: number) => !!edit?.spot && edit.spot.zone === zone && edit.spot.row === row
  /** A place blocks can be dropped. Empty ones only appear while something that fits is being dragged. */
  const zone = (z: Zone, className: string, hint: string, nodes: ReactNode[]) => {
    const open = !!edit?.dragging && edit.can(z)
    if (!nodes.length && !open) return null
    return <div className={`${className} zone`} data-zone={edit ? z : undefined} data-open={open || undefined} data-over={at(z) || undefined}>{nodes.length ? withLine(nodes, at(z), edit?.spot?.at ?? 0) : <span className="drop-hint">{hint}</span>}</div>
  }

  const rows = l.rows.map((r, i) => <div className="pass-row zone" key={r.map((b) => b.id).join()} data-zone={edit ? 'row' : undefined} data-row={i}>{withLine(r.map((b) => wrap(b, 'cell', words(b))), at('row', i), edit?.spot?.at ?? 0)}</div>)
  const code = l.code.type !== 'NONE'
  const front = l.rows.flat().length
  return <div className="pass-stack">
    <div className="pass" data-editing={edit ? true : undefined} style={{ background: d.background_color, color: needsDarkText(d.background_color) ? '#1f1f1f' : '#fff' }} aria-label="Google Wallet pass preview">
      <Shell className="pass-head" {...(edit ? { type: 'button' as const } : {})} {...on('pass')}>
        <span className="pass-top">{wide ? <span className="pass-wide">{l.wide_logo ? <img src={assetUrl(l.wide_logo)!} alt="" /> : 'Wide logo'}</span>
          : <><span className="pass-logo" style={{ background: l.logo_color ?? d.background_color }}>{logo && broken !== logo ? <img src={logo} alt="" style={{ width: `${l.logo_scale}%`, height: `${l.logo_scale}%` }} onError={() => setBroken(logo)} /> : initials}</span><span className="pass-brand">{d.brand_name || 'Brand name'}</span></>}</span>
        <span className="pass-title">{d.program_name || 'Pass title'}</span>
      </Shell>
      {rows.length ? <div className="rows">{withLine(rows, at('newrow'), edit?.spot?.at ?? 0)}</div> : zone('newrow', 'rows', 'Drop text here', [])}
      {(code || edit?.dragging) && zone('above', 'above', 'Above the code', l.above.map(strip))}
      {code ? <Shell className="pass-code" data-wide={l.code.type === 'PDF_417' || undefined} {...(edit ? { type: 'button' as const } : {})} {...on('code')}><FakeCode type={l.code.type} /><span>{fill(l.code.caption, d)}</span></Shell>
        : edit && <button type="button" className="code-off" {...on('code')}>Code is off</button>}
      {(code || edit?.dragging) && zone('below', 'above', 'Below the code', l.below.map(strip))}
      {zone('banner', 'full', 'Drop an image here for a banner', l.banner ? [picture(l.banner, 'pic')] : [])}
      {zone('button', 'pass-btn', 'Drop a link here to make a button', l.button ? [wrap(l.button, 'pill', l.button.label || 'Button')] : [])}
    </div>
    {edit && <section className="inside" aria-label="What customers see when they open the pass">
      <h2>Inside the pass</h2>
      {zone('images', 'inside-images', 'Drop an image here', l.images.map((b) => picture(b, 'pic')))}
      <div className="inside-row muted"><small>Name</small>{SAMPLE.name}</div>
      <div className="inside-row muted"><small>Latest update</small>Your messages show up here</div>
      {zone('text', 'inside-list', 'Drop text here', l.text.map((b) => wrap(b, 'inside-row', words(b))))}
      {front > 0 && <div className="inside-row muted"><small>From the front</small>Google repeats your front text here</div>}
      {zone('links', 'inside-list', 'Drop links here', l.links.map((b: LinkBlock) => { const Icon = LINK_ICON[b.kind]; return wrap(b, 'inside-link', <><Icon size={16} />{b.label || 'Link'}</>) }))}
      {l.show_website && website && <div className="inside-link muted"><LinkIcon size={16} />Website</div>}
      <div className="inside-link muted"><LinkIcon size={16} />Stop update notifications</div>
    </section>}
  </div>
}
