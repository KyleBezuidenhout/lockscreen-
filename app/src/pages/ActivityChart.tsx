import { Area, AreaChart, CartesianGrid, ResponsiveContainer, Tooltip, XAxis, YAxis } from 'recharts'
import type { ActivityMetric, Analytics } from '../api'
import { Change, localDay } from './analyticsParts'

type Props = { data: Analytics; metric: ActivityMetric; label: string; upIsGood: boolean }
const at = (key: string) => new Date(key.length === 10 ? `${key}T00:00` : key)
const short = (key: string, unit: string) => at(key).toLocaleString(undefined, unit === 'hour' ? { hour: 'numeric' } : { month: 'short', day: 'numeric' })
const full = (key: string, unit: string) => at(key).toLocaleString(undefined, unit === 'hour' ? { weekday: 'short', hour: 'numeric', minute: '2-digit' } : { weekday: 'long', month: 'short', day: 'numeric' })

export default function ActivityChart({ data, metric, label, upIsGood }: Props) {
  const { series, unit } = data
  const last = series.length - 1
  // Four even, whole-number steps, rounded up to 1, 2, 2.5 or 5 times a power of ten.
  const step = Math.max(1, Math.max(...series.map((p) => p[metric])) / 4), ten = 10 ** Math.floor(Math.log10(step))
  const top = 4 * [1, 2, 2.5, 5, 10].map((n) => n * ten).find((n) => n >= step && Number.isInteger(n))!

  // Today is not over yet, so it is compared with yesterday up to the same time, exactly like the figure above the chart.
  const versus = (i: number) => {
    if (unit === 'hour') return null
    if (series[i].at === localDay()) return { now: data.activity.trend[metric].today, before: data.activity.trend[metric].yesterday, note: 'vs this time yesterday' }
    return i > 0 ? { now: series[i][metric], before: series[i - 1][metric], note: 'vs the day before' } : null
  }

  return <>
    <div className="plot">
      <ResponsiveContainer width="100%" height={280}>
        <AreaChart data={series} margin={{ top: 12, right: 12, bottom: 0, left: 0 }} accessibilityLayer>
          <defs><linearGradient id="activity-fill" x1="0" y1="0" x2="0" y2="1">
            <stop offset="0%" stopColor="var(--accent)" stopOpacity={0.18} /><stop offset="100%" stopColor="var(--accent)" stopOpacity={0.01} />
          </linearGradient></defs>
          <CartesianGrid vertical={false} stroke="var(--line)" />
          <XAxis dataKey="at" tickFormatter={(v: string) => short(v, unit)} tickLine={false} axisLine={{ stroke: 'var(--line)' }} tick={{ fill: 'var(--soft)', fontSize: 12 }} minTickGap={36} tickMargin={10} height={34} />
          <YAxis allowDecimals={false} domain={[0, top]} ticks={[0, 1, 2, 3, 4].map((n) => (n * top) / 4)} tickLine={false} axisLine={false} tick={{ fill: 'var(--soft)', fontSize: 12 }} width={40} />
          <Tooltip cursor={{ stroke: 'var(--soft)', strokeWidth: 1 }} isAnimationActive={false} content={({ active, label: key }) => {
            const i = series.findIndex((p) => p.at === key)
            if (!active || i < 0) return null
            const v = versus(i)
            return <div className="plot-tip">
              <small>{full(series[i].at, unit)}</small>
              <p><b>{series[i][metric].toLocaleString()}</b> {label.toLowerCase()}</p>
              {v && <p className="plot-tip-change"><Change now={v.now} before={v.before} upIsGood={upIsGood} /> <span>{v.note}</span></p>}
            </div>
          }} />
          <Area dataKey={metric} name={label} type="monotone" stroke="var(--accent)" strokeWidth={2} strokeLinecap="round" fill="url(#activity-fill)" isAnimationActive={false}
            dot={({ cx, cy, index }) => index === last ? <circle key="end" cx={cx} cy={cy} r={4} fill="var(--accent)" stroke="var(--paper)" strokeWidth={2} /> : <g key={index} />}
            activeDot={{ r: 5, fill: 'var(--accent)', stroke: 'var(--paper)', strokeWidth: 2 }} />
        </AreaChart>
      </ResponsiveContainer>
      {series.every((p) => p[metric] === 0) && <p className="plot-empty">No {label.toLowerCase()} in this range</p>}
    </div>
    <details className="plot-table"><summary>View as table</summary>
      <div><table className="grid">
        <thead><tr><th>{unit === 'hour' ? 'Hour' : 'Day'}</th><th>{label}</th>{unit === 'day' && <th>Change from the day before</th>}</tr></thead>
        <tbody>{series.map((p, i) => { const v = versus(i); return <tr key={p.at}><td>{full(p.at, unit)}</td><td>{p[metric].toLocaleString()}</td>{unit === 'day' && <td>{v ? <Change now={v.now} before={v.before} upIsGood={upIsGood} /> : '-'}</td>}</tr> }).reverse()}</tbody>
      </table></div>
    </details>
  </>
}
