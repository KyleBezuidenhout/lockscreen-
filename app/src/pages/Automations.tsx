import { useEffect, useState } from 'react'
import { api, type Automations, type Catalog, type Endpoint, type Rule, type RuleConfig, type TestFire } from '../api'
import { CopyButton, Dialog, ErrorNote, errorText, Field, Switch, Tag } from '../ui'

const BLANK: RuleConfig = { match: [{ path: '', op: 'equals', value: '' }], identify: { path: '', by: 'email' },
  change: { kind: 'level', from_path: '', map: {}, level: '', value: 0 }, title: '', message: '', notify: true }

function RuleEditor({ cat, rule, onSave, onClose }: { cat: Catalog; rule: RuleConfig; onSave: (c: RuleConfig, name: string) => Promise<void>; onClose: () => void; name?: string }) {
  const [c, setC] = useState<RuleConfig>(structuredClone(rule))
  const [name, setName] = useState('')
  const [error, setError] = useState(''), [busy, setBusy] = useState(false)
  const set = (patch: Partial<RuleConfig>) => setC({ ...c, ...patch })
  const needsValue = (op: string) => !['exists', 'missing'].includes(op)
  const mapRows = Object.entries(c.change.map ?? {})

  const save = async () => {
    setBusy(true); setError('')
    try { await onSave(c, name) } catch (e) { setError(errorText(e)); setBusy(false) }
  }

  return <Dialog title="Rule" wide onClose={onClose}>
    <div className="stack">
      <Field label="Name"><input value={name} onChange={(e) => setName(e.target.value)} placeholder="Deal approved" /></Field>

      <fieldset><legend>When this comes in</legend>
        {c.match.map((m, i) => <div key={i} className="cond-row">
          <input placeholder="field, e.g. deal.status" value={m.path} onChange={(e) => { const match = [...c.match]; match[i] = { ...m, path: e.target.value }; set({ match }) }} />
          <select value={m.op} onChange={(e) => { const match = [...c.match]; match[i] = { ...m, op: e.target.value }; set({ match }) }}>
            {cat.match_ops.map(([id, label]) => <option key={id} value={id}>{label}</option>)}
          </select>
          {needsValue(m.op) && <input placeholder="value" value={String(m.value ?? '')} onChange={(e) => { const match = [...c.match]; match[i] = { ...m, value: e.target.value }; set({ match }) }} />}
          <button className="btn quiet" onClick={() => set({ match: c.match.filter((_, j) => j !== i) })}>Remove</button>
        </div>)}
        <button className="btn" onClick={() => set({ match: [...c.match, { path: '', op: 'equals', value: '' }] })}>Add condition</button>
        <p className="muted">All conditions must be true. Leave empty to fire on every call.</p>
      </fieldset>

      <fieldset><legend>Which customer it's about</legend>
        <div className="cond-row">
          <select value={c.identify.by} onChange={(e) => set({ identify: { ...c.identify, by: e.target.value as RuleConfig['identify']['by'] } })}>
            {cat.identify_by.map(([id, label]) => <option key={id} value={id}>{label}</option>)}
          </select>
          <span className="muted">from field</span>
          <input placeholder="e.g. lead.email" value={c.identify.path} onChange={(e) => set({ identify: { ...c.identify, path: e.target.value } })} />
        </div>
      </fieldset>

      <fieldset><legend>What changes on the pass</legend>
        <select value={c.change.kind} onChange={(e) => set({ change: { ...c.change, kind: e.target.value as RuleConfig['change']['kind'] } })}>
          {cat.change_kinds.map(([id, label]) => <option key={id} value={id}>{label}</option>)}
        </select>
        {c.change.kind === 'level' && <div className="stack-s indent">
          <label className="radio"><input type="radio" checked={!c.change.from_path} onChange={() => set({ change: { ...c.change, from_path: '' } })} /> Always set to
            <select disabled={!!c.change.from_path} value={c.change.level ?? ''} onChange={(e) => set({ change: { ...c.change, level: e.target.value } })}>
              <option value="">Choose {cat.level_label.toLowerCase()}</option>{cat.levels.map((l) => <option key={l} value={l}>{l}</option>)}
            </select>
          </label>
          <label className="radio"><input type="radio" checked={!!c.change.from_path} onChange={() => set({ change: { ...c.change, from_path: c.change.from_path || 'status' } })} /> Map from a field</label>
          {!!c.change.from_path && <div className="indent stack-s">
            <input placeholder="field to read, e.g. deal.status" value={c.change.from_path} onChange={(e) => set({ change: { ...c.change, from_path: e.target.value } })} />
            {mapRows.map(([from, to], i) => <div key={i} className="cond-row">
              <input placeholder="incoming value" value={from} onChange={(e) => { const map: Record<string, string> = {}; mapRows.forEach(([f, t], j) => { map[j === i ? e.target.value : f] = t }); set({ change: { ...c.change, map } }) }} />
              <span className="muted">&rarr;</span>
              <select value={to} onChange={(e) => { const map = { ...c.change.map }; map[from] = e.target.value; set({ change: { ...c.change, map } }) }}>
                <option value="">Choose {cat.level_label.toLowerCase()}</option>{cat.levels.map((l) => <option key={l} value={l}>{l}</option>)}
              </select>
              <button className="btn quiet" onClick={() => { const map = { ...c.change.map }; delete map[from]; set({ change: { ...c.change, map } }) }}>Remove</button>
            </div>)}
            <button className="btn" onClick={() => set({ change: { ...c.change, map: { ...c.change.map, '': '' } } })}>Add mapping</button>
          </div>}
        </div>}
        {(c.change.kind === 'set' || c.change.kind === 'add') && <div className="cond-row indent">
          <input type="number" placeholder={cat.points_label} value={c.change.value ?? 0} onChange={(e) => set({ change: { ...c.change, value: Number(e.target.value), from_path: '' } })} />
          <span className="muted">or read from field</span>
          <input placeholder="e.g. order.points" value={c.change.from_path ?? ''} onChange={(e) => set({ change: { ...c.change, from_path: e.target.value } })} />
        </div>}
      </fieldset>

      <fieldset><legend>Message</legend>
        <Switch label="Send a notification (otherwise it updates quietly)" checked={c.notify} onChange={(notify) => set({ notify })} />
        <input placeholder="Title (optional)" value={c.title} onChange={(e) => set({ title: e.target.value })} />
        <textarea rows={2} placeholder="Hi {first_name}, your deal is {level}" value={c.message} onChange={(e) => set({ message: e.target.value })} />
        <p className="muted">Member tokens: {cat.member_tokens.map((t) => `{${t}}`).join(' ')}. Pull from the incoming data with {'{{path}}'}, e.g. {'{{deal.owner}}'}.</p>
      </fieldset>

      <ErrorNote>{error}</ErrorNote>
      <div className="actions"><button className="btn" onClick={onClose}>Cancel</button><button className="btn primary" disabled={busy} onClick={() => void save()}>Save rule</button></div>
    </div>
  </Dialog>
}

function TestDialog({ endpoint, onClose }: { endpoint: Endpoint; onClose: () => void }) {
  const [text, setText] = useState('{\n  "deal": { "status": "Approved", "id": "D-1" },\n  "lead": { "email": "customer@example.com" }\n}')
  const [res, setRes] = useState<TestFire | null>(null), [error, setError] = useState('')
  const run = async () => {
    setError(''); setRes(null)
    try { setRes(await api.testFire(endpoint.id, JSON.parse(text))) } catch (e) { setError(e instanceof SyntaxError ? 'That is not valid JSON' : errorText(e)) }
  }
  return <Dialog title={`Test ${endpoint.name || 'webhook'}`} wide onClose={onClose}>
    <p className="muted">Paste a sample of what your system would send. Nothing is sent or changed.</p>
    <textarea rows={8} className="mono" value={text} onChange={(e) => setText(e.target.value)} />
    <div className="actions"><button className="btn primary" onClick={() => void run()}>Run test</button></div>
    <ErrorNote>{error}</ErrorNote>
    {res && <div className="test-result">
      {!res.matched_rule ? <p>No rule matched this payload.</p>
        : !res.member || typeof res.member === 'string' ? <p>Rule <b>{res.matched_rule}</b> matched, but {res.reason === 'no_member' ? 'no customer was found' : `could not build an update (${res.reason})`}.</p>
          : <ul className="how">
            <li>Rule <b>{res.matched_rule}</b> matched</li>
            <li>Customer: <b>{res.member.name}</b> ({res.member.email})</li>
            <li>Change: {res.change?.kind === 'level' ? `set status to ${res.change.level}` : res.change?.kind === 'none' ? 'message only' : `${res.change?.kind} ${res.change?.value}`}</li>
            {res.message && <li>Message: &ldquo;{res.message}&rdquo;</li>}
            <li>Would notify: <Tag tone={res.would_fire ? 'good' : 'warn'}>{res.would_fire ? 'yes' : `no (${res.notified_today}/${res.cap} used today)`}</Tag></li>
          </ul>}
    </div>}
  </Dialog>
}

export default function AutomationsPage() {
  const [data, setData] = useState<Automations | null>(null), [error, setError] = useState('')
  const [editing, setEditing] = useState<{ endpoint: Endpoint; rule?: Rule } | null>(null)
  const [testing, setTesting] = useState<Endpoint | null>(null)
  const [reveal, setReveal] = useState<Endpoint | null>(null)
  const [cap, setCap] = useState(3)

  const load = () => api.automations().then((d) => { setData(d); setCap(d.settings.notify_cap) }).catch((e) => setError(errorText(e)))
  useEffect(() => { void load() }, [])
  const run = async (f: () => Promise<unknown>) => { setError(''); try { await f(); await load() } catch (e) { setError(errorText(e)) } }

  const addEndpoint = () => run(async () => { const ep = await api.createEndpoint({ name: 'New webhook' }); setReveal(ep) })
  const saveRule = (endpoint: Endpoint, existing?: Rule) => async (config: RuleConfig, name: string) => {
    if (existing) await api.updateRule(existing.id, { name: name || existing.name, config })
    else await api.createRule(endpoint.id, { name: name || 'Rule', config })
    setEditing(null); await load()
  }

  if (!data) return <main className="page"><h1>Automations</h1><ErrorNote>{error}</ErrorNote>{!error && <p className="muted" aria-busy="true">Loading...</p>}</main>
  const cat = data.catalog

  return <main className="page">
    <h1>Automations</h1>
    <p className="lead">Give your CRM, Salesforce or n8n a webhook. When a status changes, we update the right customer's pass and, if you want, notify them.</p>
    <ErrorNote>{error}</ErrorNote>

    <div className="info-note">
      <b>How to tie a pass to a customer.</b> For updates that are specific to one customer on a trigger (e.g. "deal approved"), you must capture who they are <b>when they sign up</b> — call the provisioning URL below as they apply, store the ID you send, and send them to the install link it returns. A single shared QR code can't do this: everyone who scans it is anonymous, so a later status change has no one to land on. A shared QR is only for building an open, newsletter-style list where you don't need to know who's who.
    </div>

    {!cat.published && <p className="warn-note">Publish your pass design first so updates have somewhere to land.</p>}

    <section className="panel">
      <h2>Notifications per pass</h2>
      <p className="muted">Most notifying pushes one pass can get in 24 hours. Over this, updates still apply but go in quietly.</p>
      <div className="cond-row">
        <input type="number" min={1} max={10} value={cap} onChange={(e) => setCap(Number(e.target.value))} />
        <button className="btn primary" onClick={() => void run(() => api.setNotifyCap(cap))}>Save</button>
        {cap > data.settings.google_ceiling && <Tag tone="warn">Above {data.settings.google_ceiling}: Google may bounce the extra ones on Android</Tag>}
      </div>
    </section>

    <div className="section-head"><h2>Webhooks</h2><button className="btn primary" onClick={() => void addEndpoint()}>Add webhook</button></div>
    {!data.endpoints.length && <p className="muted">No webhooks yet. Add one to get a URL and secret for your system.</p>}

    {data.endpoints.map((ep) => {
      const rules = data.rules.filter((r) => r.endpoint_id === ep.id)
      return <section key={ep.id} className="panel">
        <header className="ep-head">
          <span><b>{ep.name || 'Webhook'}</b> {!ep.enabled && <Tag tone="bad">off</Tag>} {ep.reject_on_limit ? <Tag>rejects over cap</Tag> : <Tag tone="warn">quiet over cap</Tag>}</span>
          <span className="row-actions">
            <Switch label="On" checked={ep.enabled} onChange={(enabled) => void run(() => api.updateEndpoint(ep.id, { name: ep.name, enabled, reject_on_limit: ep.reject_on_limit, idempotency_path: ep.idempotency_path }))} />
            <button className="btn" onClick={() => setTesting(ep)}>Test</button>
            <button className="btn" onClick={() => setReveal(ep)}>Secret</button>
            <button className="btn quiet" onClick={() => void run(() => api.deleteEndpoint(ep.id))}>Delete</button>
          </span>
        </header>
        <Field label="Update URL" hint="Your CRM posts status changes here; the rules below decide what happens.">
          <div className="copy-line"><code>{ep.url}</code><CopyButton text={ep.url} label="Copy URL" /></div>
        </Field>
        <Field label="Provisioning URL" hint="Call this when a lead signs up (POST { external_id, email, first_name }); it returns install_url, the customer's personal pass link to redirect them to.">
          <div className="copy-line"><code>{ep.url}/member</code><CopyButton text={`${ep.url}/member`} label="Copy URL" /></div>
        </Field>
        <label className="inline"><Switch label="Reject when over the daily cap (so your workflow sees it did not fire)" checked={ep.reject_on_limit} onChange={(reject_on_limit) => void run(() => api.updateEndpoint(ep.id, { name: ep.name, enabled: ep.enabled, reject_on_limit, idempotency_path: ep.idempotency_path }))} /></label>

        <div className="section-head"><h3>Rules</h3><button className="btn" disabled={!cat.published} onClick={() => setEditing({ endpoint: ep })}>Add rule</button></div>
        {!rules.length ? <p className="muted">No rules. The webhook will accept calls but do nothing until you add one.</p>
          : <ul className="rule-list">{rules.map((r) => <li key={r.id}>
            <span><b>{r.name}</b> {!r.enabled && <Tag tone="bad">off</Tag>} <small className="muted">{r.config.notify ? 'notifies' : 'quiet'}{r.config.change.kind !== 'none' ? `, ${r.config.change.kind}` : ''}</small></span>
            <span className="row-actions"><button className="btn quiet" onClick={() => setEditing({ endpoint: ep, rule: r })}>Edit</button><button className="btn quiet" onClick={() => void run(() => api.deleteRule(r.id))}>Delete</button></span>
          </li>)}</ul>}
      </section>
    })}

    {editing && <RuleEditor cat={cat} rule={editing.rule?.config ?? BLANK} onClose={() => setEditing(null)} onSave={saveRule(editing.endpoint, editing.rule)} />}
    {testing && <TestDialog endpoint={testing} onClose={() => setTesting(null)} />}
    {reveal && <Dialog title="Webhook secret" onClose={() => setReveal(null)}>
      {reveal.secret ? <>
        <p>Put this in your sender, as a bearer token <code>Authorization: Bearer …</code> or to sign the body (HMAC-SHA256, header <code>X-Signature: sha256=…</code>).</p>
        <div className="copy-line"><code className="secret">{reveal.secret}</code><CopyButton text={reveal.secret} label="Copy secret" /></div>
        <p className="muted">This is the only time it is shown. You can rotate it later if it leaks.</p>
      </> : <>
        <p>The secret is shown only once, when created. If you have lost it, rotate to get a new one (the old one stops working).</p>
        <button className="btn primary" onClick={() => void run(async () => { const ep = await api.rotateSecret(reveal.id); setReveal(ep) })}>Rotate secret</button>
      </>}
    </Dialog>}
  </main>
}
