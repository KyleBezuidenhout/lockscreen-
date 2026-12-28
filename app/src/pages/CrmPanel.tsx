import { useState, type FormEvent } from 'react'
import { api, type Crm } from '../api'
import { CopyButton, day, Dialog, ErrorNote, errorText, Field, Switch, Tag } from '../ui'

const SAMPLE = `{
  "event": "pass.added",
  "has_pass": true,
  "customer": { "external_id": "their ID in your CRM", "email": "jordan@example.com", "first_name": "Jordan", "last_name": "Lee" }
}`
const people = (n: number) => `${n} ${n === 1 ? 'person' : 'people'}`

/** Tells the client's own system who has the pass, so it only has to call us about those people. */
export default function CrmPanel({ crm, onChange }: { crm: Crm | null; onChange: () => Promise<void> }) {
  const [open, setOpen] = useState<'address' | 'secret' | 'all' | 'delete' | null>(null)
  const [url, setUrl] = useState(''), [secret, setSecret] = useState(''), [busy, setBusy] = useState(false)
  const [error, setError] = useState(''), [result, setResult] = useState<{ ok: boolean; text: string } | null>(null)
  const run = async (f: () => Promise<unknown>) => {
    setBusy(true); setError(''); setResult(null)
    try { await f(); await onChange() } catch (e) { setError(errorText(e)) } finally { setBusy(false) }
  }
  const show = (what: typeof open) => { setError(''); setResult(null); setSecret(''); setUrl(crm?.url ?? ''); setOpen(what) }
  const save = (e: FormEvent) => { e.preventDefault(); void run(async () => {
    const r = await api.saveCrm(url.trim(), crm?.enabled ?? true)
    setSecret(r.secret ?? ''); setOpen(r.secret ? 'secret' : null)
  }) }
  const test = () => run(async () => {
    const r = await api.testCrm()
    setResult({ ok: r.ok, text: r.ok ? 'Your system accepted the test customer, Jordan Test.' : `The test did not get through: ${r.error}.` })
  })

  return <section className="panel" aria-label="Tell your CRM who has a pass">
    <header className="hook-head">
      <div><h2>Tell your CRM who has a pass</h2><small>{!crm ? 'Not connected' : crm.last_sent_at ? `Last sent ${day(crm.last_sent_at)}` : 'Nothing sent yet'}</small></div>
      <div className="hook-tools">{crm ? <><Switch label={crm.enabled ? 'On' : 'Off'} checked={crm.enabled} onChange={(on) => void run(() => api.saveCrm(crm.url, on))} /><button className="btn" disabled={busy} onClick={() => void test()}>Send a test</button></>
        : <button className="btn primary" onClick={() => show('address')}>Connect</button>}</div>
    </header>
    <p className="muted">When someone adds or removes your pass, we send their email and customer ID to your system. Tag those people there, and only call us about them. You never have to share anyone else.</p>
    {!open && <ErrorNote>{error}</ErrorNote>}
    {result && <div role="status"><Tag tone={result.ok ? 'good' : 'bad'}>{result.text}</Tag></div>}
    {crm && (crm.waiting > 0 || crm.failed > 0) && <div className="cap-row"><Tag tone={crm.failed ? 'bad' : crm.error ? 'warn' : undefined}>
      {crm.failed ? `${crm.failed} could not be sent` : `${crm.waiting} waiting to be sent`}{crm.error && `: ${crm.error}`}</Tag>
      {crm.error && <button className="btn" disabled={busy || !crm.enabled} onClick={() => void run(api.retryCrm)}>Try again now</button>}</div>}

    {crm && <details className="connect"><summary>Connection details</summary><div>
      <div className="field"><span>Your address</span><small>We send a POST here each time.</small><div className="copy-line"><code>{crm.url}</code><button className="btn" onClick={() => show('address')}>Change</button></div></div>
      <div className="field"><span>What we send</span><small>event is pass.added or pass.removed. If your system is down we keep trying for about a day.</small><pre>{SAMPLE}</pre></div>
      <div className="field"><span>Secret</span><small>Every call has this header, so your system can check it is us: Authorization: Bearer your-secret</small><div><button className="btn" onClick={() => show('secret')}>Get a new secret</button></div></div>
      <div className="actions start"><button className="btn" disabled={!crm.have_pass || !crm.enabled} onClick={() => show('all')}>Send everyone who has it now ({crm.have_pass})</button><button className="btn quiet" onClick={() => show('delete')}>Disconnect</button></div>
    </div></details>}

    {open === 'address' && <Dialog title={crm ? 'Change the address' : 'Connect your CRM'} onClose={() => setOpen(null)}><form onSubmit={save}>
      <Field label="Address to send to" hint="In n8n, add a Webhook node set to POST and paste its Production URL here. Zapier and most CRMs give you one too."><input required type="url" placeholder="https://" maxLength={2000} value={url} onChange={(e) => setUrl(e.target.value)} /></Field>
      <ErrorNote>{error}</ErrorNote>
      <div className="actions"><button type="button" className="btn" onClick={() => setOpen(null)}>Cancel</button><button className="btn primary" disabled={busy || !url.trim()}>{crm ? 'Save' : 'Connect'}</button></div>
    </form></Dialog>}
    {open === 'secret' && <Dialog title={secret ? 'Copy your secret' : 'Get a new secret?'} onClose={() => setOpen(null)}>{secret ? <>
      <p>We send this with every call, as the header <code>Authorization: Bearer</code> followed by the secret. Set your system to refuse calls without it. We only show it once.</p>
      <div className="copy-line"><code className="mono">{secret}</code><CopyButton text={secret} label="Copy" /></div>
      <div className="actions"><button className="btn primary" onClick={() => setOpen(null)}>Done</button></div></>
      : <><p>The new one is used straight away, so if your system checks the secret, update it there too.</p><ErrorNote>{error}</ErrorNote>
        <div className="actions"><button className="btn" onClick={() => setOpen(null)}>Cancel</button><button className="btn primary" disabled={busy} onClick={() => void run(async () => setSecret((await api.rotateCrmSecret()).secret ?? ''))}>Get a new secret</button></div></>}</Dialog>}
    {open === 'all' && crm && <Dialog title={`Send ${people(crm.have_pass)}?`} onClose={() => setOpen(null)}><p>Your system gets one call for each person who has the pass now, including anyone we already sent. Use this once after connecting, so it can tag them.</p><ErrorNote>{error}</ErrorNote>
      <div className="actions"><button className="btn" onClick={() => setOpen(null)}>Cancel</button><button className="btn primary" disabled={busy} onClick={() => void run(async () => { await api.sendAllCrm(); setOpen(null) })}>Send</button></div></Dialog>}
    {open === 'delete' && <Dialog title="Disconnect your CRM?" onClose={() => setOpen(null)}><p>It stops hearing about new and removed passes. Anything still waiting is not sent.</p><ErrorNote>{error}</ErrorNote>
      <div className="actions"><button className="btn" onClick={() => setOpen(null)}>Cancel</button><button className="btn danger" disabled={busy} onClick={() => void run(async () => { await api.deleteCrm(); setOpen(null) })}>Disconnect</button></div></Dialog>}
  </section>
}
