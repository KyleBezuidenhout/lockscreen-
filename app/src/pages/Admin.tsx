import { useCallback, useEffect, useState, type FormEvent } from 'react'
import { Mail, Plus } from 'lucide-react'
import { api, type ClientRow, type InviteRow, type Link, type Me } from '../api'
import { CopyButton, day, Dialog, ErrorNote, errorText, Field, Tag } from '../ui'

function LinkReady({ link, kind, onClose }: { link: Link; kind: 'invite' | 'reset'; onClose: () => void }) {
  const invite = kind === 'invite'
  const subject = invite ? 'Your Superwave Passes invitation' : 'Reset your Superwave Passes password'
  const body = `Hi,\n\n${invite ? 'Here is your private link to set up your account and design your wallet pass:' : 'Here is your link to choose a new password:'}\n\n${link.link}\n\nIt works once and expires on ${day(link.expires_at)}.\n`
  return <Dialog title={invite ? 'Invite ready to send' : 'Password link ready to send'} onClose={onClose}>
    <p>This link is only for <b>{link.email}</b>. It works once, expires on {day(link.expires_at)}, and will not be shown again.</p>
    <input className="link-box" readOnly value={link.link} aria-label="Private link" onFocus={(e) => e.target.select()} />
    <div className="actions"><CopyButton text={link.link} /><a className="btn primary" href={`mailto:${encodeURIComponent(link.email)}?subject=${encodeURIComponent(subject)}&body=${encodeURIComponent(body)}`}><Mail size={16} />Write email</a></div>
  </Dialog>
}

export default function Admin({ onOpen }: { onOpen: (me: Me) => void }) {
  const [data, setData] = useState<{ clients: ClientRow[]; invites: InviteRow[] } | null>(null)
  const [inviting, setInviting] = useState<{ email: string; business: string } | null>(null)
  const [link, setLink] = useState<{ link: Link; kind: 'invite' | 'reset' } | null>(null)
  const [pausing, setPausing] = useState<ClientRow | null>(null)
  const [error, setError] = useState(''), [busy, setBusy] = useState(false)
  const load = useCallback(() => api.clients().then(setData), [])
  useEffect(() => { load().catch((e) => setError(errorText(e))) }, [load])

  const run = async (fn: () => Promise<unknown>) => { setBusy(true); setError(''); try { await fn() } catch (e) { setError(errorText(e)) } finally { setBusy(false) } }
  const invite = (email: string, business: string) => run(async () => { const l = await api.sendInvite(email, business); setInviting(null); setLink({ link: l, kind: 'invite' }); await load() })
  const setActive = (c: ClientRow, on: boolean) => run(async () => { await api.setActive(c.id, on); setPausing(null); await load() })
  const state = (c: ClientRow) => c.status !== 'active' ? <Tag tone="bad">Paused</Tag> : c.google_error ? <Tag tone="bad">Google error</Tag> : c.published_at && c.google_live ? <Tag tone="good">Live on Google</Tag> : c.published_at ? <Tag tone="warn">Not on Google yet</Tag> : c.onboarded ? <Tag tone="warn">Designing</Tag> : <Tag>Setting up</Tag>

  return <main className="page">
    <div className="page-head"><h1>Clients</h1><button className="btn primary" onClick={() => { setError(''); setInviting({ email: '', business: '' }) }}><Plus size={16} />Invite a client</button></div>
    {!inviting && <ErrorNote>{error}</ErrorNote>}
    {data && <div className="table-wrap"><table><thead><tr><th>Business</th><th>Status</th><th className="num">Customers</th><th><span className="sr">Actions</span></th></tr></thead><tbody>
      {data.clients.map((c) => <tr key={c.id}><td><b>{c.name}</b><small>{c.email ?? 'Your own workspace'}</small></td><td>{state(c)}</td><td className="num">{c.customers.toLocaleString()}</td>
        <td className="row-actions"><button className="btn" disabled={busy} onClick={() => run(async () => onOpen(await api.openClient(c.id)))}>Open</button>{c.email && <><button className="btn quiet" disabled={busy} onClick={() => run(async () => setLink({ link: await api.resetLink(c.id), kind: 'reset' }))}>Reset password</button><button className="btn quiet" disabled={busy} onClick={() => (c.status === 'active' ? setPausing(c) : setActive(c, true))}>{c.status === 'active' ? 'Pause' : 'Resume'}</button></>}</td></tr>)}
    </tbody></table></div>}
    {!!data?.invites.length && <><h2>Waiting to join</h2><div className="table-wrap"><table><tbody>{data.invites.map((i) => <tr key={i.id}><td><b>{i.business_name}</b><small>{i.email}</small></td><td>{i.expired ? <Tag tone="bad">Expired</Tag> : <span className="muted">Expires {day(i.expires_at)}</span>}</td><td className="row-actions"><button className="btn" disabled={busy} onClick={() => invite(i.email, i.business_name)}>New link</button><button className="btn quiet" disabled={busy} onClick={() => run(async () => { await api.revokeInvite(i.id); await load() })}>Cancel invite</button></td></tr>)}</tbody></table></div></>}

    {inviting && <Dialog title="Invite a client" onClose={() => setInviting(null)}><form onSubmit={(e: FormEvent) => { e.preventDefault(); invite(inviting.email, inviting.business) }}>
      <Field label="Business name"><input required autoFocus maxLength={80} value={inviting.business} onChange={(e) => setInviting({ ...inviting, business: e.target.value })} /></Field>
      <Field label="Their email" hint="Only this address can use the invite."><input type="email" required value={inviting.email} onChange={(e) => setInviting({ ...inviting, email: e.target.value })} /></Field>
      <ErrorNote>{error}</ErrorNote><div className="actions"><button className="btn primary" disabled={busy}>Create invite</button></div>
    </form></Dialog>}
    {link && <LinkReady {...link} onClose={() => setLink(null)} />}
    {pausing && <Dialog title={`Pause ${pausing.name}?`} onClose={() => setPausing(null)}><p>They will be locked out, and new installs and updates will stop. Passes already saved stay in people's wallets. You can resume at any time.</p><div className="actions"><button className="btn" onClick={() => setPausing(null)}>Keep active</button><button className="btn danger" disabled={busy} onClick={() => setActive(pausing, false)}>Pause client</button></div></Dialog>}
  </main>
}
