import { useCallback, useEffect, useState } from 'react'
import { api, type Analytics, type AnalyticsPreset } from '../api'
import { ErrorNote, errorText } from '../ui'

const PRESETS: [AnalyticsPreset, string][] = [['daily', 'Last 24 hours'], ['weekly', 'Last 7 days'], ['monthly', 'Last 30 days'], ['custom', 'Custom']]
const today = () => new Date().toISOString().slice(0, 10)
const weekAgo = () => new Date(Date.now() - 6 * 864e5).toISOString().slice(0, 10)

const REASON_LABELS: Record<string, string> = {
  sent: 'Notified', silent: 'Applied silently', applied: 'Applied', rate_limited: 'Over the daily cap',
  unsubscribed: 'Notifications off', pass_not_installed: 'Pass not on a phone', duplicate_message: 'Same message',
  no_member: 'No matching customer', no_rule_matched: 'No rule matched', invalid_update: 'Invalid update',
  bad_signature: 'Bad signature', endpoint_disabled: 'Webhook off', invalid_json: 'Bad JSON', delivery_failed: 'Delivery failed',
  other: 'Other',
}

function Tile({ label, value, sub }: { label: string; value: string | number; sub?: string }) {
  return <div className="stat-tile"><span className="stat-value">{value}</span><span className="stat-label">{label}</span>{sub && <span className="stat-sub">{sub}</span>}</div>
}

function Bars({ data }: { data: Analytics['daily'] }) {
  if (!data.length) return <p className="muted">No activity in this range yet.</p>
  const max = Math.max(1, ...data.map((d) => Math.max(d.updates, d.notifications, d.webhooks_fired)))
  return <div className="bars" role="img" aria-label="Daily activity">
    {data.map((d) => <div key={d.date} className="bar-col" title={`${d.date}: ${d.updates} updates, ${d.notifications} notified, ${d.webhooks_fired} webhooks`}>
      <div className="bar-stack">
        <span className="abar b-updates" style={{ height: `${(d.updates / max) * 100}%` }} />
        <span className="abar b-notify" style={{ height: `${(d.notifications / max) * 100}%` }} />
        <span className="abar b-hook" style={{ height: `${(d.webhooks_fired / max) * 100}%` }} />
      </div>
      <small>{d.date.slice(5)}</small>
    </div>)}
  </div>
}

export default function Analytics() {
  const [preset, setPreset] = useState<AnalyticsPreset>('weekly')
  const [start, setStart] = useState(weekAgo()), [end, setEnd] = useState(today())
  const [data, setData] = useState<Analytics | null>(null), [error, setError] = useState(''), [busy, setBusy] = useState(false)

  const load = useCallback(async () => {
    setBusy(true); setError('')
    try { setData(await api.analytics(preset, start, end)) } catch (e) { setError(errorText(e)) } finally { setBusy(false) }
  }, [preset, start, end])
  useEffect(() => { if (preset !== 'custom') void load() }, [preset, load])

  const a = data
  return <main className="page">
    <h1>Analytics</h1>
    <p className="lead">How your passes and updates are doing. Pass and user totals are current; everything else is over the range you pick.</p>

    <div className="range-bar">
      {PRESETS.map(([id, label]) => <button key={id} className={`btn chip${preset === id ? ' active' : ''}`} onClick={() => setPreset(id)}>{label}</button>)}
      {preset === 'custom' && <span className="range-dates">
        <input type="date" value={start} max={end} onChange={(e) => setStart(e.target.value)} />
        <span className="muted">to</span>
        <input type="date" value={end} min={start} max={today()} onChange={(e) => setEnd(e.target.value)} />
        <button className="btn primary" disabled={busy} onClick={() => void load()}>Apply</button>
      </span>}
    </div>

    <ErrorNote>{error}</ErrorNote>
    {!a ? <p className="muted" aria-busy="true">Loading...</p> : <>
      <h2>Passes</h2>
      <div className="stat-row">
        <Tile label="Active passes (on a phone)" value={a.passes.active_with_users} />
        <Tile label="Total passes" value={a.passes.total} />
        <Tile label="Total users" value={a.passes.total_users} />
        <Tile label="Avg users per pass" value={a.passes.avg_users_per_pass} />
      </div>

      <h2>Activity</h2>
      <div className="stat-row">
        <Tile label="Updates made" value={a.activity.updates} sub={`${a.activity.silent_updates} silent`} />
        <Tile label="Notifications sent" value={a.activity.notifications} />
        <Tile label="Notifications suppressed" value={a.activity.suppressed} sub="over cap / off / repeat" />
        <Tile label="Notified share" value={`${Math.round(a.activity.notified_share * 100)}%`} sub="of attempts that fired" />
      </div>

      <h2>Webhooks</h2>
      <div className="stat-row">
        <Tile label="Received" value={a.webhooks.received} />
        <Tile label="Fired a notification" value={a.webhooks.fired} />
        <Tile label="Failed" value={a.webhooks.failed} />
      </div>
      {Object.keys(a.webhooks.by_reason).length > 0 && <table className="grid">
        <thead><tr><th>Outcome</th><th>Count</th></tr></thead>
        <tbody>{Object.entries(a.webhooks.by_reason).sort((x, y) => y[1] - x[1]).map(([r, n]) =>
          <tr key={r}><td>{REASON_LABELS[r] ?? r}</td><td>{n}</td></tr>)}</tbody>
      </table>}

      <h2>By day</h2>
      <div className="legend"><span className="key b-updates">Updates</span><span className="key b-notify">Notified</span><span className="key b-hook">Webhooks fired</span></div>
      <Bars data={a.daily} />
    </>}
  </main>
}
