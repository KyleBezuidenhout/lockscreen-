import { useEffect, useState } from 'react'
import { Pencil, Save, Trash2 } from 'lucide-react'
import { api, type Design, type Studio, type Template } from '../api'
import { STARTERS } from '../design'
import PassPreview from '../PassPreview'
import { Dialog, ErrorNote, errorText, Tag } from '../ui'

export const Thumb = ({ design }: { design: Design }) => <div className="thumb" aria-hidden="true"><div><PassPreview design={design} /></div></div>

/** The ready-made block sets, shown with this client's own look. */
const readyMade = (design: Design) => STARTERS.map((s) => ({ ...s, design: { ...design, layout: { ...design.layout, ...s.make() } } }))

function DeleteTemplate({ template: t, onClose, onDeleted, onError }: { template: Template; onClose: () => void; onDeleted: (t: Template[]) => void; onError: (m: string) => void }) {
  const remove = async () => { try { onDeleted(await api.deleteTemplate(t.id)) } catch (e) { onError(errorText(e)) } onClose() }
  return <Dialog title={`Delete "${t.name}"?`} onClose={onClose}><p>{t.shared ? 'Every client loses this template.' : 'This template will be gone for good.'} Passes made from it stay as they are.</p><div className="actions"><button className="btn" onClick={onClose}>Keep it</button><button className="btn danger" onClick={remove}>Delete</button></div></Dialog>
}

function EditTemplate({ template: t, admin, onClose, onSaved }: { template: Template; admin: boolean; onClose: () => void; onSaved: (t: Template[]) => void }) {
  const [name, setName] = useState(t.name), [shared, setShared] = useState(t.shared), [error, setError] = useState(''), [busy, setBusy] = useState(false)
  const save = async () => { setBusy(true); setError(''); try { onSaved(await api.editTemplate(t.id, { name, shared })); onClose() } catch (e) { setError(errorText(e)); setBusy(false) } }
  return <Dialog title="Edit template" onClose={onClose}><form onSubmit={(e) => { e.preventDefault(); void save() }}>
    <label className="field"><span>Name</span><input required maxLength={60} value={name} onChange={(e) => setName(e.target.value)} /></label>
    {admin && <Share checked={shared} set={setShared} />}
    <small>To change the design, use the template, edit it in the studio, and save it again under the same name.</small>
    <ErrorNote>{error}</ErrorNote>
    <div className="actions"><button type="button" className="btn" onClick={onClose}>Cancel</button><button className="btn primary" disabled={busy || !name.trim()}>Save</button></div>
  </form></Dialog>
}

const Share = ({ checked, set }: { checked: boolean; set: (v: boolean) => void }) => <label className="consent"><input type="checkbox" checked={checked} onChange={(e) => set(e.target.checked)} /><span>Share with every client<small>They get the look and blocks, with their own name and logo.</small></span></label>

/** Saves whatever is on screen, so it asks the studio to finish saving first. */
export function SaveTemplate({ design, admin, onClose, onSaved }: { design: Design; admin: boolean; onClose: () => void; onSaved: (t: Template[]) => void }) {
  const [name, setName] = useState(''), [shared, setShared] = useState(false), [exists, setExists] = useState(false), [error, setError] = useState(''), [busy, setBusy] = useState(false)
  const save = async (replace: boolean) => {
    setBusy(true); setError('')
    try { onSaved(await api.saveTemplate({ name, design, shared, replace })) } catch (e) { const m = errorText(e); setExists(m.startsWith('You already have')); setError(m) } finally { setBusy(false) }
  }
  return <Dialog title="Save as template" onClose={onClose}><form onSubmit={(e) => { e.preventDefault(); save(false) }}>
    <label className="field"><span>Name</span><input required maxLength={60} value={name} onChange={(e) => { setName(e.target.value); setExists(false); setError('') }} /></label>
    {admin && <Share checked={shared} set={setShared} />}
    <ErrorNote>{error}</ErrorNote>
    <div className="actions">{exists && <button type="button" className="btn" disabled={busy} onClick={() => save(true)}>Replace it</button>}<button className="btn primary" disabled={busy || !name.trim()}>Save template</button></div>
  </form></Dialog>
}

export default function Templates({ design, admin, list, setList, onStart, onUse, onError }: { design: Design; admin: boolean; list: Template[] | null; setList: (t: Template[]) => void; onStart: (d: Design) => void; onUse: (s: () => Promise<Studio>) => void; onError: (m: string) => void }) {
  const [doomed, setDoomed] = useState<Template | null>(null)
  useEffect(() => { api.templates().then(setList).catch((e) => onError(errorText(e))) }, []) // eslint-disable-line
  const starters = readyMade(design)
  return <>
    {!!list?.length && <><h2>Saved</h2><div className="thumbs">{list.map((t) => <div className="card" key={t.id}>
      <button type="button" onClick={() => onUse(() => api.useTemplate(t.id))} aria-label={`Use ${t.name}`}><Thumb design={t.design} /><b>{t.name}</b></button>
      <span>{t.shared && <Tag>Shared</Tag>}{t.mine && (!t.shared || admin) && <button type="button" className="icon-btn" aria-label={`Delete ${t.name}`} onClick={() => setDoomed(t)}><Trash2 size={15} /></button>}</span></div>)}</div></>}
    <h2>Ready-made</h2>
    <small>These swap the blocks. Your name, colors, logo and images stay.</small>
    <div className="thumbs">{starters.map((s) => <div className="card" key={s.name}><button type="button" onClick={() => onStart(s.design)} aria-label={`Use ${s.name}`}><Thumb design={s.design} /><b>{s.name}</b><small>{s.about}</small></button></div>)}</div>
    {doomed && <DeleteTemplate template={doomed} onClose={() => setDoomed(null)} onDeleted={setList} onError={onError} />}
  </>
}

/** Every template in one place. Using one replaces the draft, and the old draft is kept on the Passes page. */
export function TemplatesPage({ admin }: { admin: boolean }) {
  const [design, setDesign] = useState<Design | null>(null), [list, setList] = useState<Template[] | null>(null)
  const [error, setError] = useState(''), [busy, setBusy] = useState(false)
  const [naming, setNaming] = useState(false), [editing, setEditing] = useState<Template | null>(null), [doomed, setDoomed] = useState<Template | null>(null)
  useEffect(() => { Promise.all([api.studio(), api.templates()]).then(([s, t]) => { setDesign(s.design); setList(t) }).catch((e) => setError(errorText(e))) }, [])
  const attempt = async (f: () => Promise<unknown>) => { setBusy(true); setError(''); try { await f() } catch (e) { setError(errorText(e)) } finally { setBusy(false) } }
  const use = (f: () => Promise<unknown>) => attempt(async () => { await f(); location.hash = '#/studio' })
  // Read again first: an agent or another tab may have changed the design since this page opened.
  const saveCurrent = () => attempt(async () => { setDesign((await api.studio()).design); setNaming(true) })
  const start = (make: () => Partial<Design['layout']>) => use(async () => { const now = (await api.studio()).design; await api.keepDraft(); await api.saveDraft({ ...now, layout: { ...now.layout, ...make() } }) })
  const saved = (rows: Template[]) => <div className="versions">{rows.map((t) => { const mayEdit = t.mine && (!t.shared || admin); return <article key={t.id}>
    <Thumb design={t.design} /><div><b>{t.name}</b>{t.mine && t.shared && <small>Shared with every client</small>}</div>
    <div className="version-foot">{mayEdit && <><button className="icon-btn" aria-label={`Edit ${t.name}`} title="Rename" onClick={() => setEditing(t)}><Pencil size={15} /></button><button className="icon-btn" aria-label={`Delete ${t.name}`} title="Delete" onClick={() => setDoomed(t)}><Trash2 size={15} /></button></>}<button className="btn" disabled={busy} aria-label={`Use ${t.name}`} onClick={() => use(() => api.useTemplate(t.id))}>Use</button></div>
  </article> })}</div>
  const mine = list?.filter((t) => t.mine) ?? [], others = list?.filter((t) => !t.mine) ?? []
  return <main className="page">
    <div className="page-head"><h1>Templates</h1><button className="btn" onClick={saveCurrent} disabled={busy || !design}><Save size={16} />Save current design</button></div>
    <p className="lead">Pick one to start a new design. Customers see nothing until you publish, and your current draft is kept on the Passes page.</p>
    <ErrorNote>{error}</ErrorNote>
    {list && design && <>
      <section className="stack-s"><h2>Your templates</h2>{mine.length ? saved(mine) : <p className="muted">None yet. Save your current design to use it again later.</p>}</section>
      {!!others.length && <section className="stack-s"><h2>From Superwave</h2><p className="muted">These use your own name and logo.</p>{saved(others)}</section>}
      <section className="stack-s"><h2>Ready-made</h2><p className="muted">These swap the blocks. Your name, colors, logo and images stay.</p><div className="versions">{readyMade(design).map((s, i) => <article key={s.name}>
        <Thumb design={s.design} /><div><b>{s.name}</b><small>{s.about}</small></div><div className="version-foot"><button className="btn" disabled={busy} aria-label={`Use ${s.name}`} onClick={() => start(STARTERS[i].make)}>Use</button></div>
      </article>)}</div></section>
    </>}
    {naming && design && <SaveTemplate design={design} admin={admin} onClose={() => setNaming(false)} onSaved={(t) => { setList(t); setNaming(false) }} />}
    {editing && <EditTemplate template={editing} admin={admin} onClose={() => setEditing(null)} onSaved={setList} />}
    {doomed && <DeleteTemplate template={doomed} onClose={() => setDoomed(null)} onDeleted={setList} onError={setError} />}
  </main>
}
