import { useEffect, useState } from 'react'
import { api, type AgentRequest, type Agents as AgentsData, type May } from '../api'
import { CopyButton, day, Dialog, ErrorNote, errorText, Field, Logo, Switch } from '../ui'

function Permissions({ may, onChange }: { may: May; onChange: (m: May) => void }) {
  return <div className="stack-s">
    <Switch label="Publish designs" checked={may.can_publish} onChange={(can_publish) => onChange({ ...may, can_publish })} />
    <Switch label="See customers and send notifications" checked={may.can_notify} onChange={(can_notify) => onChange({ ...may, can_notify })} />
  </div>
}

/** Where Claude, ChatGPT and others send people to approve the connection. */
export function ConnectPage({ id, email }: { id: string; email: string }) {
  const [r, setR] = useState<AgentRequest | null>(null), [store, setStore] = useState(0)
  const [may, setMay] = useState<May>({ can_publish: false, can_notify: false })
  const [error, setError] = useState(''), [busy, setBusy] = useState(false), [done, setDone] = useState('')
  useEffect(() => { api.agentRequest(id).then((x) => { setR(x); setStore(x.clients.find((c) => c.id === x.open)?.id ?? (x.clients.length === 1 ? x.clients[0].id : 0)) }).catch((e) => setError(errorText(e))) }, [id])
  const answer = async (yes: boolean) => {
    setBusy(true); setError('')
    try { const { redirect } = await (yes ? api.approveAgent(id, { store_id: store, ...may }) : api.denyAgent(id)); setDone(yes ? 'Connected' : 'Not connected'); location.href = redirect } catch (e) { setError(errorText(e)); setBusy(false) }
  }
  if (done) return <main className="access"><Logo /><h1>{done}</h1><p className="muted">Taking you back to {r?.name}. You can close this tab if it stays open.</p></main>
  return <main className="access"><Logo />{!r ? <ErrorNote>{error}</ErrorNote> : <form onSubmit={(e) => { e.preventDefault(); void answer(true) }}>
    <h1>Connect {r.name}?</h1>
    <p>It will be able to see and edit your pass drafts. Customers see nothing until a design is published.</p>
    {r.clients.length > 1 ? <Field label="Which client?"><select required value={store || ''} onChange={(e) => setStore(Number(e.target.value))}><option value="" disabled>Choose a client</option>{r.clients.map((c) => <option key={c.id} value={c.id}>{c.name}</option>)}</select></Field>
      : r.clients.length ? <p>For <b>{r.clients[0].name}</b></p> : <ErrorNote>Finish setting up your business first, then connect again.</ErrorNote>}
    <p><b>Also let it</b></p>
    <Permissions may={may} onChange={setMay} />
    <p className="muted">{r.local ? 'This app is running on your own computer.' : <>You will go back to <b>{r.host}</b>.</>} Only continue if you just started this yourself. Signed in as {email}.</p>
    <ErrorNote>{error}</ErrorNote>
    <button className="btn primary wide" disabled={busy || !store}>{busy ? 'Connecting...' : 'Connect'}</button>
    <button type="button" className="btn wide" disabled={busy} onClick={() => void answer(false)}>Cancel</button>
  </form>}</main>
}

export default function Agents() {
  const [data, setData] = useState<AgentsData | null>(null), [error, setError] = useState(''), [removing, setRemoving] = useState<{ id: number; name: string } | null>(null)
  useEffect(() => { api.agents().then(setData).catch((e) => setError(errorText(e))) }, [])
  const run = async (f: () => Promise<AgentsData>) => { setError(''); try { setData(await f()) } catch (e) { setError(errorText(e)) } }
  return <main className="page narrow"><h1>Agents</h1>
    <p className="lead">Let Claude or ChatGPT design your passes with you. Keep the studio open and watch the changes appear.</p>
    <ErrorNote>{error}</ErrorNote>
    {data && (!data.url ? <ErrorNote>Agents cannot reach this server yet. It needs a public https address.</ErrorNote> : <>
      <h2>Connect one</h2>
      <div className="copy-line"><code>{data.url}</code><CopyButton text={data.url} label="Copy address" /></div>
      <ul className="how">
        <li><b>Claude</b>: open Connectors, choose Add, then Add custom connector, and paste the address.</li>
        <li><b>ChatGPT</b>: open Plugins on the web, press plus, then Add custom MCP server, and paste the address. Some plans or workspaces do not allow this.</li>
        <li><b>Claude Code</b>: run <code>claude mcp add --transport http passes {data.url}</code>, then type /mcp to sign in.</li>
      </ul>
      <p className="muted">You will be sent back here to approve it. Then ask for something like "make my pass navy with a gold logo and a Book a call button".</p>
      <h2>Connected</h2>
      {!data.connections.length ? <p className="muted">Nothing is connected yet.</p> : data.connections.map((a) => <section key={a.id} className="agent">
        <header><span><b>{a.name}</b><small>{a.host}, connected {day(a.created_at)}{a.last_used_at ? `, last used ${day(a.last_used_at)}` : ', not used yet'}</small></span><button className="btn" onClick={() => setRemoving(a)}>Disconnect</button></header>
        <Permissions may={a} onChange={({ can_publish, can_notify }) => void run(() => api.changeAgent(a.id, { can_publish, can_notify }))} />
      </section>)}
      {data.connections.length > 0 && <p className="muted">Every agent here can see and edit drafts. Changes to these switches apply at once.</p>}
    </>)}
    {removing && <Dialog title={`Disconnect ${removing.name}?`} onClose={() => setRemoving(null)}><p>It loses access right away. Designs it made stay.</p><div className="actions"><button className="btn" onClick={() => setRemoving(null)}>Keep it</button><button className="btn primary" onClick={() => { const { id } = removing; setRemoving(null); void run(() => api.removeAgent(id)) }}>Disconnect</button></div></Dialog>}
  </main>
}
