import { useEffect, useState } from 'react'
import { ArrowLeft, ArrowRight, Copy, ImagePlus, Plus, Trash2 } from 'lucide-react'
import { api, assetUrl, type Block, type Design, type ImageBlock, type Layout, type LinkBlock, type TextBlock } from '../api'
import { fits, isImage, isLink, KIND_NAME, locate, nudge, place, PLACES, remove, spotIn, TAGS, update, type Zone } from '../design'
import { errorText, Field, Switch } from '../ui'

const COLORS = ['#14213d', '#1f4d3f', '#6b2737', '#3d348b', '#b3541e', '#26282d', '#f3ead9', '#dbe7f3']
type Level = { name: string; min: number }
export type Change = (patch: Partial<Design> | ((d: Design) => Partial<Design>), group?: string) => void
type Props = { d: Design; selected: string; change: Change; select: (id: string) => void; onError: (m: string) => void }

/** The strongest colors in the logo, offered as background choices. */
async function logoColors(url: string): Promise<string[]> {
  const img = new Image(); img.src = url; await img.decode()
  const c = document.createElement('canvas'); c.width = c.height = 48
  const g = c.getContext('2d', { willReadFrequently: true })!; g.drawImage(img, 0, 0, 48, 48)
  const { data } = g.getImageData(0, 0, 48, 48), bins = new Map<string, number[]>()
  for (let i = 0; i < data.length; i += 4) {
    if (data[i + 3] < 200) continue
    const rgb = [data[i], data[i + 1], data[i + 2]], key = rgb.map((v) => v >> 5).join()
    const b = bins.get(key) ?? [0, 0, 0, 0]; rgb.forEach((v, k) => { b[k] += v }); b[3]++; bins.set(key, b)
  }
  return [...bins.values()].filter((b) => b[3] > 20).sort((a, b) => b[3] - a[3]).slice(0, 4)
    .map((b) => `#${[0, 1, 2].map((k) => Math.round(b[k] / b[3]).toString(16).padStart(2, '0')).join('')}`)
}

export function ImagePick({ label, hint, kind, value, onChange, onError }: { label: string; hint: string; kind: 'logo' | 'wide' | 'image'; value: string | null; onChange: (v: string | null) => void; onError: (m: string) => void }) {
  const [busy, setBusy] = useState(false), [over, setOver] = useState(false)
  const pick = async (file?: File) => { if (!file) return; setBusy(true); onError(''); try { onChange((await api.upload(kind, file)).name) } catch (e) { onError(errorText(e)) } finally { setBusy(false) } }
  const src = assetUrl(value)
  return <div className="image-pick"><label className={`drop ${kind}`} data-over={over || undefined} onDragOver={(e) => { e.preventDefault(); setOver(true) }} onDragLeave={() => setOver(false)} onDrop={(e) => { e.preventDefault(); setOver(false); pick(e.dataTransfer.files[0]) }}>{src ? <img src={src} alt="" /> : <ImagePlus size={20} />}<input type="file" accept="image/png,image/jpeg,image/webp" className="sr" aria-label={`Upload ${label.toLowerCase()}`} onChange={(e) => { pick(e.target.files?.[0]); e.target.value = '' }} /></label>
    <div><b>{label}</b><small>{busy ? 'Uploading...' : hint}</small>{value && <button type="button" className="text-btn" onClick={() => onChange(null)}>Remove</button>}</div></div>
}

function Slider({ label, value, min, max, show, onChange }: { label: string; value: number; min: number; max: number; show?: string; onChange: (v: number) => void }) {
  return <label className="slider"><span>{label}<output>{show ?? value}</output></span><input type="range" min={min} max={max} value={value} onChange={(e) => onChange(Number(e.target.value))} /></label>
}
function Choice<T extends string>({ label, value, options, onChange }: { label: string; value: T; options: [T, string][]; onChange: (v: T) => void }) {
  return <div className="field" role="group" aria-label={label}><span>{label}</span><div className="choice">{options.map(([v, name]) => <button key={v} type="button" aria-pressed={v === value} onClick={() => onChange(v)}>{name}</button>)}</div></div>
}
function Tags({ onPick }: { onPick: (tag: string) => void }) {
  return <div className="tags"><small>Fill in for each customer:</small>{TAGS.map(([k, name]) => <button key={k} type="button" onClick={() => onPick(`{${k}}`)}>{name}</button>)}</div>
}
function Swatches({ value, extra = [], onChange }: { value: string; extra?: string[]; onChange: (c: string) => void }) {
  return <div className="swatches">{[...new Set([...extra, ...COLORS])].map((c) => <button key={c} type="button" style={{ background: c }} aria-label={`Use ${c}`} aria-pressed={value === c} onClick={() => onChange(c)} />)}<label className="custom-color" title="Pick any color"><input type="color" aria-label="Pick any color" value={value} onChange={(e) => onChange(e.target.value)} /></label></div>
}

function Levels({ d, change }: { d: Design; change: Change }) {
  const sorted = () => Object.entries(d.tier_thresholds).map(([name, min]) => ({ name, min })).sort((a, b) => a.min - b.min)
  const [levels, setLevels] = useState<Level[]>(sorted)
  const key = JSON.stringify(d.tier_thresholds)
  // Typing two equal names for a moment would drop one, so the rows live here and follow outside changes.
  useEffect(() => { setLevels((now) => (JSON.stringify(Object.fromEntries(now.map((l) => [l.name, l.min]))) === key ? now : sorted())) }, [key]) // eslint-disable-line
  const save = (next: Level[]) => { setLevels(next); if (new Set(next.map((l) => l.name)).size === next.length) change({ tier_thresholds: Object.fromEntries(next.map((l) => [l.name, l.min])) }, 'levels') }
  return <div className="levels"><h3>Levels and the points they need</h3>
    {levels.map((l, i) => <div className="pair" key={i}><input aria-label={`Level ${i + 1} name`} maxLength={40} value={l.name} onChange={(e) => save(levels.map((x, j) => (j === i ? { ...x, name: e.target.value } : x)))} /><input aria-label={`Points needed for ${l.name}`} type="number" min={0} disabled={i === 0} value={l.min} onChange={(e) => save(levels.map((x, j) => (j === i ? { ...x, min: Math.max(0, Math.trunc(Number(e.target.value))) } : x)))} /><button type="button" className="icon-btn" aria-label={`Remove ${l.name}`} disabled={i === 0} onClick={() => save(levels.filter((_, j) => j !== i))}><Trash2 size={16} /></button></div>)}
    {levels.length < 8 && <button type="button" className="text-btn" onClick={() => save([...levels, { name: `Level ${levels.length + 1}`, min: (levels.at(-1)?.min ?? 0) + 500 }])}><Plus size={14} />Add level</button>}</div>
}

function PassSettings({ d, change, onError }: Props) {
  const [swatches, setSwatches] = useState<string[]>([])
  const l = d.layout, lay = (patch: Partial<Layout>, group?: string) => change((x) => ({ layout: { ...x.layout, ...patch } }), group)
  useEffect(() => { let live = true; const url = assetUrl(d.logo_asset); if (!url) { setSwatches([]); return } logoColors(url).then((c) => { if (live) setSwatches(c) }).catch(() => { if (live) setSwatches([]) }); return () => { live = false } }, [d.logo_asset])
  return <>
    <h2>Pass</h2>
    <Field label="Brand name"><input maxLength={100} value={d.brand_name} onChange={(e) => change({ brand_name: e.target.value }, 'brand')} /></Field>
    <Field label="Pass title"><input maxLength={100} value={d.program_name} onChange={(e) => change({ program_name: e.target.value }, 'title')} /></Field>
    <h3>Background</h3>
    <Swatches value={d.background_color} extra={swatches} onChange={(c) => change({ background_color: c }, 'color')} />
    <small>Google sets the text to black or white so it stays readable.</small>
    <h3>Logo</h3>
    <Choice label="Shape" value={l.logo_style} options={[['round', 'Round'], ['wide', 'Wide']]} onChange={(v) => lay({ logo_style: v })} />
    {l.logo_style === 'round' ? <>
      <ImagePick label="Logo" kind="logo" hint="Square works best, 660 x 660 or larger." value={d.logo_asset} onChange={(v) => change({ logo_asset: v })} onError={onError} />
      {d.logo_asset && <Slider label="Size in the circle" min={40} max={100} value={l.logo_scale} show={`${l.logo_scale}%`} onChange={(v) => lay({ logo_scale: v }, 'logo_scale')} />}
      <div className="inline-color"><span>Color behind it</span><input type="color" aria-label="Color behind the logo" value={l.logo_color ?? d.background_color} onChange={(e) => lay({ logo_color: e.target.value }, 'logo_color')} />{l.logo_color && <button type="button" className="text-btn" onClick={() => lay({ logo_color: null })}>Match the pass</button>}</div>
    </> : <><ImagePick label="Wide logo" kind="wide" hint="Transparent PNG, 1280 x 400." value={l.wide_logo} onChange={(v) => lay({ wide_logo: v })} onError={onError} /><small>It replaces the round logo and brand name on phones.</small></>}
    <h3>Inside the pass</h3>
    <Switch label="Show your website link" checked={l.show_website} onChange={(v) => lay({ show_website: v })} />
  </>
}

function CodeSettings({ d, change }: Props) {
  const c = d.layout.code, set = (patch: Partial<typeof c>, group?: string) => change((x) => ({ layout: { ...x.layout, code: { ...x.layout.code, ...patch } } }), group)
  return <>
    <h2>Code</h2>
    <Choice label="Type" value={c.type} options={[['QR_CODE', 'QR'], ['AZTEC', 'Aztec'], ['PDF_417', 'PDF417'], ['NONE', 'Off']]} onChange={(v) => set({ type: v })} />
    {c.type !== 'NONE' && <>
      <Field label="Text under the code"><input maxLength={60} value={c.caption} onChange={(e) => set({ caption: e.target.value }, 'caption')} /></Field>
      <Tags onPick={(t) => set({ caption: `${c.caption} ${t}`.trim().slice(0, 60) })} />
      <Field label="What it scans as" hint="Leave empty to use each customer's own member code."><input maxLength={300} placeholder="Member code" value={c.content} onChange={(e) => set({ content: e.target.value }, 'content')} /></Field>
    </>}
  </>
}

function TextSettings({ b, d, change, set, bare }: { b: TextBlock; d: Design; change: Change; set: (p: Partial<Block>, group?: string) => void; bare: boolean }) {
  const shared = b.type === 'points' ? 'balance_label' : b.type === 'level' ? 'tier_label' : null
  return <>
    {!bare && <Field label="Label" hint={shared ? 'Used everywhere this appears.' : undefined}><input maxLength={shared ? 40 : 60} value={shared ? d[shared] : b.label} onChange={(e) => (shared ? change({ [shared]: e.target.value }, shared) : set({ label: e.target.value }, 'label'))} /></Field>}
    {b.type === 'text' ? <><Field label="Text"><textarea rows={b.value.length > 60 ? 5 : 2} maxLength={500} value={b.value} onChange={(e) => set({ value: e.target.value }, 'value')} /></Field><Tags onPick={(t) => set({ value: `${b.value} ${t}`.trim() })} /></> : <small>Filled in for each customer.</small>}
    {(b.type === 'level' || b.type === 'to_next') && <Levels d={d} change={change} />}
  </>
}

const SIZES: [string, number][] = [['Slim', 0.33], ['Medium', 0.56], ['Tall', 0.787], ['Square', 1]]
function ImageSettings({ b, zone, set, onError }: { b: ImageBlock; zone: Zone; set: (p: Partial<Block>, group?: string) => void; onError: (m: string) => void }) {
  const strip = zone === 'above' || zone === 'below', w = zone === 'images' ? 1860 : 1032
  return <>
    <ImagePick label="Image" kind="image" hint={strip ? 'A slim strip, 80 pixels tall.' : `Best at ${w} pixels wide.`} value={b.asset} onChange={(v) => set({ asset: v })} onError={onError} />
    {strip ? <Slider label="Width" min={80} max={1600} value={Math.round(80 / b.ratio)} show={`${Math.round(80 / b.ratio)} x 80`} onChange={(v) => set({ ratio: 80 / v }, 'ratio')} />
      : <><Choice label="Size" value={SIZES.find(([, r]) => r === b.ratio)?.[0] ?? ''} options={SIZES.map(([n]) => [n, n])} onChange={(n) => set({ ratio: SIZES.find(([x]) => x === n)![1] })} />
        <Slider label="Height" min={15} max={150} value={Math.round(b.ratio * 100)} show={`${w} x ${Math.round(w * b.ratio)}`} onChange={(v) => set({ ratio: v / 100 }, 'ratio')} /></>}
    <Choice label="Fit" value={b.fit} options={[['cover', 'Fill the space'], ['contain', 'Show it all']]} onChange={(v) => set({ fit: v })} />
    {b.fit === 'cover' && b.asset && <><Slider label="Zoom" min={100} max={400} value={b.zoom} show={`${b.zoom}%`} onChange={(v) => set({ zoom: v }, 'zoom')} /><Slider label="Left to right" min={0} max={100} value={b.x} show={`${b.x}%`} onChange={(v) => set({ x: v }, 'x')} /><Slider label="Top to bottom" min={0} max={100} value={b.y} show={`${b.y}%`} onChange={(v) => set({ y: v }, 'y')} /></>}
    <Field label="Description" hint="Read aloud for people who cannot see it."><input maxLength={120} value={b.alt} onChange={(e) => set({ alt: e.target.value }, 'alt')} /></Field>
  </>
}

const LINK_HINT = { web: 'example.com/offers', phone: '+1 555 010 2030', email: 'hello@example.com', map: '1 Main St, New York' }
function LinkSettings({ b, button, set }: { b: LinkBlock; button: boolean; set: (p: Partial<Block>, group?: string) => void }) {
  return <>
    <Choice label="Opens" value={b.kind} options={[['web', 'Website'], ['phone', 'Phone'], ['email', 'Email'], ['map', 'Map']]} onChange={(v) => set({ kind: v })} />
    <Field label={button ? 'Button text' : 'Link text'}><input maxLength={button ? 30 : 60} value={b.label} onChange={(e) => set({ label: e.target.value }, 'label')} /></Field>
    <Field label={{ web: 'Web address', phone: 'Phone number', email: 'Email address', map: 'Street address' }[b.kind]}><input maxLength={500} placeholder={LINK_HINT[b.kind]} value={b.value} onChange={(e) => set({ value: e.target.value }, 'value')} /></Field>
  </>
}

export default function Inspector(p: Props) {
  const { d, selected, change, select, onError } = p, l = d.layout, found = locate(l, selected)
  if (selected === 'code') return <CodeSettings {...p} />
  if (!found) return <PassSettings {...p} />
  const { block: b, spot } = found
  const lay = (f: (x: Layout) => Layout, group?: string) => change((x) => ({ layout: f(x.layout) }), group)
  const set = (patch: Partial<Block>, group?: string) => lay((x) => update(x, b.id, patch), group && `${b.id}.${group}`)
  const places = PLACES.filter(({ zone }) => zone === spot.zone || spotIn(l, b, zone))
  const beside = spot.zone === 'above' || spot.zone === 'below'
  const copy = () => { const twin = { ...b, id: `b${Math.random().toString(36).slice(2, 10)}` } as Block; const to = [{ ...spot, at: spot.at + 1 }, spotIn(l, twin, 'newrow'), spotIn(l, twin, isImage(b) ? 'images' : isLink(b) ? 'links' : 'text')].find((s) => s && fits(l, twin, s)); if (to) { lay((x) => place(x, twin, to)); select(twin.id) } else onError('There is no room for a copy.') }
  return <>
    <div className="inspector-head"><h2>{spot.zone === 'button' ? 'Button' : KIND_NAME[b.type]}</h2><span><button type="button" className="icon-btn" aria-label="Move earlier" title="Move earlier" onClick={() => lay((x) => nudge(x, b.id, -1))}><ArrowLeft size={16} /></button><button type="button" className="icon-btn" aria-label="Move later" title="Move later" onClick={() => lay((x) => nudge(x, b.id, 1))}><ArrowRight size={16} /></button><button type="button" className="icon-btn" aria-label="Duplicate" title="Duplicate" onClick={copy}><Copy size={16} /></button><button type="button" className="icon-btn" aria-label="Delete block" title="Delete" onClick={() => { lay((x) => remove(x, b.id)); select('pass') }}><Trash2 size={16} /></button></span></div>
    {isImage(b) ? <ImageSettings key={b.id} b={b} zone={spot.zone} set={set} onError={onError} /> : isLink(b) ? <LinkSettings b={b} button={spot.zone === 'button'} set={set} /> : <TextSettings key={b.id} b={b} d={d} change={change} set={set} bare={beside} />}
    {places.length > 1 && <Field label="Where it sits"><select value={spot.zone} onChange={(e) => { const s = spotIn(l, b, e.target.value as Zone); if (s) lay((x) => place(x, b, s)) }}>{places.map(({ zone, name }) => <option key={zone} value={zone}>{name}</option>)}</select></Field>}
    <button type="button" className="text-btn" onClick={() => select('pass')}><ArrowLeft size={14} />Pass settings</button>
  </>
}
