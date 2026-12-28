import { useEffect, useState, type FormEvent } from 'react'
import { Plus } from 'lucide-react'
import { api, type Automations, type Endpoint, type EndpointIn, type Rule, type TestFire } from '../api'
import { CopyButton, day, Dialog, ErrorNote, errorText, Field, Switch, Tag } from '../ui'
import { EXAMPLE, lost, readSample, sentence } from './automationParts'
import CrmPanel from './CrmPanel'
import RuleEditor from './RuleEditor'

const NOT_BUILT: Record<string, string> = {
  no_level_match: 'the value sent is not one you listed in the rule', value_not_a_number: 'the field it reads is not a number', value_out_of_range: 'the number is too big or below zero',
}

function TestDialog({ endpoint, sample, onSample, stage, points, onClose }: { endpoint: Endpoint; sample: string; onSample: (s: string) => void; stage: string; points: string; onClose: () => void }) {
  const [res, setRes] = useState<TestFire | null>(null), [error, setError] = useState(''), [busy, setBusy] = useState(false)
  const run = async (e: FormEvent) => {
    e.preventDefault(); setError(''); setRes(null)
    const payload = readSample(sample)
    if (!payload) return setError('This is not valid JSON. Check for a missing quote or comma.')
    setBusy(true)
    try { setRes(await api.testFire(endpoint.id, payload)) } catch (x) { setError(errorText(x)) } finally { setBusy(false) }
  }
  const who = res && typeof res.member === 'object' ? res.member : null, ch = res?.change
  return <Dialog title={`Test ${endpoint.name || 'webhook'}`} onClose={onClose}><form onSubmit={(e) => void run(e)}>
    <Field label="Example from your system" hint="Use the email or ID of a real customer of yours. This is only a check: nothing is sent and no pass changes."><textarea rows={8} className="mono" spellCheck={false} value={sample} onChange={(e) => { onSample(e.target.value); setRes(null) }} /></Field>
    <ErrorNote>{error}</ErrorNote>
    {res && <div className="test-result" role="status">
      {!res.matched_rule ? <p><b>No rule would run.</b> None of your rules that are on match this example.</p>
        : res.reason === 'no_member' ? <p><b>{res.matched_rule}</b> would run, but no customer matches. Check that they are in your Customers tab.</p>
          : !who ? <p><b>{res.matched_rule}</b> would run, but cannot change the pass: {NOT_BUILT[res.reason ?? ''] ?? res.detail ?? res.reason}.</p>
            : <ul className="how"><li>Rule: <b>{res.matched_rule}</b></li><li>Customer: <b>{who.name}</b> ({who.email})</li>
              <li>Pass: {ch?.kind === 'level' ? <>{stage} becomes <b>{ch.level}</b></> : ch?.kind === 'set' ? <>{points} becomes <b>{ch.value}</b></> : ch?.kind === 'add' ? <><b>{ch.value}</b> added to {points}</> : 'no change'}</li>
              {res.message && <li>Message: {res.message}</li>}
              <li>{res.would_fire ? <Tag tone="good">Would notify</Tag> : !res.notify ? <Tag>Quiet, the rule does not notify</Tag> : (res.notified_today ?? 0) >= (res.cap ?? 3) ? <Tag tone="warn">Limit reached, {res.notified_today} of {res.cap} today</Tag> : !res.on_phone ? <Tag tone="warn">No notification, they have not added the pass yet</Tag> : <Tag tone="warn">Their notifications are off</Tag>}</li></ul>}
    </div>}
    <div className="actions"><button type="button" className="btn" onClick={onClose}>Close</button><button className="btn primary" disabled={busy}>{busy ? 'Checking...' : 'Run test'}</button></div>
  </form></Dialog>
}

function NameDialog({ endpoint, onSave, onClose }: { endpoint?: Endpoint; onSave: (name: string) => Promise<void>; onClose: () => void }) {
  const [name, setName] = useState(endpoint?.name ?? ''), [error, setError] = useState(''), [busy, setBusy] = useState(false)
  return <Dialog title={endpoint ? 'Rename webhook' : 'Add a webhook'} onClose={onClose}><form onSubmit={async (e) => { e.preventDefault(); setBusy(true); try { await onSave(name.trim()) } catch (x) { setError(errorText(x)); setBusy(false) } }}>
    <Field label="Name" hint="The system it connects to, so you can tell them apart."><input required maxLength={80} placeholder="Salesforce" value={name} onChange={(e) => setName(e.target.value)} /></Field>
    <ErrorNote>{error}</ErrorNote>
    <div className="actions"><button type="button" className="btn" onClick={onClose}>Cancel</button><button className="btn primary" disabled={busy || !name.trim()}>{endpoint ? 'Save' : 'Add webhook'}</button></div>
  </form></Dialog>
}

type Open = { kind: 'rule'; ep: Endpoint; rule?: Rule } | { kind: 'test' | 'secret' | 'rename'; ep: Endpoint } | { kind: 'add' } | { kind: 'delete'; what: string; note: string; run: () => Promise<unknown> }

export default function AutomationsPage() {
  const [data, setData] = useState<Automations | null>(null), [error, setError] = useState('')
  const [open, setOpen] = useState<Open | null>(null), [busy, setBusy] = useState(false)
  const [cap, setCap] = useState(''), [samples, setSamples] = useState<Record<number, string>>({})

  const load = async () => { const d = await api.automations(); setData(d); setCap(String(d.settings.notify_cap)) }
  useEffect(() => { load().catch((e) => setError(errorText(e))) }, [])
  const run = async (f: () => Promise<unknown>) => { setBusy(true); setError(''); try { await f(); await load() } catch (e) { setError(errorText(e)) } finally { setBusy(false) } }
  const close = () => setOpen(null)

  if (!data) return <main className="page"><h1>Automations</h1><ErrorNote>{error}</ErrorNote>{!error && <p className="muted" aria-busy="true">Loading...</p>}</main>
  const cat = data.catalog, limit = data.settings.notify_cap
  const change = (ep: Endpoint, patch: Partial<EndpointIn>) => api.updateEndpoint(ep.id, { name: ep.name, enabled: ep.enabled, reject_on_limit: ep.reject_on_limit, idempotency_path: ep.idempotency_path, ...patch })
  const sampleFor = (ep: Endpoint) => ({ sample: samples[ep.id] ?? EXAMPLE, onSample: (s: string) => setSamples({ ...samples, [ep.id]: s }) })

  return <main className="page">
    <div className="page-head"><h1>Automations</h1>{!!data.endpoints.length && <button className="btn primary" onClick={() => setOpen({ kind: 'add' })}><Plus size={16} />Add webhook</button>}</div>
    <p className="lead">Update a customer's pass by itself when something changes in your CRM or n8n.</p>
    <ol className="how-steps">
      <li><i>1</i><b>Your system calls us</b><p>A deal changes status, so your CRM or n8n sends the details to your webhook.</p></li>
      <li><i>2</i><b>A rule decides what to do</b><p>You choose what to look for, which customer it is and what should change.</p></li>
      <li><i>3</i><b>Their pass updates</b><p>That one customer's pass changes and, if you want, their phone shows a notification.</p></li>
    </ol>
    <p className="info-note"><b>We match customers by email.</b> When someone scans your QR code, your sign-up page asks for their email, so your system can use that same email to update their pass. If they may use a different email in your CRM, create their pass link with your own customer ID instead, using the sign-up address under Connection details.</p>
    {!cat.published && <p className="warn-note">Publish your pass in Design studio before you add rules, so there is a pass to update.</p>}
    <ErrorNote>{error}</ErrorNote>

    {!data.endpoints.length && <div className="empty stack"><div><b>No webhooks yet</b><p className="muted">A webhook is a private web address your system calls. Add one for each system you connect.</p></div><div><button className="btn primary" onClick={() => setOpen({ kind: 'add' })}><Plus size={16} />Add webhook</button></div></div>}

    {data.endpoints.map((ep) => {
      const rules = data.rules.filter((r) => r.endpoint_id === ep.id)
      return <section key={ep.id} className="panel" aria-label={ep.name}>
        <header className="hook-head">
          <div><h2>{ep.name || 'Webhook'}</h2><small>{ep.last_called_at ? `Last called ${day(ep.last_called_at)}` : 'Not called yet'}</small></div>
          <div className="hook-tools"><Switch label={ep.enabled ? 'On' : 'Off'} checked={ep.enabled} onChange={(enabled) => void run(() => change(ep, { enabled }))} />
            <button className="btn" disabled={!rules.length} onClick={() => setOpen({ kind: 'test', ep })}>Test</button><button className="btn primary" disabled={!cat.published} onClick={() => setOpen({ kind: 'rule', ep })}><Plus size={16} />Add rule</button></div>
        </header>
        {!rules.length ? <p className="muted">No rules yet, so calls to this webhook change nothing.</p> : <>
          <ul className="rule-list">{rules.map((r) => { const gone = lost(r.config, cat); return <li key={r.id} data-off={!r.enabled || undefined}>
            <div><b>{r.name || 'Rule'}</b><p>{sentence(r.config, cat)}</p>{!!gone.length && <Tag tone="bad">{gone.join(', ')} is no longer on your pass. Edit this rule</Tag>}</div>
            <div className="hook-tools"><Switch label={r.enabled ? 'On' : 'Off'} checked={r.enabled} onChange={(enabled) => void run(() => api.updateRule(r.id, { name: r.name, position: r.position, enabled, config: r.config }))} />
              <button className="btn" onClick={() => setOpen({ kind: 'rule', ep, rule: r })}>Edit</button><button className="btn quiet" onClick={() => setOpen({ kind: 'delete', what: r.name || 'this rule', note: 'It stops running straight away.', run: () => api.deleteRule(r.id) })}>Delete</button></div>
          </li> })}</ul>
          {rules.length > 1 && <small>Checked from top to bottom. Only the first rule that matches runs.</small>}
        </>}

        <details className="connect" open={!ep.last_called_at || undefined}><summary>Connection details</summary><div>
          <div className="field"><span>Update address</span><small>Your system sends a POST here when something changes.</small><div className="copy-line"><code>{ep.url}</code><CopyButton text={ep.url} label="Copy" /></div></div>
          <div className="field"><span>Sign-up address</span><small>Send a POST here when someone signs up. It answers with install_url, their own pass link. Send them to it.</small><div className="copy-line"><code>{ep.url}/member</code><CopyButton text={`${ep.url}/member`} label="Copy" /></div>
            <pre>{'{ "external_id": "their ID in your CRM", "email": "jordan@example.com", "first_name": "Jordan" }'}</pre></div>
          <div className="field"><span>Secret</span><small>Both addresses need this header: Authorization: Bearer your-secret</small><div><button className="btn" onClick={() => setOpen({ kind: 'secret', ep })}>Get a new secret</button></div></div>
          <Switch label={`Refuse the call when a pass already had ${limit} notifications in 24 hours`} checked={ep.reject_on_limit} onChange={(reject_on_limit) => void run(() => change(ep, { reject_on_limit }))} />
          <small>{ep.reject_on_limit ? 'Nothing changes and your system gets error 429, so it knows.' : 'The pass still updates, but the customer is not notified.'}</small>
          <div className="actions start"><button className="btn" onClick={() => setOpen({ kind: 'rename', ep })}>Rename</button><button className="btn quiet" onClick={() => setOpen({ kind: 'delete', what: ep.name || 'this webhook', note: `Its address stops working and its rules (${rules.length}) are deleted too.`, run: () => api.deleteEndpoint(ep.id) })}>Delete webhook</button></div>
        </div></details>
      </section>
    })}

    <CrmPanel crm={data.crm} onChange={load} />

    <section className="panel"><div><h2>Notification limit</h2><p className="muted">The most notifications one pass can get in 24 hours. Google allows {data.settings.google_ceiling}.</p></div>
      <form className="cap-row" onSubmit={(e) => { e.preventDefault(); void run(() => api.setNotifyCap(Number(cap))) }}><input type="number" required min={1} max={10} aria-label="Notifications per pass in 24 hours" value={cap} onChange={(e) => setCap(e.target.value)} /><button className="btn" disabled={busy || cap === String(limit)}>Save</button>
        {Number(cap) > data.settings.google_ceiling && <Tag tone="warn">Google may drop the extra ones</Tag>}</form></section>

    {open?.kind === 'rule' && <RuleEditor cat={cat} rule={open.rule} {...sampleFor(open.ep)} onClose={close} onSave={async (name, config) => {
      if (open.rule) await api.updateRule(open.rule.id, { name, position: open.rule.position, enabled: open.rule.enabled, config })
      else await api.createRule(open.ep.id, { name, config })
      close(); await load()
    }} />}
    {open?.kind === 'test' && <TestDialog endpoint={open.ep} {...sampleFor(open.ep)} stage={cat.level_label} points={cat.points_label} onClose={close} />}
    {open?.kind === 'add' && <NameDialog onClose={close} onSave={async (name) => { const ep = await api.createEndpoint({ name }); setOpen({ kind: 'secret', ep }); await load() }} />}
    {open?.kind === 'rename' && <NameDialog endpoint={open.ep} onClose={close} onSave={async (name) => { await change(open.ep, { name }); close(); await load() }} />}
    {open?.kind === 'delete' && <Dialog title={`Delete ${open.what}?`} onClose={close}><p>{open.note} This cannot be undone.</p><div className="actions"><button className="btn" onClick={close}>Cancel</button><button className="btn danger" disabled={busy} onClick={() => void run(open.run).then(close)}>Delete</button></div></Dialog>}
    {open?.kind === 'secret' && <Dialog title={open.ep.secret ? 'Copy your secret' : 'Get a new secret?'} onClose={close}>{open.ep.secret ? <>
      <p>Put this in the system that calls the webhook, as the header <code>Authorization: Bearer</code> followed by the secret. We only show it once.</p>
      <div className="copy-line"><code className="mono">{open.ep.secret}</code><CopyButton text={open.ep.secret} label="Copy" /></div>
      <div className="actions"><button className="btn primary" onClick={close}>Done</button></div>
    </> : <><p>We cannot show the old secret again. A new one replaces it, and your system cannot call this webhook until you put the new one in.</p><ErrorNote>{error}</ErrorNote>
      <div className="actions"><button className="btn" onClick={close}>Cancel</button><button className="btn primary" disabled={busy} onClick={() => void run(async () => setOpen({ kind: 'secret', ep: await api.rotateSecret(open.ep.id) }))}>Get a new secret</button></div></>}
    </Dialog>}
  </main>
}
