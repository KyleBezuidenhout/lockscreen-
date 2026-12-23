import { useCallback, useEffect, useMemo, useRef, useState, type PointerEvent as ReactPointerEvent } from 'react'
import { AlignLeft, Award, CalendarDays, CircleCheck, Hash, Image as ImageIcon, Link as LinkIcon, MousePointerClick, Redo2, Save, Smartphone, Star, TrendingUp, TriangleAlert, Undo2, User } from 'lucide-react'
import { api, type Block, type Design, type Studio as StudioData, type Template } from '../api'
import { bestSpot, fits, KIND_NAME, locate, PALETTE, place, remove, update, type Spot, type Zone } from '../design'
import PassPreview from '../PassPreview'
import { CopyButton, Dialog, ErrorNote, errorText, Tag } from '../ui'
import Inspector, { type Change } from './Inspector'
import Publish from './Publish'
import { outcome } from './Update'
import Templates, { SaveTemplate } from './Templates'

const ICONS: Record<string, typeof User> = { text: AlignLeft, image: ImageIcon, link: LinkIcon, button: MousePointerClick, name: User, points: Star, level: Award, to_next: TrendingUp, since: CalendarDays, member_id: Hash }
type Drag = { block: Block; x: number; y: number; name: string }

/** Which drop position is under the pointer. Rows fill left to right, everything else top to bottom. */
function spotAt(x: number, y: number, block: Block, d: Design): Spot | null {
  const el = document.elementFromPoint(x, y)?.closest<HTMLElement>('[data-zone]')
  if (!el) return null
  const zone = el.dataset.zone as Zone, across = zone === 'row' || zone === 'above' || zone === 'below'
  const kids = [...el.querySelectorAll<HTMLElement>('[data-block]')].map((k) => k.getBoundingClientRect())
  const at = kids.filter((r) => (across ? x > r.left + r.width / 2 : y > r.top + r.height / 2)).length
  if (zone !== 'row') { const s: Spot = { zone, at: zone === 'banner' || zone === 'button' ? 0 : at }; return fits(d.layout, block, s) ? s : null }
  const row = Number(el.dataset.row), box = el.getBoundingClientRect(), high = (y - box.top) / box.height
  const inside: Spot = { zone, row, at }, between: Spot = { zone: 'newrow', at: high < 0.5 ? row : row + 1 }
  const order = high > 0.25 && high < 0.75 ? [inside, between] : [between, inside]
  return order.find((s) => fits(d.layout, block, s)) ?? null
}

export default function Studio({ admin, onPublished }: { admin: boolean; onPublished: () => Promise<void> }) {
  const [data, setData] = useState<StudioData | null>(null)
  const [d, setD] = useState<Design | null>(null)
  const [selected, setSelected] = useState('pass'), [tab, setTab] = useState<'blocks' | 'templates'>('blocks')
  const [error, setError] = useState(''), [saveError, setSaveError] = useState('')
  const [saving, setSaving] = useState(false), [busy, setBusy] = useState<'' | 'publish' | 'test'>('')
  const [phone, setPhone] = useState<{ url: string; qr: string } | null>(null)
  const [asking, setAsking] = useState(false), [notice, setNotice] = useState('')
  const [naming, setNaming] = useState(false), [templates, setTemplates] = useState<Template[] | null>(null)
  const [drag, setDrag] = useState<Drag | null>(null), [spot, setSpot] = useState<Spot | null>(null)
  const pending = useRef<Design | null>(null), timer = useRef<ReturnType<typeof setTimeout>>(undefined), chain = useRef<Promise<boolean>>(Promise.resolve(true))
  // Uploads finish later than typing, so edits build on this and not on the render they started in.
  const latest = useRef<Design | null>(null)
  const past = useRef<Design[]>([]), future = useRef<Design[]>([]), group = useRef({ key: '', time: 0 })

  // What the server last told us, so a change made somewhere else (an agent, another tab) stands out.
  const known = useRef(''), working = useRef(0)
  const heard = (s: StudioData) => { known.current = JSON.stringify(s.design); working.current++; setData(s) }
  const adopt = (s: StudioData) => { latest.current = s.design; heard(s); setD(s.design) }
  useEffect(() => { api.studio().then(adopt).catch((e) => setError(errorText(e))) }, [])

  /** Saves run one after another, so an older edit can never overwrite a newer one. */
  const flush = () => {
    clearTimeout(timer.current)
    chain.current = chain.current.then(async (ok) => {
      const next = pending.current; if (!next) return ok
      pending.current = null; setSaving(true)
      working.current++
      try { heard(await api.saveDraft(next)); setSaveError(''); return true } catch (e) { setSaveError(errorText(e)); return false } finally { setSaving(false) }
    })
    return chain.current
  }
  const flushRef = useRef(flush); flushRef.current = flush
  useEffect(() => () => { void flushRef.current() }, [])
  const show = (next: Design) => { latest.current = next; setD(next); pending.current = next; clearTimeout(timer.current); timer.current = setTimeout(() => void flushRef.current(), 700) }
  /** Edits with the same group within a second (typing, a slider) undo as one step. */
  const change: Change = useCallback((patch, key = '') => {
    const now = latest.current; if (!now) return
    const time = Date.now()
    if (!key || key !== group.current.key || time - group.current.time > 1000) past.current = [...past.current.slice(-59), now]
    group.current = { key, time }; future.current = []
    show({ ...now, ...(typeof patch === 'function' ? patch(now) : patch) })
  }, [])
  const travel = useCallback((from: typeof past, to: typeof past) => {
    const next = from.current.at(-1); if (!next || !latest.current) return
    from.current = from.current.slice(0, -1); to.current = [...to.current, latest.current]; group.current.key = ''; show(next)
  }, [])

  const idle = !drag && !saving && !busy && !saveError
  useEffect(() => {
    if (!idle) return
    const t = setInterval(async () => {
      if (document.hidden || pending.current || !latest.current) return
      const before = working.current
      let s: StudioData; try { s = await api.studio() } catch { return }
      // Anything the person did meanwhile wins.
      if (pending.current || working.current !== before || JSON.stringify(s.design) === known.current) return
      past.current = [...past.current.slice(-59), latest.current]; future.current = []; group.current.key = ''
      adopt(s); setSelected((id) => (locate(s.design.layout, id) || id === 'code' ? id : 'pass'))
    }, 3000)
    return () => clearInterval(t)
  }, [idle])

  useEffect(() => {
    const onKey = (e: KeyboardEvent) => {
      if ((e.target as HTMLElement).closest('input, textarea, select, dialog')) return
      if ((e.metaKey || e.ctrlKey) && e.key.toLowerCase() === 'z') { e.preventDefault(); if (e.shiftKey) travel(future, past); else travel(past, future) }
      else if ((e.key === 'Delete' || e.key === 'Backspace') && latest.current && locate(latest.current.layout, selected)) { e.preventDefault(); change((x) => ({ layout: remove(x.layout, selected) })); setSelected('pass') }
    }
    addEventListener('keydown', onKey); return () => removeEventListener('keydown', onKey)
  }, [selected, change, travel])

  /** A press becomes a drag after a few pixels, so clicking still selects. Touch uses "Where it sits". */
  const grab = (e: ReactPointerEvent, block: Block, name = KIND_NAME[block.type]) => {
    if (e.button !== 0 || e.pointerType === 'touch') return
    const from = { x: e.clientX, y: e.clientY }
    let on = false, target: Spot | null = null
    const move = (ev: PointerEvent) => {
      if (!on && Math.hypot(ev.clientX - from.x, ev.clientY - from.y) < 6) return
      on = true; ev.preventDefault()
      if (ev.clientY > innerHeight - 60) scrollBy(0, 14); else if (ev.clientY < 60) scrollBy(0, -14)
      target = latest.current && spotAt(ev.clientX, ev.clientY, block, latest.current)
      setDrag({ block, x: ev.clientX, y: ev.clientY, name }); setSpot(target)
    }
    const end = (ev: PointerEvent | KeyboardEvent) => {
      if (ev instanceof KeyboardEvent && ev.key !== 'Escape') return
      removeEventListener('pointermove', move); removeEventListener('pointerup', end); removeEventListener('pointercancel', end); removeEventListener('keydown', end)
      if (on) {
        // The click that follows a drop would select or add a second time.
        const eat = (c: MouseEvent) => { c.stopPropagation(); c.preventDefault() }
        addEventListener('click', eat, { capture: true, once: true }); setTimeout(() => removeEventListener('click', eat, true), 0)
        if (ev.type === 'pointerup' && target) { const to = target; change((x) => ({ layout: place(x.layout, block, to) })); setSelected(block.id) }
      }
      setDrag(null); setSpot(null)
    }
    addEventListener('pointermove', move); addEventListener('pointerup', end); addEventListener('pointercancel', end); addEventListener('keydown', end)
  }
  const add = (block: Block, to?: Zone) => {
    const s = latest.current && bestSpot(latest.current.layout, block, to)
    if (!s) { setError(to === 'button' ? 'The pass already has its button. Google allows one.' : 'There is no room left for that. Remove a block first.'); return }
    setError(''); change((x) => ({ layout: place(x.layout, block, s) })); setSelected(block.id)
  }

  /** Loads another design. What was on screen is kept on the Passes page, and Undo still works. */
  const open = async (load: () => Promise<StudioData>) => {
    setError(''); working.current++
    try { if (!await flush()) return; const before = latest.current!; adopt(await load()); past.current = [...past.current, before]; future.current = []; setSelected('pass') } catch (e) { setError(errorText(e)) }
  }

  const problems = useMemo(() => new Set(data?.checks.filter((c) => c.level === 'error').map((c) => c.block)), [data])
  if (!d || !data) return <main className="center"><ErrorNote>{error}</ErrorNote></main>
  const ask = async () => { setError(''); setNotice(''); if (await flush()) setAsking(true) }
  /** Errors before it is published go back to the window, so what was written there is not lost. */
  const publish = async (notify: Parameters<typeof api.publish>[0]) => {
    setBusy('publish')
    try {
      const { job_id, ...s } = await api.publish(notify)
      adopt(s); setAsking(false); void onPublished()
      if (!notify) setNotice('Published silently. Nobody was notified.')
      else if (!job_id) setNotice('No notifications were sent, because Google did not accept the design.')
      else { setNotice('Published. Sending notifications...'); try { setNotice(`Published. ${await outcome(job_id)}`) } catch (e) { setNotice(''); setError(`Published, but the result of the notifications could not be loaded. ${errorText(e)}`) } }
    } finally { setBusy('') }
  }
  const discard = async () => { working.current++; clearTimeout(timer.current); pending.current = null; setSaveError(''); past.current = [...past.current, d]; setSelected('pass'); try { await chain.current; adopt(await api.discardDraft()) } catch (e) { setError(errorText(e)) } }
  const test = async () => { setBusy('test'); setError(''); try { if (await flush()) setPhone(await api.testPass()) } catch (e) { setError(errorText(e)) } finally { setBusy('') } }
  const dirty = data.has_draft || !!pending.current || !!saveError
  const needsPublish = dirty || !data.published_at || (data.google.available && !data.google.live)
  const errors = data.checks.filter((c) => c.level === 'error'), tips = data.checks.length - errors.length
  const seen = data.google_check

  return <main className="studio" data-dragging={drag ? true : undefined}>
    <section className="palette" aria-label="Blocks and templates">
      <div className="choice"><button type="button" aria-pressed={tab === 'blocks'} onClick={() => setTab('blocks')}>Blocks</button><button type="button" aria-pressed={tab === 'templates'} onClick={() => setTab('templates')}>Templates</button></div>
      {tab === 'blocks' ? <>{PALETTE.map((g) => <div key={g.group} className="stack-s"><h3>{g.group}</h3><div className="blocks">{g.items.map((i) => { const Icon = ICONS[i.key]; return <button type="button" key={i.key} onPointerDown={(e) => grab(e, i.make(), i.name)} onClick={() => add(i.make(), i.to)}><Icon size={18} />{i.name}</button> })}</div></div>)}<small>Drag a block onto the pass, or click to add it.</small></>
        : <Templates design={d} admin={admin} list={templates} setList={setTemplates} onError={setError} onUse={open} onStart={async (next) => { setError(''); try { if (await flush()) { await api.keepDraft(); change(next); setSelected('pass') } } catch (e) { setError(errorText(e)) } }} />}
    </section>

    <section className="stage" aria-label="Your pass">
      <div className="stage-bar">
        <span className="actions start"><button className="icon-btn" aria-label="Undo" title="Undo" disabled={!past.current.length} onClick={() => travel(past, future)}><Undo2 size={17} /></button><button className="icon-btn" aria-label="Redo" title="Redo" disabled={!future.current.length} onClick={() => travel(future, past)}><Redo2 size={17} /></button>
          <span role="status">{busy === 'publish' ? 'Publishing...' : saving ? 'Saving...' : saveError ? <Tag tone="bad">Not saved</Tag> : dirty ? <Tag tone="warn">Draft saved, not published</Tag> : !data.published_at ? <Tag>Not published</Tag> : data.google.live ? <Tag tone="good">{seen?.confirmed ? 'Live, confirmed by Google' : 'Live on Google'}</Tag> : <Tag tone="warn">Not on Google yet</Tag>}</span>{data.has_draft && <button className="text-btn" onClick={discard}>Discard</button>}{!dirty && data.google.live && <small><a href="#/customers">Notify customers</a></small>}</span>
        <span className="actions"><button className="btn" onClick={() => setNaming(true)}><Save size={16} />Save template</button><button className="btn" onClick={test} disabled={!!busy || !!errors.length || !data.google.available}><Smartphone size={16} />{busy === 'test' ? 'Preparing...' : 'Test on my phone'}</button><button className="btn primary" onClick={ask} disabled={!!busy || !needsPublish || !!errors.length}>Publish</button></span>
      </div>
      <ErrorNote>{saveError || error}</ErrorNote>
      {notice && !dirty && <p className="notice" role="status">{notice}</p>}
      {data.google.error && <ErrorNote>Google did not accept this design: {data.google.error}. Fix it and publish again.</ErrorNote>}
      {!data.google.available && <ErrorNote>Google Wallet is not connected on this server.</ErrorNote>}
      {seen && !dirty && !seen.confirmed && <ErrorNote>Published, but Google holds something different. {seen.detail}. Publish again in a minute.</ErrorNote>}
      <details className="checks" key={errors.length ? 'errors' : 'ok'} open={!!errors.length}><summary>{errors.length ? <><TriangleAlert size={16} />{errors.length === 1 ? '1 thing' : `${errors.length} things`} to fix before publishing</> : <><CircleCheck size={16} />{needsPublish ? 'Ready to publish' : 'Everything checks out'}{tips > 0 && <span className="muted">{tips === 1 ? '1 tip' : `${tips} tips`}</span>}</>}</summary>
        <ul>{data.checks.map((c, i) => <li key={i} data-level={c.level}>{c.block ? <button type="button" className="text-btn" onClick={() => setSelected(c.block === 'logo' || c.block === 'title' ? 'pass' : c.block)}>{c.message}</button> : c.message}</li>)}</ul></details>
      <PassPreview design={d} website={data.website} edit={{ selected, dragging: drag?.block ?? null, spot, problems, select: setSelected, grab, can: (z) => !!drag && fits(d.layout, drag.block, { zone: z, at: 0, row: 0 }), resize: (id, ratio) => change((x) => ({ layout: update(x.layout, id, { ratio }) }), `${id}.ratio`) }} />
      <p className="muted">Sample customer. Spacing and fonts vary slightly by phone.{!data.apple.available && ' Apple Wallet is coming later.'}</p>
    </section>

    <section className="controls" aria-label="Settings"><Inspector d={d} selected={selected} change={change} select={setSelected} onError={setError} /></section>

    {drag && <div className="ghost" data-ok={spot ? true : undefined} style={{ left: drag.x, top: drag.y }}>{drag.name}</div>}
    {asking && <Publish design={d} onClose={() => setAsking(false)} onPublish={publish} />}
    {naming && <SaveTemplate design={d} admin={admin} onClose={() => setNaming(false)} onSaved={(t) => { setTemplates(t); setNaming(false); setTab('templates') }} />}
    {phone && <Dialog title="Test on your phone" onClose={() => setPhone(null)}><p>Scan this with an Android phone, then tap <b>Add to Google Wallet</b>. It shows this design with sample details. Your customers see nothing.</p><div className="qr" dangerouslySetInnerHTML={{ __html: phone.qr }} /><small>Already added it? Your test pass updates by itself each time you press Test.</small><div className="actions"><CopyButton text={phone.url} /></div></Dialog>}
  </main>
}
