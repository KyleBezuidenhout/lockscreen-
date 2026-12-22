import { useEffect, useRef, useState } from 'react'
import { ImagePlus, Plus, Smartphone, Trash2 } from 'lucide-react'
import { api, assetUrl, type Design, type Studio as StudioData } from '../api'
import PassPreview from '../PassPreview'
import { CopyButton, Dialog, ErrorNote, errorText, Field, Switch, Tag } from '../ui'

const COLORS = ['#14213d', '#1f4d3f', '#6b2737', '#3d348b', '#b3541e', '#26282d', '#f3ead9', '#dbe7f3']
const STARTERS: { name: string; patch: Partial<Design> }[] = [
  { name: 'Points', patch: { show_balance: true, show_tier: true, show_member_name: true, show_member_since: false } },
  { name: 'Membership', patch: { show_balance: false, show_tier: true, show_member_name: true, show_member_since: true } },
  { name: 'Simple', patch: { show_balance: false, show_tier: false, show_member_name: true, show_member_since: false } },
]
type Level = { name: string; min: number }
const toLevels = (d: Design): Level[] => Object.entries(d.tier_thresholds).map(([name, min]) => ({ name, min })).sort((a, b) => a.min - b.min)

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

function ImagePick({ label, hint, kind, value, onChange, onError }: { label: string; hint: string; kind: 'logo' | 'hero'; value: string | null; onChange: (v: string | null) => void; onError: (m: string) => void }) {
  const [busy, setBusy] = useState(false)
  const pick = async (file?: File) => { if (!file) return; setBusy(true); onError(''); try { onChange((await api.upload(kind, file)).name) } catch (e) { onError(errorText(e)) } finally { setBusy(false) } }
  const src = assetUrl(value)
  return <div className="image-pick"><label className={`drop ${kind}`}>{src ? <img src={src} alt="" /> : <ImagePlus size={20} />}<input type="file" accept="image/png,image/jpeg,image/webp" className="sr" aria-label={`Upload ${label.toLowerCase()}`} onChange={(e) => { pick(e.target.files?.[0]); e.target.value = '' }} /></label>
    <div><b>{label}</b><small>{busy ? 'Uploading...' : hint}</small>{value && <button type="button" className="text-btn" onClick={() => onChange(null)}>Remove</button>}</div></div>
}

export default function Studio({ onPublished }: { onPublished: () => Promise<void> }) {
  const [data, setData] = useState<StudioData | null>(null)
  const [d, setD] = useState<Design | null>(null)
  const [levels, setLevels] = useState<Level[]>([])
  const [swatches, setSwatches] = useState<string[]>([])
  const [error, setError] = useState(''), [saveError, setSaveError] = useState('')
  const [saving, setSaving] = useState(false), [publishing, setPublishing] = useState(false)
  const [phone, setPhone] = useState<{ url: string; qr: string } | null>(null)
  const pending = useRef<Design | null>(null), timer = useRef<ReturnType<typeof setTimeout>>(undefined), chain = useRef<Promise<boolean>>(Promise.resolve(true))

  // Uploads finish later than typing, so edits build on this and not on the render they started in.
  const latest = useRef<Design | null>(null)

  const adopt = (s: StudioData) => { latest.current = s.design; setData(s); setD(s.design); setLevels(toLevels(s.design)) }
  useEffect(() => { api.studio().then(adopt).catch((e) => setError(errorText(e))) }, [])
  useEffect(() => { let live = true; const url = assetUrl(d?.logo_asset ?? null); if (!url) { setSwatches([]); return } logoColors(url).then((c) => { if (live) setSwatches(c) }).catch(() => { if (live) setSwatches([]) }); return () => { live = false } }, [d?.logo_asset])

  /** Saves run one after another, so an older edit can never overwrite a newer one. */
  const flush = () => {
    clearTimeout(timer.current)
    chain.current = chain.current.then(async (ok) => {
      const next = pending.current; if (!next) return ok
      pending.current = null; setSaving(true)
      try { setData(await api.saveDraft(next)); setSaveError(''); return true } catch (e) { setSaveError(errorText(e)); return false } finally { setSaving(false) }
    })
    return chain.current
  }
  const flushRef = useRef(flush); flushRef.current = flush
  useEffect(() => () => { void flushRef.current() }, [])
  const change = (patch: Partial<Design>) => {
    if (!latest.current) return
    const next = { ...latest.current, ...patch }
    latest.current = next; setD(next); pending.current = next; clearTimeout(timer.current); timer.current = setTimeout(() => void flushRef.current(), 700)
  }
  const changeLevels = (next: Level[]) => { setLevels(next); change({ tier_thresholds: Object.fromEntries(next.map((l) => [l.name, l.min])) }) }

  if (!d || !data) return <main className="center"><ErrorNote>{error}</ErrorNote></main>
  const publish = async () => {
    setPublishing(true); setError('')
    try { if (await flush()) { adopt(await api.publish()); await onPublished() } } catch (e) { setError(errorText(e)) } finally { setPublishing(false) }
  }
  const discard = async () => { clearTimeout(timer.current); pending.current = null; setSaveError(''); try { await chain.current; adopt(await api.discardDraft()) } catch (e) { setError(errorText(e)) } }
  const openPhone = async () => { setError(''); try { setPhone(await api.testPass()) } catch (e) { setError(errorText(e)) } }
  const dirty = data.has_draft || !!pending.current || !!saveError
  const needsPublish = dirty || !data.published_at || (data.google.available && !data.google.live)
  const shown = [d.show_balance, d.show_tier, d.show_member_name, d.show_member_since].filter(Boolean).length + d.custom_fields.length

  return <main className="studio">
    <section className="controls" aria-label="Design controls">
      <h2>Start from</h2>
      <div className="segments">{STARTERS.map((s) => <button key={s.name} type="button" className="btn" aria-pressed={Object.entries(s.patch).every(([k, v]) => d[k as keyof Design] === v)} onClick={() => change(s.patch)}>{s.name}</button>)}</div>

      <h2>Brand</h2>
      <Field label="Brand name" hint={d.brand_name.length > 20 ? 'Small phones may cut this off after 20 characters.' : undefined}><input maxLength={100} value={d.brand_name} onChange={(e) => change({ brand_name: e.target.value })} /></Field>
      <Field label="Pass title" hint={d.program_name.length > 20 ? 'Small phones may cut this off after 20 characters.' : undefined}><input maxLength={100} value={d.program_name} onChange={(e) => change({ program_name: e.target.value })} /></Field>
      <ImagePick label="Logo" kind="logo" hint="Square works best. Google crops it to a circle." value={d.logo_asset} onChange={(v) => change({ logo_asset: v })} onError={setError} />
      <ImagePick label="Banner" kind="hero" hint="Optional. Sits under the code, about 1032 x 812." value={d.hero_asset} onChange={(v) => change({ hero_asset: v })} onError={setError} />

      <h2>Color</h2>
      <div className="swatches">{[...new Set([...swatches, ...COLORS])].map((c) => <button key={c} type="button" style={{ background: c }} aria-label={`Use ${c}`} aria-pressed={d.background_color === c} onClick={() => change({ background_color: c })} />)}<label className="custom-color" title="Pick any color"><input type="color" aria-label="Pick any color" value={d.background_color} onChange={(e) => change({ background_color: e.target.value })} /></label></div>
      <small className="muted">Google sets the text to black or white so it stays readable.</small>

      <h2>What it shows</h2>
      <Switch label="Points balance" checked={d.show_balance} onChange={(v) => change({ show_balance: v })} />
      {d.show_balance && <Field label="Balance label"><input maxLength={40} value={d.balance_label} onChange={(e) => change({ balance_label: e.target.value })} /></Field>}
      <Switch label="Level" checked={d.show_tier} onChange={(v) => change({ show_tier: v })} />
      {d.show_tier && <div className="levels"><Field label="Level label"><input maxLength={40} value={d.tier_label} onChange={(e) => change({ tier_label: e.target.value })} /></Field>
        {levels.map((l, i) => <div className="pair" key={i}><input aria-label={`Level ${i + 1} name`} maxLength={40} value={l.name} onChange={(e) => changeLevels(levels.map((x, j) => (j === i ? { ...x, name: e.target.value } : x)))} /><input aria-label={`Points needed for ${l.name}`} type="number" min={0} disabled={i === 0} value={l.min} onChange={(e) => changeLevels(levels.map((x, j) => (j === i ? { ...x, min: Math.max(0, Math.trunc(Number(e.target.value))) } : x)))} /><button type="button" className="icon-btn" aria-label={`Remove ${l.name}`} disabled={i === 0} onClick={() => changeLevels(levels.filter((_, j) => j !== i))}><Trash2 size={16} /></button></div>)}
        {levels.length < 8 && <button type="button" className="text-btn" onClick={() => changeLevels([...levels, { name: `Level ${levels.length + 1}`, min: (levels.at(-1)?.min ?? 0) + 500 }])}><Plus size={14} />Add level</button>}</div>}
      <Switch label="Customer name" checked={d.show_member_name} onChange={(v) => change({ show_member_name: v })} />
      <Switch label="Member since" checked={d.show_member_since} onChange={(v) => change({ show_member_since: v })} />
      {d.custom_fields.map((f, i) => <div className="pair custom" key={i}><input aria-label="Field label" placeholder="Label" maxLength={30} value={f.label} onChange={(e) => change({ custom_fields: d.custom_fields.map((x, j) => (j === i ? { ...x, label: e.target.value } : x)) })} /><input aria-label="Field text" placeholder="Text" maxLength={60} value={f.value} onChange={(e) => change({ custom_fields: d.custom_fields.map((x, j) => (j === i ? { ...x, value: e.target.value } : x)) })} /><button type="button" className="icon-btn" aria-label="Remove field" onClick={() => change({ custom_fields: d.custom_fields.filter((_, j) => j !== i) })}><Trash2 size={16} /></button></div>)}
      {d.custom_fields.length < 3 && <button type="button" className="text-btn" onClick={() => change({ custom_fields: [...d.custom_fields, { label: 'Support', value: 'Text' }] })}><Plus size={14} />Add your own field</button>}
      {shown > 6 && <p className="error">Only the first 6 fit on the front. The rest show when the pass is opened.</p>}
    </section>

    <section className="stage" aria-label="Preview">
      <div className="stage-bar">
        <span role="status">{publishing ? 'Publishing...' : saving ? 'Saving...' : saveError ? <Tag tone="bad">Not saved</Tag> : dirty ? <Tag tone="warn">Draft saved, not published</Tag> : !data.published_at ? <Tag>Not published</Tag> : data.google.live ? <Tag tone="good">Live on Google</Tag> : <Tag tone="warn">Not on Google yet</Tag>}</span>
        <span className="actions">{data.has_draft && <button className="btn quiet" onClick={discard}>Discard changes</button>}<button className="btn" onClick={openPhone} disabled={!data.published_at || !data.google.live} title={data.google.live ? undefined : 'Publish first'}><Smartphone size={16} />Test on my phone</button><button className="btn primary" onClick={publish} disabled={publishing || !needsPublish}>Publish</button></span>
      </div>
      <ErrorNote>{saveError || error}</ErrorNote>
      {data.google.error && <ErrorNote>Google did not accept this design: {data.google.error}. Fix it and publish again.</ErrorNote>}
      {!data.google.available && <ErrorNote>Google Wallet is not connected on this server.</ErrorNote>}
      <PassPreview design={d} />
      <p className="muted">Sample customer. Spacing and fonts vary slightly by phone.{!data.apple.available && ' Apple Wallet is coming later.'}</p>
    </section>

    {phone && <Dialog title="Test on your phone" onClose={() => setPhone(null)}><p>Scan this with an Android phone, then tap <b>Add to Google Wallet</b>. The pass is real and only yours.</p><div className="qr" dangerouslySetInnerHTML={{ __html: phone.qr }} /><div className="actions"><CopyButton text={phone.url} /></div></Dialog>}
  </main>
}
