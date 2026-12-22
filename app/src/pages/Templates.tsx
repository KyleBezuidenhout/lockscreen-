import { useEffect, useState } from 'react'
import { Trash2 } from 'lucide-react'
import { api, type Design, type Studio, type Template } from '../api'
import { STARTERS } from '../design'
import PassPreview from '../PassPreview'
import { Dialog, ErrorNote, errorText, Tag } from '../ui'

export const Thumb = ({ design }: { design: Design }) => <div className="thumb" aria-hidden="true"><div><PassPreview design={design} /></div></div>

/** Saves whatever is on screen, so it asks the studio to finish saving first. */
export function SaveTemplate({ design, admin, onClose, onSaved }: { design: Design; admin: boolean; onClose: () => void; onSaved: (t: Template[]) => void }) {
  const [name, setName] = useState(''), [shared, setShared] = useState(false), [exists, setExists] = useState(false), [error, setError] = useState(''), [busy, setBusy] = useState(false)
  const save = async (replace: boolean) => {
    setBusy(true); setError('')
    try { onSaved(await api.saveTemplate({ name, design, shared, replace })) } catch (e) { const m = errorText(e); setExists(m.startsWith('You already have')); setError(m) } finally { setBusy(false) }
  }
  return <Dialog title="Save as template" onClose={onClose}><form onSubmit={(e) => { e.preventDefault(); save(false) }}>
    <label className="field"><span>Name</span><input required maxLength={60} value={name} onChange={(e) => { setName(e.target.value); setExists(false); setError('') }} /></label>
    {admin && <label className="consent"><input type="checkbox" checked={shared} onChange={(e) => setShared(e.target.checked)} /><span>Share with every client<small>They get the look and blocks, with their own name and logo.</small></span></label>}
    <ErrorNote>{error}</ErrorNote>
    <div className="actions">{exists && <button type="button" className="btn" disabled={busy} onClick={() => save(true)}>Replace it</button>}<button className="btn primary" disabled={busy || !name.trim()}>Save template</button></div>
  </form></Dialog>
}

export default function Templates({ design, admin, list, setList, onStart, onUse, onError }: { design: Design; admin: boolean; list: Template[] | null; setList: (t: Template[]) => void; onStart: (d: Design) => void; onUse: (s: () => Promise<Studio>) => void; onError: (m: string) => void }) {
  const [doomed, setDoomed] = useState<Template | null>(null)
  useEffect(() => { api.templates().then(setList).catch((e) => onError(errorText(e))) }, []) // eslint-disable-line
  const starters = STARTERS.map((s) => ({ ...s, design: { ...design, layout: { ...design.layout, ...s.make() } } }))
  return <>
    {!!list?.length && <><h2>Saved</h2><div className="thumbs">{list.map((t) => <div className="card" key={t.id}>
      <button type="button" onClick={() => onUse(() => api.useTemplate(t.id))} aria-label={`Use ${t.name}`}><Thumb design={t.design} /><b>{t.name}</b></button>
      <span>{t.shared && <Tag>Shared</Tag>}{t.mine && (!t.shared || admin) && <button type="button" className="icon-btn" aria-label={`Delete ${t.name}`} onClick={() => setDoomed(t)}><Trash2 size={15} /></button>}</span></div>)}</div></>}
    <h2>Ready-made</h2>
    <small>These swap the blocks. Your name, colors, logo and images stay.</small>
    <div className="thumbs">{starters.map((s) => <div className="card" key={s.name}><button type="button" onClick={() => onStart(s.design)} aria-label={`Use ${s.name}`}><Thumb design={s.design} /><b>{s.name}</b><small>{s.about}</small></button></div>)}</div>
    {doomed && <Dialog title={`Delete "${doomed.name}"?`} onClose={() => setDoomed(null)}><p>{doomed.shared ? 'Every client loses this template.' : 'This template will be gone for good.'} Passes made from it stay as they are.</p><div className="actions"><button className="btn" onClick={() => setDoomed(null)}>Keep it</button><button className="btn danger" onClick={async () => { try { setList(await api.deleteTemplate(doomed.id)) } catch (e) { onError(errorText(e)) } setDoomed(null) }}>Delete</button></div></Dialog>}
  </>
}
