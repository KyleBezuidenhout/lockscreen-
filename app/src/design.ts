import type { Block, Design, ImageBlock, Layout, LinkBlock, TextBlock, TextKind } from './api'

/** Where a block can sit. Same places as Layout in backend/app/services/design.py. */
export type Zone = 'row' | 'newrow' | 'banner' | 'button' | 'above' | 'below' | 'images' | 'text' | 'links'
export type Spot = { zone: Zone; row?: number; at: number }

export const isImage = (b: Block): b is ImageBlock => b.type === 'image'
export const isLink = (b: Block): b is LinkBlock => b.type === 'link'
export const newId = () => `b${Math.random().toString(36).slice(2, 10)}`

const text = (type: TextKind, label: string, value = ''): TextBlock => ({ id: newId(), type, label, value })
export const image = (): ImageBlock => ({ id: newId(), type: 'image', asset: null, ratio: 0.787, fit: 'cover', x: 50, y: 50, zoom: 100, alt: '' })
const link = (kind: LinkBlock['kind'], label: string): LinkBlock => ({ id: newId(), type: 'link', kind, label, value: '' })

export const PALETTE: { group: string; items: { key: string; name: string; make: () => Block; to?: Zone }[] }[] = [
  { group: 'Your content', items: [
    { key: 'text', name: 'Text', make: () => text('text', 'Label', 'Your text') },
    { key: 'image', name: 'Image', make: image },
    { key: 'link', name: 'Link', make: () => link('web', 'Visit our site') },
    { key: 'button', name: 'Button', make: () => link('web', 'Open'), to: 'button' },
  ] },
  { group: 'Filled in for each customer', items: [
    { key: 'name', name: 'Name', make: () => text('name', 'Name') },
    { key: 'points', name: 'Points', make: () => text('points', '') },
    { key: 'level', name: 'Level', make: () => text('level', '') },
    { key: 'to_next', name: 'To next level', make: () => text('to_next', 'To next level') },
    { key: 'since', name: 'Member since', make: () => text('since', 'Member since') },
    { key: 'member_id', name: 'Member ID', make: () => text('member_id', 'Member ID') },
  ] },
]
export const KIND_NAME: Record<string, string> = { text: 'Text', name: 'Customer name', points: 'Points', level: 'Level', to_next: 'Points to next level', since: 'Member since', member_id: 'Member ID', image: 'Image', link: 'Link' }

// ---------------------------------------------------------------- sample customer
export const SAMPLE = { name: 'Jordan Lee', id: '8f3a21c7' }
const levelsUp = (d: Design) => Object.entries(d.tier_thresholds).sort((a, b) => a[1] - b[1])
/** On the way to the top level, so a 0 to 100 scale previews as 80 and not 1,240. Same as sample_points in design.py. */
export const samplePoints = (d: Design) => { if (d.sample_points !== undefined) return d.sample_points; const top = Math.max(...Object.values(d.tier_thresholds)); return top > 0 && top < 1240 ? Math.floor(top * 0.8) : 1240 }
const facts = (d: Design): Record<string, string> => {
  const points = samplePoints(d), next = levelsUp(d).find(([, min]) => min > points)
  return {
    name: SAMPLE.name, first_name: SAMPLE.name.split(' ')[0], points: points.toLocaleString('en-US'), member_id: SAMPLE.id, since: String(new Date().getFullYear()),
    level: levelsUp(d).filter(([, min]) => points >= min).at(-1)?.[0] ?? '', to_next: next ? (next[1] - points).toLocaleString('en-US') : 'Top level',
  }
}
export const TAGS = [['name', 'Name'], ['first_name', 'First name'], ['points', 'Points'], ['level', 'Level'], ['to_next', 'To next level'], ['member_id', 'Member ID']] as const
export const fill = (s: string, d: Design) => s.replace(/\{(name|first_name|points|level|to_next|since|member_id)\}/g, (_, k) => facts(d)[k])
export const shown = (b: TextBlock, d: Design) => ({
  label: b.type === 'points' ? d.balance_label : b.type === 'level' ? d.tier_label : b.label,
  value: b.type === 'text' ? fill(b.value, d) : facts(d)[b.type],
})

// ---------------------------------------------------------------- finding and moving
const LISTS = ['above', 'below', 'images', 'text', 'links'] as const
const MAX = { above: 2, below: 1, images: 2, text: 8, links: 10 }

export function locate(l: Layout, id: string): { block: Block; spot: Spot } | null {
  for (const zone of ['banner', 'button'] as const) { const b = l[zone]; if (b?.id === id) return { block: b, spot: { zone, at: 0 } } }
  for (const [row, r] of l.rows.entries()) { const at = r.findIndex((b) => b.id === id); if (at >= 0) return { block: r[at], spot: { zone: 'row', row, at } } }
  for (const zone of LISTS) { const at = l[zone].findIndex((b) => b.id === id); if (at >= 0) return { block: l[zone][at], spot: { zone, at } } }
  return null
}

const mapAll = (l: Layout, f: (b: Block) => Block | null): Layout => {
  const list = <T extends Block>(bs: T[]) => bs.map(f).filter(Boolean) as T[]
  return { ...l, banner: l.banner && f(l.banner) as ImageBlock | null, button: l.button && f(l.button) as LinkBlock | null, rows: l.rows.map(list).filter((r) => r.length),
    above: list(l.above), below: list(l.below), images: list(l.images), text: list(l.text), links: list(l.links) }
}
export const update = (l: Layout, id: string, patch: Partial<Block>) => mapAll(l, (b) => (b.id === id ? { ...b, ...patch } as Block : b))
export const remove = (l: Layout, id: string) => mapAll(l, (b) => (b.id === id ? null : b))

/** Can this block go here? Ignores the block itself, so moving within a full zone is fine. */
export function fits(l: Layout, b: Block, s: Spot): boolean {
  const others = remove(l, b.id), text = !isImage(b) && !isLink(b)
  if (s.zone === 'banner') return isImage(b) && !others.banner
  if (s.zone === 'button') return isLink(b) && !others.button
  if (s.zone === 'newrow') return text && others.rows.length < 3
  if (s.zone === 'row') return text && !!l.rows[s.row!] && l.rows[s.row!].filter((x) => x.id !== b.id).length < 3
  const allowed = { above: !isLink(b), below: !isLink(b), images: isImage(b), text, links: isLink(b) }[s.zone]
  return allowed && others[s.zone].length < MAX[s.zone]
}

const RATIO: Partial<Record<Zone, number>> = { banner: 0.787, images: 0.4, above: 0.1, below: 0.1 }
const sized = (z: Zone) => (z === 'below' ? 'above' : z)

export function place(l: Layout, b: Block, s: Spot): Layout {
  if (!fits(l, b, s)) return l
  const from = locate(l, b.id)?.spot.zone
  // The copy goes in under a temporary id before the original comes out, so positions never shift.
  const put = { ...b, id: '__placing', ...(isImage(b) && (!from || sized(from) !== sized(s.zone)) ? { ratio: RATIO[s.zone] } : {}) } as Block
  const into = <T,>(list: T[]) => [...list.slice(0, s.at), put as T, ...list.slice(s.at)]
  const next: Layout = s.zone === 'banner' ? { ...remove(l, b.id), banner: put as ImageBlock } : s.zone === 'button' ? { ...remove(l, b.id), button: put as LinkBlock }
    : s.zone === 'newrow' ? { ...l, rows: into(l.rows.map((r) => r)).map((r) => (Array.isArray(r) ? r : [put as TextBlock])) }
    : s.zone === 'row' ? { ...l, rows: l.rows.map((r, i) => (i === s.row ? into(r) : r)) }
    : { ...l, [s.zone]: into(l[s.zone] as Block[]) }
  return mapAll(next, (x) => (x.id === b.id ? null : x.id === '__placing' ? { ...x, id: b.id } as Block : x))
}

/** Where a block goes when it is clicked instead of dragged. */
export function bestSpot(l: Layout, b: Block, want?: Zone): Spot | null {
  const row = l.rows.findIndex((r) => r.length < 2)
  const tries: Spot[] = want ? [{ zone: want, at: 0 }] : isImage(b) ? [{ zone: 'banner', at: 0 }, { zone: 'images', at: l.images.length }, { zone: 'above', at: l.above.length }]
    : isLink(b) ? [{ zone: 'links', at: l.links.length }] : [...(row >= 0 ? [{ zone: 'row' as Zone, row, at: 9 }] : []), { zone: 'newrow', at: l.rows.length }, { zone: 'text', at: l.text.length }]
  return tries.find((s) => fits(l, b, s)) ?? null
}

/** One step earlier or later, for people who do not drag. */
export function nudge(l: Layout, id: string, by: -1 | 1): Layout {
  const f = locate(l, id); if (!f) return l
  const { block, spot: { zone, row, at } } = f
  if (zone === 'banner' || zone === 'button') return l
  const list: Block[] = zone === 'row' ? l.rows[row!] : l[zone as 'text']
  const to = at + by
  if (to >= 0 && to < list.length) return place(l, block, { zone, row, at: by > 0 ? to + 1 : to })
  if (zone !== 'row') return l
  const other = row! + by
  if (l.rows[other] && l.rows[other].length < 3) return place(l, block, { zone: 'row', row: other, at: by > 0 ? 0 : 9 })
  return list.length > 1 ? place(l, block, { zone: 'newrow', at: by > 0 ? row! + 1 : row! }) : l
}

export const PLACES: { zone: Zone; name: string }[] = [
  { zone: 'row', name: 'Front, in a row' }, { zone: 'newrow', name: 'Front, new row' }, { zone: 'banner', name: 'Banner on the front' }, { zone: 'button', name: 'Button on the front' },
  { zone: 'above', name: 'Above the code' }, { zone: 'below', name: 'Below the code' }, { zone: 'images', name: 'Inside the pass' }, { zone: 'text', name: 'Inside the pass' }, { zone: 'links', name: 'Links inside the pass' },
]
export const spotIn = (l: Layout, b: Block, zone: Zone): Spot | null => {
  const s: Spot = zone === 'row' ? { zone, row: l.rows.findIndex((_, row) => fits(l, b, { zone, row, at: 9 })), at: 9 } : { zone, at: zone === 'newrow' ? l.rows.length : zone === 'banner' || zone === 'button' ? 0 : l[zone].length }
  return fits(l, b, s) ? s : null
}

// ---------------------------------------------------------------- starting points
type Parts = Pick<Layout, 'rows' | 'text' | 'links' | 'button' | 'above' | 'below'>
const parts = (p: Partial<Parts>): Parts => ({ rows: [], text: [], links: [], button: null, above: [], below: [], ...p })
export const STARTERS: { name: string; about: string; make: () => Parts }[] = [
  { name: 'Points card', about: 'Balance, level and what is next', make: () => parts({ rows: [[text('points', ''), text('level', '')], [text('name', 'Name'), text('to_next', 'To next level')]], text: [text('text', 'How it works', 'You earn points every time you visit. Show the code at checkout.')] }) },
  { name: 'Membership', about: 'Name, level and joining year', make: () => parts({ rows: [[text('name', 'Member')], [text('level', ''), text('since', 'Member since')]], text: [text('text', 'Your benefits', 'List what members get here.')] }) },
  { name: 'Status update', about: 'For applications, deals and orders', make: () => parts({ rows: [[text('name', 'Name'), text('text', 'Your rep', 'Add a name')], [text('text', 'Status', 'In review')]], text: [text('text', 'What happens next', 'We will send an update to this pass at every step.')], links: [link('phone', 'Call us'), link('email', 'Email us')] }) },
  { name: 'VIP', about: 'Minimal front with a greeting', make: () => parts({ rows: [[text('name', 'VIP guest')]], above: [text('text', '', 'Welcome back, {first_name}')] }) },
  { name: 'Offer', about: 'One deal and a button', make: () => parts({ rows: [[text('text', 'Your offer', '20% off')], [text('text', 'Valid until', 'Dec 31'), text('name', 'For')]], button: link('web', 'Shop now'), text: [text('text', 'Terms', 'One use per customer.')] }) },
  { name: 'Blank', about: 'Start from nothing', make: () => parts({}) },
]
