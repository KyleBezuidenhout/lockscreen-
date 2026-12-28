import { useEffect, useRef, useState, type FormEvent } from 'react'
import { AlertTriangle, Link2, Trash2, Wallet } from 'lucide-react'
import { api, type PushJob, type UpdateBody, type UpdatePlan, type UpdateSetup } from '../api'
import { Dialog, ErrorNote, errorText, Field, Switch } from '../ui'

const TAGS = [['first_name', 'First name'], ['name', 'Full name'], ['level', ''], ['points', ''], ['member_id', 'Member ID']] as const
const WHY: Record<string, string> = { quiet: 'updated quietly', off: 'updated, notifications are off', not_saved: 'updated, not on a phone yet', limit: "updated quietly, today's limit was reached", failed: 'the message failed', repeat: 'updated, they already have this message' }
export const count = (n: number) => (n === 1 ? '1 person' : `${n.toLocaleString()} people`)

/** Waits for a send to finish and says what happened. */
export async function outcome(id: number): Promise<string> {
  let job: PushJob
  do { await new Promise((r) => setTimeout(r, 700)); job = await api.pushJob(id) } while (job.status === 'queued' || job.status === 'running')
  return summary(job)
}

function summary(job: PushJob): string {
  const rows = job.summary?.results ?? [], told = rows.filter((r) => r.google?.notified).length
  if (job.status === 'error' || !rows.length) return 'The update stopped before it finished. Check Delivery history, then try again.'
  const other: Record<string, number> = {}
  for (const r of rows) if (!r.google?.notified) { const k = r.error ? 'not updated' : r.google?.why === 'not_saved' && !r.google.updated ? 'has not added the pass yet' : !r.google?.updated ? 'not updated' : WHY[r.google.why] ?? 'updated'; other[k] = (other[k] ?? 0) + 1 }
  const problem = job.events.find((e) => e.outcome === 'failed')
  return [told ? `The notification was accepted for ${count(told)}.` : 'No notifications were sent.', ...Object.entries(other).map(([k, n]) => `${count(n)}: ${k}.`), problem ? `Problem: ${problem.detail}` : ''].filter(Boolean).join(' ')
}

export const LockCard = ({ title, message, link }: { title: string; message: string; link?: string }) => <div className="lock-card"><span><Wallet size={15} /> Wallet</span><b>{title}</b><p>{message || 'Your message shows here'}</p>{link && <u>{link}</u>}</div>

export const Checks = ({ errors, warns }: { errors: UpdatePlan['checks']; warns: UpdatePlan['checks'] }) => !!(errors.length + warns.length) && <ul className="update-checks" role="status">{errors.map((c) => <li key={c.message} data-error>{c.message}</li>)}{warns.map((c) => <li key={c.message}><AlertTriangle size={14} />{c.message}</li>)}</ul>

/** The message box, with buttons that fill in each person's own details. */
export function MessageBox({ value, onChange, names, fields = [] }: { value: string; onChange: (v: string) => void; names: { level: string; points: string }; fields?: string[] }) {
  const box = useRef<HTMLTextAreaElement>(null)
  const insert = (tag: string) => {
    const el = box.current, at = el?.selectionStart ?? value.length, end = el?.selectionEnd ?? at
    const next = `${value.slice(0, at)}{${tag}}${value.slice(end)}`
    if (next.length > 300) return
    onChange(next); requestAnimationFrame(() => { el?.focus(); el?.setSelectionRange(at + tag.length + 2, at + tag.length + 2) })
  }
  return <div className="stack-s"><Field label="Message" hint={`${value.length} of 300. Under 120 is best for a lock screen.`}><textarea ref={box} rows={3} maxLength={300} value={value} onChange={(e) => onChange(e.target.value)} /></Field>
    <div className="tags"><small>Fill in for each person</small>{TAGS.map(([t, n]) => <button type="button" key={t} onClick={() => insert(t)}>{n || (t === 'level' ? names.level : names.points)}</button>)}</div>
    {!!fields.length && <div className="tags"><small>Fill in from what your system sends</small>{fields.map((f) => <button type="button" key={f} onClick={() => insert(`{${f}}`)}>{f}</button>)}</div>}</div>
}

/** Change progress, write the notification, see it, send it. The server fills in names and applies Google's limits. */
export default function Update({ ids, title, onClose, onSent }: { ids: number[]; title: string; onClose: () => void; onSent: (result: string) => void }) {
  const [setup, setSetup] = useState<UpdateSetup | null>(null)
  const [body, setBody] = useState<UpdateBody>({ member_ids: ids, change: { kind: 'none', level: '', value: 0 }, title: '', message: '', link: null, notify: true })
  const [plan, setPlan] = useState<{ of: UpdateBody; data: UpdatePlan } | null>(null)
  const [error, setError] = useState(''), [busy, setBusy] = useState(false), [name, setName] = useState<string | null>(null)
  const key = useRef(crypto.randomUUID()), suggested = useRef('')
  const set = (patch: Partial<UpdateBody>) => setBody((b) => ({ ...b, ...patch }))

  useEffect(() => { api.updateSetup().then(setSetup).catch((e) => setError(errorText(e))) }, [])
  useEffect(() => {
    let stale = false
    const t = setTimeout(() => api.previewUpdate(body).then((data) => { if (!stale) { setPlan({ of: body, data }); setError('') } }).catch((e) => { if (!stale) setError(errorText(e)) }), 250)
    return () => { stale = true; clearTimeout(t) }
  }, [body])

  if (!setup) return <Dialog wide title={title} onClose={onClose}>{error ? <ErrorNote>{error}</ErrorNote> : <small>Loading...</small>}</Dialog>
  const unit = setup.percent ? '%' : '', label = setup.level_label.toLowerCase()
  const pick = (v: string) => {
    const kind = v === 'none' || v === 'set' || v === 'add' ? v : 'level'
    const change = { kind, level: kind === 'level' ? v.slice(6) : '', value: 0 } as UpdateBody['change']
    // Only replaces wording that was suggested here, never the sender's own.
    if (body.message && body.message !== suggested.current) return set({ change })
    suggested.current = kind === 'none' ? '' : `Hi {first_name}, your ${label} is now {level}.${setup.percent ? ' You are {points}% of the way there.' : ''}`
    set({ change, message: suggested.current })
  }
  const run = async (fn: () => Promise<unknown>) => { setBusy(true); setError(''); try { await fn() } catch (e) { setError(errorText(e)) } finally { setBusy(false) } }
  const submit = (e: FormEvent) => { e.preventDefault(); void run(async () => {
    const { job_id } = await api.sendUpdate(body, key.current)
    onSent(await outcome(job_id))
  }) }

  const p = plan?.data, fresh = plan?.of === body, errors = p?.checks.filter((c) => c.level === 'error') ?? [], warns = p?.checks.filter((c) => c.level === 'warn') ?? []
  const told = p?.counts.notify ?? 0, moved = p?.people.filter((x) => x.before.points !== x.after.points || x.before.level !== x.after.level) ?? []
  return <Dialog wide title={title} onClose={onClose}>
    <form onSubmit={submit}><div className="update"><div className="update-form">
      <Field label="Progress"><select value={body.change.kind === 'level' ? `level:${body.change.level}` : body.change.kind} onChange={(e) => pick(e.target.value)}>
        <option value="none">Leave as it is</option>
        <optgroup label={`Move to a ${label}`}>{setup.levels.map((l) => <option key={l.name} value={`level:${l.name}`}>{l.name} ({l.points.toLocaleString()}{unit})</option>)}</optgroup>
        <optgroup label="Use a number"><option value="set">Set {setup.points_label} to...</option><option value="add">Add to {setup.points_label}...</option></optgroup>
      </select></Field>
      {(body.change.kind === 'set' || body.change.kind === 'add') && <Field label={body.change.kind === 'set' ? `New ${setup.points_label}${unit && ' (%)'}` : `Add how much${unit && ' (%)'}`}><input type="number" min={0} max={setup.percent ? 100 : 1000000} step={1} required value={body.change.value || ''} placeholder="0" onChange={(e) => set({ change: { ...body.change, value: Math.max(0, Math.min(1000000, Math.trunc(Number(e.target.value)) || 0)) } })} /></Field>}
      {!!setup.saved.length && <div className="field"><span>Saved messages</span><div className="saved">{setup.saved.map((s) => <span key={s.id}><button type="button" onClick={() => set({ title: s.title, message: s.message, link: s.link })}>{s.name}</button><button type="button" aria-label={`Delete ${s.name}`} disabled={busy} onClick={() => run(async () => { const saved = await api.deleteMessage(s.id); setSetup({ ...setup, saved }) })}><Trash2 size={13} /></button></span>)}</div></div>}
      <Field label="Title"><input maxLength={60} placeholder={setup.title} value={body.title} onChange={(e) => set({ title: e.target.value })} /></Field>
      <MessageBox value={body.message} onChange={(message) => set({ message })} names={{ level: setup.level_label, points: setup.points_label }} />
      {body.link ? <div className="stack-s"><div className="two"><Field label="Link name"><input maxLength={40} placeholder="View details" value={body.link.label} onChange={(e) => set({ link: { ...body.link!, label: e.target.value } })} /></Field><Field label="Web address"><input maxLength={300} placeholder="https://" value={body.link.url} onChange={(e) => set({ link: { ...body.link!, url: e.target.value } })} /></Field></div><button type="button" className="text-btn" onClick={() => set({ link: null })}>Remove link</button></div>
        : <button type="button" className="text-btn" onClick={() => set({ link: { label: '', url: '' } })}><Link2 size={14} /> Add a link</button>}
      <Switch label="Send a notification" checked={body.notify} onChange={(notify) => set({ notify })} />
      {name === null ? <button type="button" className="text-btn" disabled={!body.message} onClick={() => setName('')}>Save this message to use again</button>
        : <div className="inline"><Field label="Name this message"><input autoFocus maxLength={60} value={name} onChange={(e) => setName(e.target.value)} onKeyDown={(e) => { if (e.key === 'Enter') e.preventDefault() }} /></Field><button type="button" className="btn" disabled={busy || !name.trim()} onClick={() => run(async () => { const saved = await api.saveMessage({ name, title: body.title, message: body.message, link: body.link }); setSetup({ ...setup, saved }); setName(null) })}>Save</button></div>}
    </div>
    <div className="update-side">
      <div className="lock" aria-label="Notification preview"><small>{body.notify ? 'On the lock screen' : 'Inside the pass, no notification'}</small>
        <LockCard title={p?.sample.title || setup.title} message={p?.sample.message ?? ''} link={p?.sample.link} />
        <small>{p && ids.length > 1 ? `Example for ${p.sample.name}. ` : ''}The phone decides the final look, and may shorten it. Links open from inside the pass.</small></div>
      {!!moved.length && <ul className="moves">{moved.slice(0, 5).map((x) => <li key={x.id}><b>{x.name}</b><span>{x.before.level} {x.before.points.toLocaleString()}{unit} to {x.after.level} {x.after.points.toLocaleString()}{unit}</span></li>)}{ids.length > 5 && <li><span>and others</span></li>}</ul>}
      <Checks errors={errors} warns={warns} />
    </div></div>
      <ErrorNote>{error}</ErrorNote>
      <div className="actions"><span className="muted">{p && !errors.length && (told ? `${count(told)} will be notified` : 'Nobody will be notified')}</span><button className="btn primary" disabled={busy || !fresh || !!errors.length}>{busy ? 'Sending...' : body.notify && (!p || told) ? 'Send update' : 'Update quietly'}</button></div>
    </form></Dialog>
}
