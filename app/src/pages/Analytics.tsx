import { lazy, Suspense, useCallback, useEffect, useRef, useState } from 'react'
import { api, type ActivityMetric, type Analytics, type AnalyticsPreset } from '../api'
import { ErrorNote, errorText } from '../ui'
import { Change, localDay } from './analyticsParts'

const ActivityChart = lazy(() => import('./ActivityChart'))

const PRESETS: [AnalyticsPreset, string][] = [['daily', 'Last 24 hours'], ['weekly', 'Last 7 days'], ['monthly', 'Last 30 days'], ['custom', 'Custom']]
const REASON_LABELS: Record<string, string> = {
  sent: 'Notified', silent: 'Applied silently', applied: 'Applied', rate_limited: 'Over the daily cap',
  unsubscribed: 'Notifications off', pass_not_installed: 'Pass not on a phone', duplicate_message: 'Same message',
  no_member: 'No matching customer', no_rule_matched: 'No rule matched', invalid_update: 'Invalid update',
  bad_signature: 'Bad signature', endpoint_disabled: 'Webhook off', invalid_json: 'Bad JSON', delivery_failed: 'Delivery failed',
  provisioned: 'Pass link created', other: 'Other',
}

function Tile({ label, value, sub }: { label: string; value: string | number; sub?: string }) {
  return <div className="stat-tile"><span className="stat-value">{value}</span><span className="stat-label">{label}</span>{sub && <span className="stat-sub">{sub}</span>}</div>
}

const METRICS: { id: ActivityMetric; label: string; upIsGood: boolean; note: (a: Analytics['activity']) => string }[] = [
  { id: 'updates', label: 'Updates made', upIsGood: true, note: (a) => `${a.silent_updates.toLocaleString()} sent silently` },
  { id: 'notifications', label: 'Notifications sent', upIsGood: true, note: (a) => `${Math.round(a.notified_share * 100)}% of attempts` },
  { id: 'suppressed', label: 'Notifications held back', upIsGood: false, note: () => 'Over the cap, off or repeated' },
  { id: 'webhooks_fired', label: 'Webhooks fired', upIsGood: true, note: () => 'Calls that sent a notification' },
]

function Activity({ data }: { data: Analytics }) {
  const [metric, setMetric] = useState<ActivityMetric>('updates')
  const shown = METRICS.find((m) => m.id === metric)!
  const total = (m: ActivityMetric) => m === 'webhooks_fired' ? data.webhooks.fired : data.activity[m]
  return <section className="activity" aria-label="Activity">
    <div className="metrics" role="group" aria-label="Choose what the chart shows">
      {METRICS.map((m) => { const t = data.activity.trend[m.id]; return <button key={m.id} type="button" aria-pressed={m.id === metric} onClick={() => setMetric(m.id)}>
        <span className="metric-name">{m.label}</span>
        <span className="metric-value">{total(m.id).toLocaleString()}</span>
        <span className="metric-change"><Change now={t.today} before={t.yesterday} upIsGood={m.upIsGood} /> <span>vs yesterday</span></span>
        <small>{m.note(data.activity)}</small>
      </button> })}
    </div>
    <div className="activity-body">
      <div className="activity-head"><h3>{shown.label} per {data.unit}</h3><small>Today so far: {data.activity.trend[metric].today.toLocaleString()}. By this time yesterday: {data.activity.trend[metric].yesterday.toLocaleString()}.</small></div>
      <Suspense fallback={<div className="plot-wait" aria-busy="true" />}><ActivityChart data={data} metric={metric} label={shown.label} upIsGood={shown.upIsGood} /></Suspense>
    </div>
  </section>
}

export default function Analytics() {
  const [preset, setPreset] = useState<AnalyticsPreset>('weekly')
  const [start, setStart] = useState(localDay(-6)), [end, setEnd] = useState(localDay())
  const [data, setData] = useState<Analytics | null>(null), [error, setError] = useState(''), [busy, setBusy] = useState(false)

  const latest = useRef(0)

  const load = useCallback(async () => {
    const mine = ++latest.current  // a slow answer for an earlier range must not replace a newer one
    setBusy(true); setError('')
    try { const d = await api.analytics(preset, start, end); if (mine === latest.current) setData(d) }
    catch (e) { if (mine === latest.current) setError(errorText(e)) } finally { if (mine === latest.current) setBusy(false) }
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
        <input type="date" value={end} min={start} max={localDay()} onChange={(e) => setEnd(e.target.value)} />
        <button className="btn primary" disabled={busy} onClick={() => void load()}>Apply</button>
      </span>}
    </div>

    <ErrorNote>{error}</ErrorNote>
    {!a ? <p className="muted" aria-busy="true">Loading...</p> : <div className={`analytics${busy ? ' busy' : ''}`} aria-busy={busy}>
      <h2>Passes</h2>
      <div className="stat-row">
        <Tile label="Active passes (on a phone)" value={a.passes.active_with_users} />
        <Tile label="Total passes" value={a.passes.total} />
        <Tile label="Total users" value={a.passes.total_users} />
        <Tile label="Avg users per pass" value={a.passes.avg_users_per_pass} />
      </div>

      <h2>Activity</h2>
      <Activity data={a} />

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
    </div>}
  </main>
}
