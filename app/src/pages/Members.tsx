import { useCallback, useEffect, useState } from 'react'
import { RefreshCw, Send, UserPlus } from 'lucide-react'
import { Badge, Button, PageHeading, type Notify } from '../components'
import { api, assetUrl, type MemberDetail, type MemberSummary, type PushJob, type WalletEvent } from '../api'
import '../slice.css'

const tone = (o: WalletEvent['outcome']) => (o === 'confirmed' ? 'green' : o === 'failed' ? 'red' : o === 'skipped' ? 'orange' : 'neutral')
const time = (iso: string | null) => (iso ? new Date(iso).toLocaleTimeString() : '—')

function Events({ events }: { events: WalletEvent[] }) {
  if (!events.length) return <p className="muted">No wallet activity yet.</p>
  return <div className="events"><table><thead><tr><th>Time</th><th>Platform</th><th>Action</th><th>Outcome</th><th>What the platform said</th></tr></thead><tbody>{events.map((e) => <tr key={e.id}><td>{time(e.created_at)}</td><td>{e.platform}</td><td>{e.action}</td><td><Badge tone={tone(e.outcome)}>{e.outcome}</Badge></td><td style={{ whiteSpace: 'pre-wrap' }}>{e.detail}</td></tr>)}</tbody></table></div>
}

export default function Members({ notify }: { notify: Notify }) {
  const [members, setMembers] = useState<MemberSummary[]>([])
  const [selected, setSelected] = useState<number[]>([])
  const [openId, setOpenId] = useState<number | null>(null)
  const [detail, setDetail] = useState<MemberDetail | null>(null)
  const [error, setError] = useState('')
  const [newMember, setNewMember] = useState({ email: '', first_name: '', last_name: '' })
  const [order, setOrder] = useState({ id: '', total: '25.00' })
  const [orderResult, setOrderResult] = useState('')
  const [message, setMessage] = useState('')
  const [job, setJob] = useState<PushJob | null>(null)
  const [busy, setBusy] = useState(false)

  const refresh = useCallback(async () => {
    try { setMembers(await api.members()); if (openId) setDetail(await api.member(openId)); setError('') } catch (e) { setError(`Backend unreachable: ${(e as Error).message}`) }
  }, [openId])
  useEffect(() => { refresh() }, [refresh])

  const run = async (fn: () => Promise<void>) => { setBusy(true); setError(''); try { await fn() } catch (e) { setError((e as Error).message) } finally { setBusy(false) } }

  const create = (e: React.FormEvent) => { e.preventDefault(); run(async () => { const m = await api.createMember(newMember); setNewMember({ email: '', first_name: '', last_name: '' }); setOpenId(m.id); notify(`Test customer ${m.email} enrolled.`) }) }

  const addOrder = (e: React.FormEvent) => {
    e.preventDefault()
    if (!openId) return
    run(async () => {
      const r = await api.addOrder(openId, { external_order_id: order.id.trim() || undefined, total: Number(order.total) })
      setOrder((o) => ({ ...o, id: r.order_id }))
      setOrderResult(r.replayed ? `Order ${r.order_id} was already recorded: 0 points awarded (idempotent). Balance ${r.balance}.` : `Order ${r.order_id}: +${r.points_awarded} points. Balance ${r.balance}. Push an update to send it to the passes.`)
      await refresh()
    })
  }

  const push = (ids: number[]) => run(async () => {
    const { job_id } = await api.push(ids, message.trim() || undefined)
    notify(`Push job #${job_id} queued for ${ids.length} member(s).`)
    let j: PushJob
    do { await new Promise((r) => setTimeout(r, 800)); j = await api.pushJob(job_id); setJob(j) } while (j.status === 'queued' || j.status === 'running')
    await refresh()
  })

  const googleLink = () => openId && run(async () => { const { save_url } = await api.googleSaveLink(openId); window.open(save_url, '_blank', 'noopener'); await refresh() })
  const googleCheck = () => openId && run(async () => { const { has_users } = await api.googleRefresh(openId); notify(`Google reports hasUsers = ${String(has_users)}`); await refresh() })
  const toggle = (id: number) => setSelected((s) => (s.includes(id) ? s.filter((x) => x !== id) : [...s, id]))

  return <>
    <PageHeading eyebrow="Internal test slice" title="Members" description="Test customers, loyalty ledger, wallet install and push updates. Data is real (local Postgres)."><Button variant="secondary" icon={<RefreshCw size={16} />} onClick={refresh}>Refresh</Button></PageHeading>
    <div className="slice">
      {error && <p className="error">{error}</p>}
      <div className="grid2">
        <form className="card" onSubmit={create}>
          <h2>Create test customer</h2>
          <label>Email<input type="email" required value={newMember.email} onChange={(e) => setNewMember({ ...newMember, email: e.target.value })} /></label>
          <div className="row"><label>First name<input value={newMember.first_name} onChange={(e) => setNewMember({ ...newMember, first_name: e.target.value })} /></label><label>Last name<input value={newMember.last_name} onChange={(e) => setNewMember({ ...newMember, last_name: e.target.value })} /></label></div>
          <Button type="submit" icon={<UserPlus size={16} />} disabled={busy}>Enroll</Button>
        </form>
        <div className="card">
          <h2>Push an update</h2>
          <p className="muted">Re-renders both passes from the committed ledger, updates the Google object (TEXT_AND_NOTIFY when the balance changed or a message is set) and sends an APNs signal to every registered iPhone.</p>
          <label>Optional message on the pass<input maxLength={300} value={message} onChange={(e) => setMessage(e.target.value)} placeholder="e.g. Double points this weekend" /></label>
          <Button icon={<Send size={16} />} disabled={busy || !selected.length} onClick={() => push(selected)}>Push to {selected.length} selected</Button>
          {job && <p className="muted">Job #{job.id}: {job.status}. {job.events.filter((e) => e.outcome === 'confirmed').length} confirmed, {job.events.filter((e) => e.outcome === 'failed').length} failed, {job.events.filter((e) => e.outcome === 'skipped').length} skipped</p>}
        </div>
      </div>

      <div className="card">
        <h2>Members ({members.length})</h2>
        <table><thead><tr><th /><th>Member</th><th>Tier</th><th>Balance</th><th>Serial</th></tr></thead><tbody>{members.map((m) => <tr key={m.id} className={openId === m.id ? 'selected' : ''} onClick={() => { setOpenId(m.id); setOrderResult('') }}><td onClick={(e) => e.stopPropagation()}><input type="checkbox" checked={selected.includes(m.id)} onChange={() => toggle(m.id)} aria-label={`Select ${m.email}`} /></td><td><strong>{m.name}</strong><br /><span className="muted">{m.email}</span></td><td>{m.tier}</td><td>{m.points_balance.toLocaleString()} pts</td><td><code>{m.serial_number.slice(0, 8)}</code></td></tr>)}</tbody></table>
        {!members.length && <p className="muted">No members yet. Enroll a test customer above.</p>}
      </div>

      {detail && <div className="grid2">
        <div className="card">
          <h2>{detail.name} <Badge tone={detail.reconciliation.ok ? 'green' : 'red'}>{detail.reconciliation.ok ? 'ledger reconciles' : 'LEDGER MISMATCH'}</Badge></h2>
          <p><strong style={{ fontSize: 28 }}>{detail.points_balance.toLocaleString()}</strong> points · {detail.tier} · lifetime {detail.lifetime_points}</p>
          <p className="muted">Ledger sum {detail.reconciliation.ledger_sum}, cached {detail.reconciliation.cached_balance}, last balance_after {detail.reconciliation.last_balance_after}</p>
          <h3>Add test order (stands in for Shopify)</h3>
          <form className="row" onSubmit={addOrder}><label>Order id (reuse to test replay)<input value={order.id} placeholder="auto" onChange={(e) => setOrder({ ...order, id: e.target.value })} /></label><label>Total<input type="number" min="0.01" step="0.01" value={order.total} onChange={(e) => setOrder({ ...order, total: e.target.value })} /></label><Button type="submit" disabled={busy}>Add order</Button></form>
          {orderResult && <p className="ok">{orderResult}</p>}
          <Button icon={<Send size={16} />} disabled={busy} onClick={() => push([detail.id])}>Push update to this member</Button>
          <h3>Ledger</h3>
          <table><thead><tr><th>#</th><th>Kind</th><th>Points</th><th>Balance</th><th>Idempotency key</th></tr></thead><tbody>{detail.ledger.map((l) => <tr key={l.id}><td>{l.id}</td><td>{l.kind}</td><td>{l.points > 0 ? `+${l.points}` : l.points}</td><td>{l.balance_after}</td><td><code>{l.idempotency_key}</code></td></tr>)}</tbody></table>
        </div>
        <div className="card">
          <h2>Install on a phone</h2>
          {detail.install.qr_svg ? <><img className="qr" src={assetUrl(detail.install.qr_svg)} alt="Install QR code" /><p><code>{detail.install.join_url}</code></p><p className="muted">Scan with the phone's camera. The page offers Apple and Google buttons.</p></> : <p className="error">PUBLIC_BASE_URL is not set, so phones cannot reach the install page. See README.</p>}
          <div className="row"><a className="button secondary" href={assetUrl(detail.install.apple_pkpass)}>Download .pkpass</a><Button variant="secondary" onClick={googleLink} disabled={busy}>Open Google save link</Button><Button variant="secondary" onClick={googleCheck} disabled={busy}>Check Google install</Button></div>
          <h3>Pass status (what the platforms confirmed)</h3>
          <table><tbody>
            <tr><td>Google</td><td>{detail.passes.google ? <>object accepted with balance <strong>{detail.passes.google.confirmed_balance ?? '—'}</strong> at {time(detail.passes.google.confirmed_at)} · saved on a device: <strong>{String(detail.passes.google.google_has_users ?? 'unknown')}</strong></> : 'not issued'}</td></tr>
            <tr><td>Apple</td><td>{detail.passes.apple ? <>{detail.passes.apple.registered_devices} registered device(s) · last fetched by a device with balance <strong>{detail.passes.apple.confirmed_balance ?? '—'}</strong> at {time(detail.passes.apple.confirmed_at)}</> : 'not issued'}</td></tr>
          </tbody></table>
          <h3>Wallet activity</h3>
          <Events events={detail.events} />
        </div>
      </div>}
    </div>
  </>
}
