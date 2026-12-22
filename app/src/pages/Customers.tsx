import { useCallback, useEffect, useState, type FormEvent } from 'react'
import { Download, FileUp, Plus, QrCode, Send } from 'lucide-react'
import { api, type Customer, type CustomerDetail, type PushJob } from '../api'
import { ImportDialog, JoinPageDialog } from './AddMany'
import { CopyButton, Dialog, ErrorNote, errorText, Field, Tag } from '../ui'

const when = (iso: string) => new Date(iso).toLocaleString(undefined, { day: 'numeric', month: 'short', hour: '2-digit', minute: '2-digit' })

const PAGE = 100, MAX_SEND = 500 // the server takes at most 500 per update

export default function Customers() {
  const [bulk, setBulk] = useState<'join' | 'import' | null>(null), [search, setSearch] = useState(''), [limit, setLimit] = useState(PAGE)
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

  const q = search.trim().toLowerCase()
  const found = (rows ?? []).filter((c) => !q || c.name.toLowerCase().includes(q) || c.email.includes(q)), shown = found.slice(0, limit)
  const allShown = !!shown.length && shown.every((c) => picked.includes(c.id))
  const toggleShown = (on: boolean) => setPicked((p) => { const ids = shown.map((c) => c.id); return on ? [...new Set([...p, ...ids])] : p.filter((id) => !ids.includes(id)) })

  return <main className="page">
    <div className="page-head"><h1>Customers</h1><span className="actions"><button className="btn" disabled={!picked.length || picked.length > MAX_SEND} onClick={() => { setError(''); setSending(true) }}><Send size={16} />Send update{picked.length ? ` (${picked.length})` : ''}</button><button className="btn" onClick={() => setBulk('join')}><QrCode size={16} />Join page</button><button className="btn" onClick={() => setBulk('import')}><FileUp size={16} />Import CSV</button><button className="btn primary" onClick={() => { setError(''); setAdding({ email: '', first_name: '', last_name: '' }) }}><Plus size={16} />Add customer</button></span></div>
    {!adding && !open && !sending && <ErrorNote>{error}</ErrorNote>}
    {result && <p className="note" role="status">{result}</p>}
    {rows && !rows.length && <div className="empty"><h2>No customers yet</h2><p className="muted">Turn on your join page, import a CSV, or add one yourself.</p></div>}
    {picked.length > MAX_SEND && <p className="note" role="status">You can update {MAX_SEND} passes at a time. Unselect {(picked.length - MAX_SEND).toLocaleString()} to send.</p>}
    {!!rows?.length && <div className="list-head"><input type="search" aria-label="Search customers" placeholder="Search name or email" value={search} onChange={(e) => { setSearch(e.target.value); setLimit(PAGE) }} /><span className="muted">{q ? `${found.length.toLocaleString()} of ` : ''}{rows.length.toLocaleString()} {rows.length === 1 ? 'customer' : 'customers'}</span><a className="btn" href="/api/members/links.csv" download><Download size={16} />Pass links</a></div>}
    {!!rows?.length && !found.length && <p className="muted">No customer matches that search.</p>}
    {!!shown.length && <div className="table-wrap"><table><thead><tr><th><input type="checkbox" aria-label="Select everyone shown" checked={allShown} onChange={(e) => toggleShown(e.target.checked)} /></th><th>Customer</th><th>Pass</th><th>Level</th><th className="num">Points</th><th><span className="sr">Actions</span></th></tr></thead><tbody>
      {shown.map((c) => <tr key={c.id}><td><input type="checkbox" aria-label={`Select ${c.name}`} checked={picked.includes(c.id)} onChange={() => setPicked((p) => (p.includes(c.id) ? p.filter((x) => x !== c.id) : [...p, c.id]))} /></td><td><b>{c.name}</b><small>{[c.email, c.updates_suppressed && 'notifications off'].filter(Boolean).join(' - ')}</small></td><td>{c.saved ? <Tag tone="good">On phone</Tag> : <Tag>Not saved</Tag>}</td><td>{c.tier}</td><td className="num">{c.points_balance.toLocaleString()}</td><td className="row-actions"><button className="btn" onClick={() => run(async () => { setPoints(''); setOpen(await api.customer(c.id)) })}>Open pass</button></td></tr>)}
    </tbody></table></div>}
    {found.length > shown.length && <div className="actions start"><button className="btn" onClick={() => setLimit(limit + PAGE)}>Show more</button></div>}
    {bulk === 'join' && <JoinPageDialog onClose={() => setBulk(null)} />}
    {bulk === 'import' && <ImportDialog onClose={() => setBulk(null)} onAdded={load} />}

    {adding && <Dialog title="Add a customer" onClose={() => setAdding(null)}><form onSubmit={(e: FormEvent) => { e.preventDefault(); run(async () => { const c = await api.addCustomer(adding); setAdding(null); await load(); setOpen(await api.customer(c.id)) }) }}>
      <div className="two"><Field label="First name"><input required autoFocus maxLength={100} value={adding.first_name} onChange={(e) => setAdding({ ...adding, first_name: e.target.value })} /></Field><Field label="Last name"><input maxLength={100} value={adding.last_name} onChange={(e) => setAdding({ ...adding, last_name: e.target.value })} /></Field></div>
      <Field label="Email (optional)" hint="Never shown to them. It stops you adding the same person twice."><input type="email" value={adding.email} onChange={(e) => setAdding({ ...adding, email: e.target.value })} /></Field>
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
