import { useCallback, useEffect, useState, type FormEvent } from 'react'
import { Plus, Send } from 'lucide-react'
import { api, type Customer, type CustomerDetail, type PushJob } from '../api'
import { CopyButton, Dialog, ErrorNote, errorText, Field, Tag } from '../ui'

const when = (iso: string) => new Date(iso).toLocaleString(undefined, { day: 'numeric', month: 'short', hour: '2-digit', minute: '2-digit' })

export default function Customers() {
  const [rows, setRows] = useState<Customer[] | null>(null)
  const [picked, setPicked] = useState<number[]>([])
  const [adding, setAdding] = useState<{ email: string; first_name: string; last_name: string } | null>(null)
  const [open, setOpen] = useState<CustomerDetail | null>(null)
  const [sending, setSending] = useState(false), [message, setMessage] = useState(''), [result, setResult] = useState('')
  const [points, setPoints] = useState('')
  const [error, setError] = useState(''), [busy, setBusy] = useState(false)
  const load = useCallback(() => api.customers().then(setRows), [])
  useEffect(() => { load().catch((e) => setError(errorText(e))) }, [load])
  const run = async (fn: () => Promise<unknown>) => { setBusy(true); setError(''); try { await fn() } catch (e) { setError(errorText(e)) } finally { setBusy(false) } }

  const send = (ids: number[], text: string) => run(async () => {
    const { job_id } = await api.push(ids, text)
    let job: PushJob
    do { await new Promise((r) => setTimeout(r, 700)); job = await api.pushJob(job_id) } while (job.status === 'queued' || job.status === 'running')
    const n = (f: (e: PushJob['events'][number]) => boolean) => job.events.filter(f).length
    const updated = n((e) => e.action.endsWith('_loyaltyObject') && e.outcome === 'confirmed'), sent = n((e) => e.action === 'add_message_notify' && e.outcome === 'confirmed')
    const failed = job.events.find((e) => e.outcome === 'failed')
    setResult(job.status === 'error' ? 'The update stopped before it finished. Try again.' : `Google updated ${updated} of ${ids.length} ${ids.length === 1 ? 'pass' : 'passes'} and accepted ${sent} ${sent === 1 ? 'notification' : 'notifications'}.${failed ? ` Problem: ${failed.detail}` : ''}`)
    setSending(false); setMessage(''); setPicked([]); await load()
  })
  const pass = (c: CustomerDetail) => { const g = c.passes.google; return g?.google_removed_at ? <Tag tone="warn">Removed from phone</Tag> : g?.google_has_users ? <Tag tone="good">Saved on a phone</Tag> : <Tag>Not saved yet</Tag> }

  return <main className="page">
    <div className="page-head"><h1>Customers</h1><span className="actions"><button className="btn" disabled={!picked.length} onClick={() => { setError(''); setSending(true) }}><Send size={16} />Send update{picked.length ? ` (${picked.length})` : ''}</button><button className="btn primary" onClick={() => { setError(''); setAdding({ email: '', first_name: '', last_name: '' }) }}><Plus size={16} />Add customer</button></span></div>
    {!adding && !open && !sending && <ErrorNote>{error}</ErrorNote>}
    {result && <p className="note" role="status">{result}</p>}
    {rows && !rows.length && <div className="empty"><h2>No customers yet</h2><p className="muted">Add one, then share their pass link or QR code.</p></div>}
    {!!rows?.length && <div className="table-wrap"><table><thead><tr><th><input type="checkbox" aria-label="Select everyone" checked={picked.length === rows.length} onChange={(e) => setPicked(e.target.checked ? rows.map((r) => r.id) : [])} /></th><th>Customer</th><th>Level</th><th className="num">Points</th><th><span className="sr">Actions</span></th></tr></thead><tbody>
      {rows.map((c) => <tr key={c.id}><td><input type="checkbox" aria-label={`Select ${c.name}`} checked={picked.includes(c.id)} onChange={() => setPicked((p) => (p.includes(c.id) ? p.filter((x) => x !== c.id) : [...p, c.id]))} /></td><td><b>{c.name}</b><small>{c.email}{c.updates_suppressed && ' - notifications off'}</small></td><td>{c.tier}</td><td className="num">{c.points_balance.toLocaleString()}</td><td className="row-actions"><button className="btn" onClick={() => run(async () => { setPoints(''); setOpen(await api.customer(c.id)) })}>Open pass</button></td></tr>)}
    </tbody></table></div>}

    {adding && <Dialog title="Add a customer" onClose={() => setAdding(null)}><form onSubmit={(e: FormEvent) => { e.preventDefault(); run(async () => { const c = await api.addCustomer(adding); setAdding(null); await load(); setOpen(await api.customer(c.id)) }) }}>
      <Field label="Email"><input type="email" required autoFocus value={adding.email} onChange={(e) => setAdding({ ...adding, email: e.target.value })} /></Field>
      <div className="two"><Field label="First name"><input required maxLength={100} value={adding.first_name} onChange={(e) => setAdding({ ...adding, first_name: e.target.value })} /></Field><Field label="Last name"><input maxLength={100} value={adding.last_name} onChange={(e) => setAdding({ ...adding, last_name: e.target.value })} /></Field></div>
      <ErrorNote>{error}</ErrorNote><div className="actions"><button className="btn primary" disabled={busy}>Add customer</button></div></form></Dialog>}

    {sending && <Dialog title={`Update ${picked.length} ${picked.length === 1 ? 'pass' : 'passes'}`} onClose={() => setSending(false)}><form onSubmit={(e: FormEvent) => { e.preventDefault(); send(picked, message.trim()) }}>
      <Field label="Message" hint="Keep it about their pass or account. Google shows at most 3 notifications per pass a day."><textarea rows={3} required maxLength={300} autoFocus value={message} onChange={(e) => setMessage(e.target.value)} /></Field>
      <ErrorNote>{error}</ErrorNote><div className="actions"><button className="btn primary" disabled={busy}>{busy ? 'Sending...' : 'Send update'}</button></div></form></Dialog>}

    {open && <Dialog title={open.name} onClose={() => { setOpen(null); setError('') }}>
      <p>{pass(open)} <button className="text-btn" disabled={busy} onClick={() => run(async () => { await api.refreshGoogle(open.id); setOpen(await api.customer(open.id)) })}>Check again</button></p>
      {open.install.join_url && open.install.qr_svg ? <><img className="qr" src={open.install.qr_svg} alt={`QR code for ${open.name}'s pass`} /><div className="actions"><CopyButton text={open.install.join_url} label="Copy pass link" /></div></> : <ErrorNote>Phones cannot reach the platform yet, so there is no pass link.</ErrorNote>}
      <form className="inline" onSubmit={(e: FormEvent) => { e.preventDefault(); run(async () => { await api.addPoints(open.id, Number(points)); setPoints(''); await load(); setOpen(await api.customer(open.id)) }) }}><Field label={`Add points (now ${open.points_balance.toLocaleString()})`}><input type="number" min={1} max={1000000} step={1} required value={points} onChange={(e) => setPoints(e.target.value)} /></Field><button className="btn" disabled={busy}>Add</button></form>
      <ErrorNote>{error}</ErrorNote>
      {!!open.events.length && <details><summary>Delivery history</summary><ul className="events">{open.events.map((e) => <li key={e.id}><Tag tone={e.outcome === 'confirmed' ? 'good' : e.outcome === 'failed' ? 'bad' : 'plain'}>{e.outcome}</Tag><span>{e.detail}<small>{when(e.created_at)}</small></span></li>)}</ul></details>}
    </Dialog>}
  </main>
}
