import { useId, useState, type FormEvent } from 'react'
import { ArrowRight, Plus, X } from 'lucide-react'
import type { Catalog, MatchCond, Rule, RuleConfig } from '../api'
import { fill } from '../design'
import PassPreview from '../PassPreview'
import { Dialog, ErrorNote, errorText, Field, Switch } from '../ui'
import { fieldsOf, fillFields, lines, noValue, readSample, showsLevel } from './automationParts'
import { LockCard, MessageBox } from './Update'

/** A field name from the example. Picking and typing both work, because the real system may send more than the example has. */
function FieldPicker({ value, onChange, fields, label }: { value: string; onChange: (v: string) => void; fields: [string, string][]; label: string }) {
  const id = useId(), missing = !!value && !fields.some(([p]) => p === value)
  return <span className="picker"><input list={id} aria-label={label} placeholder="Choose a field" value={value} onChange={(e) => onChange(e.target.value.trim())} />
    <datalist id={id}>{fields.map(([p, v]) => <option key={p} value={p}>{v}</option>)}</datalist>
    {missing && <small>Not in your example</small>}</span>
}

type Pair = { from: string; to: string }
const asText = (m: MatchCond): MatchCond => ({ ...m, value: Array.isArray(m.value) ? m.value.join(', ') : String(m.value ?? '') })

export default function RuleEditor({ cat, rule, sample, onSample, onSave, onClose }: { cat: Catalog; rule?: Rule; sample: string; onSample: (s: string) => void; onSave: (name: string, c: RuleConfig) => Promise<void>; onClose: () => void }) {
  const old = rule?.config, stage = cat.level_label.toLowerCase() || 'level', points = cat.points_label.toLowerCase() || 'points'
  const payload = readSample(sample), fields = fieldsOf(payload), valueOf = (path: string) => fields.find(([p]) => p === path)?.[1] ?? ''
  const guess = (f: [string, string][]) => f.find(([p]) => /email$/i.test(p))?.[0] ?? ''

  const [name, setName] = useState(rule?.name ?? '')
  const [match, setMatch] = useState<MatchCond[]>(old ? old.match.map(asText) : [{ path: '', op: 'equals', value: '' }])
  const [who, setWho] = useState<RuleConfig['identify']>(old?.identify ?? { by: 'email', path: guess(fields) })
  const [kind, setKind] = useState<RuleConfig['change']['kind']>(old?.change.kind ?? (cat.levels.length ? 'level' : 'none'))
  const [level, setLevel] = useState(old?.change.level ?? '')
  const [value, setValue] = useState(old?.change.value ? String(old.change.value) : '')
  const [from, setFrom] = useState(old?.change.from_path ?? '')
  const [reads, setReads] = useState(!!old?.change.from_path && !old.change.level)
  const [pairs, setPairs] = useState<Pair[]>(Object.entries(old?.change.map ?? {}).map(([a, b]) => ({ from: a, to: b })))
  const [title, setTitle] = useState(old?.title ?? ''), [message, setMessage] = useState(old?.message ?? ''), [notify, setNotify] = useState(old?.notify ?? true)
  const [error, setError] = useState(''), [busy, setBusy] = useState(false)

  const newSample = (text: string) => {
    onSample(text)
    const next = fieldsOf(readSample(text))
    if (next.length && !next.some(([p]) => p === who.path) && who.by === 'email' && guess(next)) setWho({ ...who, path: guess(next) })
  }
  const cond = (i: number, patch: Partial<MatchCond>) => setMatch(match.map((m, j) => (j === i ? { ...m, ...patch } : m)))
  const pair = (i: number, patch: Partial<Pair>) => setPairs(pairs.map((p, j) => (j === i ? { ...p, ...patch } : p)))
  const readFrom = (path: string) => { setFrom(path); if (kind === 'level' && valueOf(path) && pairs.every((p) => !p.from)) setPairs([{ from: valueOf(path), to: pairs[0]?.to ?? '' }]) }

  const problem = () => {
    if (match.some((m) => !m.path)) return 'Step 2: choose a field for each condition, or remove the condition.'
    if (match.some((m) => !noValue(m.op) && !String(m.value).trim())) return 'Step 2: fill in the value to compare with.'
    if (!who.path) return 'Step 3: choose the field that says which customer it is.'
    if (kind === 'level' && !reads && !level) return `Step 4: choose the ${stage} to move them to.`
    if (kind !== 'none' && reads && !from) return 'Step 4: choose the field to read.'
    if (kind === 'level' && reads && (!pairs.length || pairs.some((p) => !p.from.trim() || !p.to))) return `Step 4: match each value to a ${stage}.`
    if (kind === 'level' && reads && new Set(pairs.map((p) => p.from.trim())).size < pairs.length) return 'Step 4: the same value is listed twice.'
    if ((kind === 'set' || kind === 'add') && !reads && !(Number(value) > 0)) return 'Step 4: enter a number above 0.'
    if ((notify || kind === 'none') && !message.trim()) return 'Step 5: write a message, or turn the notification off.'
    return ''
  }
  const submit = async (e: FormEvent) => {
    e.preventDefault()
    const wrong = problem(); setError(wrong); if (wrong) return
    const config: RuleConfig = {
      match: match.map((m) => ({ path: m.path, op: m.op, value: noValue(m.op) ? null : m.op === 'one_of' ? String(m.value).split(',').map((v) => v.trim()).filter(Boolean) : String(m.value).trim() })),
      identify: who, title, message, notify,
      change: { kind, level: kind === 'level' && !reads ? level : '', from_path: kind !== 'none' && reads ? from : '',
        map: kind === 'level' && reads ? Object.fromEntries(pairs.map((p) => [p.from.trim(), p.to])) : {}, value: (kind === 'set' || kind === 'add') && !reads ? Math.trunc(Number(value)) : 0 },
    }
    const auto = kind === 'level' ? (reads ? `Update ${stage}` : `Move to ${level}`) : kind === 'none' ? 'Send a message' : kind === 'add' ? `Add ${points}` : `Set ${points}`
    setBusy(true)
    try { await onSave(name.trim() || auto, config) } catch (e) { setError(errorText(e)); setBusy(false) }
  }

  const target = reads ? pairs.find((p) => p.from.trim() === valueOf(from))?.to ?? pairs.find((p) => p.to)?.to ?? '' : level
  const number = Number(reads ? valueOf(from) : value) || 0
  const pass = !cat.design ? null : kind === 'level' && target in cat.design.tier_thresholds ? { ...cat.design, sample_points: cat.design.tier_thresholds[target] }
    : kind === 'set' && number ? { ...cat.design, sample_points: number } : cat.design
  const words = (s: string) => (pass ? fill(fillFields(s, payload), pass) : s)

  return <Dialog wide title={rule ? 'Edit rule' : 'New rule'} onClose={onClose}><form onSubmit={(e) => void submit(e)}>
    <div className="update rule"><div className="rule-steps">
      <section><h3><i>1</i>Show us what your system sends</h3>
        <p className="muted">Paste one real example from your CRM or n8n. We read the field names from it, so you can pick them below. It is not saved.</p>
        <textarea rows={6} className="mono" aria-label="Example from your system" spellCheck={false} value={sample} onChange={(e) => newSample(e.target.value)} />
        {payload ? <small>{fields.length} fields found</small> : <small className="error">This is not valid JSON yet</small>}
      </section>

      <section><h3><i>2</i>When should this rule run?</h3>
        {match.map((m, i) => <div key={i} className="line">
          <span className="line-word">{i ? 'and' : 'If'}</span>
          <FieldPicker label="Field to check" fields={fields} value={m.path} onChange={(path) => cond(i, { path, ...(!m.value && valueOf(path) ? { value: valueOf(path) } : {}) })} />
          <select aria-label="How to compare" value={m.op} onChange={(e) => cond(i, { op: e.target.value })}>{cat.match_ops.map(([id, label]) => <option key={id} value={id}>{label}</option>)}</select>
          {!noValue(m.op) && <input aria-label="Value to compare with" placeholder={m.op === 'one_of' ? 'Approved, Funded' : 'Value'} value={String(m.value)} onChange={(e) => cond(i, { value: e.target.value })} />}
          <button type="button" className="icon-btn" aria-label="Remove condition" onClick={() => setMatch(match.filter((_, j) => j !== i))}><X size={16} /></button>
        </div>)}
        {!match.length && <p className="muted">Runs every time your system calls.</p>}
        <button type="button" className="text-btn" onClick={() => setMatch([...match, { path: '', op: 'equals', value: '' }])}><Plus size={15} />{match.length ? 'Add another condition' : 'Add a condition'}</button>
      </section>

      <section><h3><i>3</i>Which customer is it about?</h3>
        <div className="line"><span className="line-word">Match</span>
          <select aria-label="Match customers by" value={who.by} onChange={(e) => setWho({ ...who, by: e.target.value as typeof who.by })}>{cat.identify_by.map(([id, label]) => <option key={id} value={id}>{label}</option>)}</select>
          <span className="line-word">with</span><FieldPicker label="Field with the customer" fields={fields} value={who.path} onChange={(path) => setWho({ ...who, path })} /></div>
        <small>{who.by === 'email' ? 'The same email they have in your Customers tab.' : who.by === 'external_id' ? 'The external_id you sent when they signed up, usually their ID in your CRM.' : 'The serial returned when their pass link was created.'}</small>
      </section>

      <section><h3><i>4</i>What should change on their pass?</h3>
        <div className="choice">{([['level', `Change ${stage}`], ['set', `Set ${points}`], ['add', `Add ${points}`], ['none', 'Message only']] as const).map(([id, label]) => <button type="button" key={id} aria-pressed={kind === id} onClick={() => setKind(id)}>{label}</button>)}</div>
        {kind === 'level' && <>
          <p className="muted">You have one pass, <b>{cat.design?.program_name || 'your pass'}</b>. These are the {stage} names on it now. <a href="#/studio">Change them in Design studio</a></p>
          {!cat.levels.length ? <p className="warn-note">Your pass has no {stage} names yet. Add them in Design studio and publish.</p> : <>
            <div className="choice"><button type="button" aria-pressed={!reads} onClick={() => setReads(false)}>Always the same one</button><button type="button" aria-pressed={reads} onClick={() => { setReads(true); if (!from && match[0]?.path) readFrom(match[0].path) }}>Depends on what is sent</button></div>
            {!reads ? <div className="stages" role="group" aria-label={`Move to this ${stage}`}>{cat.levels.map((l) => <button type="button" key={l} aria-pressed={l === level} onClick={() => setLevel(l)}>{l}</button>)}</div> : <>
              <div className="line"><span className="line-word">Read</span><FieldPicker label="Field to read" fields={fields} value={from} onChange={readFrom} /></div>
              {pairs.map((p, i) => <div key={i} className="line"><span className="line-word">If</span><input aria-label="Value sent" placeholder="Value sent" value={p.from} onChange={(e) => pair(i, { from: e.target.value })} />
                <ArrowRight size={16} aria-label="move to" /><select aria-label={`Move to this ${stage}`} value={p.to} onChange={(e) => pair(i, { to: e.target.value })}><option value="">Choose {stage}</option>{p.to && !cat.levels.includes(p.to) && <option value={p.to}>{p.to} (removed)</option>}{cat.levels.map((l) => <option key={l}>{l}</option>)}</select>
                <button type="button" className="icon-btn" aria-label="Remove value" onClick={() => setPairs(pairs.filter((_, j) => j !== i))}><X size={16} /></button></div>)}
              <button type="button" className="text-btn" onClick={() => setPairs([...pairs, { from: '', to: '' }])}><Plus size={15} />Add a value</button>
            </>}
            {cat.design && !showsLevel(cat.design) && <p className="warn-note">Your pass design does not show the {stage}, so customers will not see this change. Add the Level block in Design studio.</p>}
          </>}
        </>}
        {(kind === 'set' || kind === 'add') && <>
          <div className="choice"><button type="button" aria-pressed={!reads} onClick={() => setReads(false)}>Always the same number</button><button type="button" aria-pressed={reads} onClick={() => setReads(true)}>Use a number that is sent</button></div>
          <div className="line"><span className="line-word">{kind === 'set' ? 'Set to' : 'Add'}</span>{reads ? <FieldPicker label="Field with the number" fields={fields} value={from} onChange={setFrom} /> : <input type="number" min={1} max={1000000} step={1} aria-label={`Number of ${points}`} placeholder="0" value={value} onChange={(e) => setValue(e.target.value)} />}</div>
        </>}
      </section>

      <section><h3><i>5</i>What should we tell them?</h3>
        <Switch label="Send a notification" checked={notify} onChange={setNotify} />
        <Field label="Title (optional)"><input maxLength={200} placeholder={cat.design?.program_name} value={title} onChange={(e) => setTitle(e.target.value)} /></Field>
        <MessageBox value={message} onChange={setMessage} names={{ level: cat.level_label, points: cat.points_label }} fields={lines(fields)} />
      </section>

      <section><h3><i>6</i>Name this rule</h3><input aria-label="Rule name" maxLength={80} placeholder="Deal approved" value={name} onChange={(e) => setName(e.target.value)} /></section>
    </div>
    <aside className="rule-side">
      <small>{pass ? 'Your live pass after this rule, with a sample customer' : 'Publish your pass to see it here'}</small>
      {pass && <div className="rule-pass"><div><PassPreview design={pass} /></div></div>}
      {(notify || message) && <div className="lock"><small>{notify ? 'On the lock screen' : 'Inside the pass, no notification'}</small><LockCard title={words(title) || cat.design?.program_name || ''} message={words(message)} /></div>}
    </aside></div>
    <div className="rule-foot"><ErrorNote>{error}</ErrorNote><div className="actions"><button type="button" className="btn" onClick={onClose}>Cancel</button><button className="btn primary" disabled={busy}>{busy ? 'Saving...' : 'Save rule'}</button></div></div>
  </form></Dialog>
}
