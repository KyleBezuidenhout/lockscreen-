import { useEffect, useState } from 'react'
import { Check } from 'lucide-react'
import { Badge, Button, PageHeading, type Notify } from '../components'
import { api, assetUrl, type Status, type Template } from '../api'
import '../slice.css'

type Editable = Omit<Template, 'logo_asset' | 'icon_asset' | 'version' | 'updated_at'>

// Saved pass configuration: one definition that feeds both the Apple and Google renderers.
export default function PassDesigner({ setColor, notify }: { setColor: (color: string) => void; notify: Notify }) {
  const [form, setForm] = useState<Editable | null>(null)
  const [saved, setSaved] = useState<Template | null>(null)
  const [status, setStatus] = useState<Status | null>(null)
  const [error, setError] = useState('')
  const [busy, setBusy] = useState(false)
  const [tiers, setTiers] = useState('')

  const load = (t: Template) => {
    const { logo_asset: _l, icon_asset: _i, version: _v, updated_at: _u, ...rest } = t
    setSaved(t); setForm(rest); setColor(t.background_color)
    setTiers(Object.entries(t.tier_thresholds).map(([k, v]) => `${k}=${v}`).join(', '))
  }
  useEffect(() => {
    Promise.all([api.template(), api.status()]).then(([t, s]) => { load(t); setStatus(s) }).catch((e: Error) => setError(`Backend unreachable: ${e.message}`))
  }, [])

  const set = <K extends keyof Editable>(k: K, v: Editable[K]) => setForm((f) => f && { ...f, [k]: v })
  const save = async () => {
    if (!form) return
    setBusy(true); setError('')
    try {
      const tier_thresholds = Object.fromEntries(tiers.split(',').map((p) => p.split('=').map((x) => x.trim())).filter(([k, v]) => k && v !== undefined).map(([k, v]) => [k, Number(v)]))
      load(await api.saveTemplate({ ...form, tier_thresholds }))
      notify('Pass template saved. Push an update to apply it to installed passes.')
    } catch (e) { setError((e as Error).message) } finally { setBusy(false) }
  }
  const upload = async (kind: 'logo' | 'icon', file?: File) => {
    if (!file) return
    try { load(await api.uploadAsset(kind, file)); notify(`${kind} uploaded.`) } catch (e) { setError((e as Error).message) }
  }

  if (!form) return <><PageHeading title="Wallet pass" description="Saved pass template for Apple and Google Wallet." /><div className="slice"><p className="error">{error || 'Loading…'}</p></div></>
  const dirty = saved && JSON.stringify(form) !== JSON.stringify((({ logo_asset: _l, icon_asset: _i, version: _v, updated_at: _u, ...r }) => r)(saved))
  return <>
    <PageHeading eyebrow="Internal test slice" title="Wallet pass" description="One saved pass definition. Both the Apple and Google passes are rendered from it."><Button icon={<Check size={17} />} onClick={save} disabled={busy}>{busy ? 'Saving…' : 'Save template'}</Button></PageHeading>
    <div className="slice">
      {error && <p className="error">{error}</p>}
      {status && <div className="card"><h2>Platform readiness</h2><div className="row">
        <Badge tone={status.google_configured ? 'green' : 'red'}>Google Wallet {status.google_configured ? 'configured' : 'not configured'}</Badge>
        <Badge tone={status.apple_configured ? 'green' : 'red'}>Apple Wallet {status.apple_configured ? 'configured' : 'not configured'}</Badge>
        <Badge tone={status.public_base_url_https ? 'green' : 'orange'}>Public URL: {status.public_base_url ?? 'not set'}</Badge>
        <Badge tone={status.app_secret_set ? 'green' : 'red'}>APP_SECRET_KEY {status.app_secret_set ? 'set' : 'missing'}</Badge>
      </div></div>}
      <div className="grid2">
        <div className="card">
          <h2>Brand</h2>
          <div className="row"><label>Brand name<input value={form.brand_name} onChange={(e) => set('brand_name', e.target.value)} /></label><label>Program name<input value={form.program_name} onChange={(e) => set('program_name', e.target.value)} /></label></div>
          <label>Description (accessibility text)<input value={form.description} onChange={(e) => set('description', e.target.value)} /></label>
          <div className="row">
            <label>Background<input type="color" value={form.background_color} onChange={(e) => { set('background_color', e.target.value); setColor(e.target.value) }} /></label>
            <label>Text<input type="color" value={form.foreground_color} onChange={(e) => set('foreground_color', e.target.value)} /></label>
            <label>Labels<input type="color" value={form.label_color} onChange={(e) => set('label_color', e.target.value)} /></label>
          </div>
          <div className="row">
            <label>Logo (PNG/JPG)<input type="file" accept="image/png,image/jpeg" onChange={(e) => upload('logo', e.target.files?.[0])} /></label>
            <label>Icon (square)<input type="file" accept="image/png,image/jpeg" onChange={(e) => upload('icon', e.target.files?.[0])} /></label>
          </div>
          <p className="muted">Assets are stored on local disk. Uploading saves immediately. Without uploads, initials are generated.</p>
          <h2>Member fields</h2>
          <div className="row"><label>Balance label<input value={form.balance_label} onChange={(e) => set('balance_label', e.target.value)} /></label><label>Tier label<input value={form.tier_label} onChange={(e) => set('tier_label', e.target.value)} /></label></div>
          <label>Tiers by lifetime points (name=minimum, …)<input value={tiers} onChange={(e) => setTiers(e.target.value)} /></label>
          <label style={{ display: 'flex', gap: 8, alignItems: 'center' }}><input type="checkbox" checked={form.show_member_name} onChange={(e) => set('show_member_name', e.target.checked)} />Show member name</label>
          <label style={{ display: 'flex', gap: 8, alignItems: 'center' }}><input type="checkbox" checked={form.show_member_since} onChange={(e) => set('show_member_since', e.target.checked)} />Show "member since"</label>
        </div>
        <div className="card">
          <h2>Preview {dirty && <Badge tone="orange">Unsaved</Badge>} {saved && <span className="muted">template v{saved.version}</span>}</h2>
          <div className="preview-card" style={{ background: form.background_color, color: form.foreground_color }}>
            <div className="row" style={{ alignItems: 'center' }}><img src={`${assetUrl('/api/pass-template/preview/logo.png')}?v=${saved?.version}`} alt="" height={32} /><strong>{form.brand_name}</strong></div>
            <span style={{ color: form.label_color, fontSize: 12 }}>{form.balance_label.toUpperCase()}</span>
            <span className="big">1,240</span>
            <div className="row">{form.show_member_name && <span><span style={{ color: form.label_color, fontSize: 11 }}>MEMBER</span><br />Test Customer</span>}<span><span style={{ color: form.label_color, fontSize: 11 }}>{form.tier_label.toUpperCase()}</span><br />Silver</span>{form.show_member_since && <span><span style={{ color: form.label_color, fontSize: 11 }}>MEMBER SINCE</span><br />2026</span>}</div>
          </div>
          <p className="muted">Approximate preview. The real render comes from the backend: Apple storeCard (primary = balance, secondary = member + tier) and a Google loyalty object (points balance + tier module).</p>
        </div>
      </div>
    </div>
  </>
}
