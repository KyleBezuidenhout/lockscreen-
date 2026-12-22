import { useEffect, useState } from 'react'
import { RefreshCw } from 'lucide-react'
import { api, type Passes as PassesData, type PastPass } from '../api'
import { day, ErrorNote, errorText, Tag } from '../ui'
import { Thumb } from './Templates'

const people = (n: number) => (n === 1 ? '1 person' : `${n.toLocaleString()} people`)

/** One example of every pass version, and how many customers have each on their phone. */
export default function Passes() {
  const [data, setData] = useState<PassesData | null>(null), [error, setError] = useState(''), [busy, setBusy] = useState(false)
  const load = async () => { setBusy(true); setError(''); try { setData(await api.passes()) } catch (e) { setError(errorText(e)) } finally { setBusy(false) } }
  useEffect(() => { void load() }, []) // eslint-disable-line
  const open = async (p: PastPass) => { setBusy(true); setError(''); try { await api.usePass(p.id); location.hash = '#/studio' } catch (e) { setError(errorText(e)); setBusy(false) } }
  const group = (title: string, about: string, rows: PastPass[]) => !!rows.length && <section className="stack-s"><h2>{title}</h2><p className="muted">{about}</p><div className="versions">{rows.map((p) => <article key={p.id}>
    <Thumb design={p.design} />
    <div><b>{p.design.program_name}</b><small>{p.version === null ? `Set aside ${day(p.at)}` : `Version ${p.version}, published ${day(p.at)}`}</small></div>
    <div className="version-foot">{p.version === null ? <Tag>Draft</Tag> : <Tag tone={p.users ? 'good' : 'plain'}>{people(p.users)}</Tag>}{p.newest && <Tag>Newest</Tag>}<button className="btn" disabled={busy} onClick={() => open(p)}>Open</button></div>
  </article>)}</div></section>
  const all = data?.passes ?? []
  return <main className="page">
    <div className="page-head"><h1>Passes</h1><button className="btn" onClick={load} disabled={busy}><RefreshCw size={16} />Refresh</button></div>
    <ErrorNote>{error}</ErrorNote>
    {data && <p className="lead">{data.users ? `${people(data.users)} ${data.users === 1 ? 'has' : 'have'} your pass saved right now.` : 'Nobody has your pass saved right now.'}{data.unknown > 0 && ` ${people(data.unknown)} will show under a version after their next update.`}</p>}
    {data && !all.length && <div className="empty"><h2>No passes yet</h2><p className="muted">Publish a design and it will be listed here.</p></div>}
    {group('Live now', 'What customers have on their phones, one example of each version. Publishing moves everyone to the newest.', all.filter((p) => p.newest || p.users > 0))}
    {group('Published before', 'Nobody has these any more. Open one to publish it again.', all.filter((p) => !p.newest && !p.users && p.version !== null))}
    {group('Unfinished drafts', 'Kept when you switched to something else.', all.filter((p) => p.version === null))}
  </main>
}
