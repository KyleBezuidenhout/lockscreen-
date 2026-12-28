import { useCallback, useEffect, useState } from 'react'
import { ArrowLeft, LogOut } from 'lucide-react'
import { api, ApiError, type Me } from './api'
import { ErrorNote, errorText, Logo } from './ui'
import { InvitePage, SignIn } from './pages/Access'
import Admin from './pages/Admin'
import Agents, { ConnectPage } from './pages/Agents'
import Analytics from './pages/Analytics'
import AutomationsPage from './pages/Automations'
import Customers from './pages/Customers'
import Passes from './pages/Passes'
import Setup from './pages/Setup'
import Studio from './pages/Studio'
import { TemplatesPage } from './pages/Templates'

const useHash = () => {
  const [hash, setHash] = useState(location.hash)
  useEffect(() => { const f = () => setHash(location.hash); addEventListener('hashchange', f); return () => removeEventListener('hashchange', f) }, [])
  return hash.replace(/^#\/?/, '').split('/')
}

const tabs = [['studio', 'Design studio'], ['passes', 'Passes'], ['templates', 'Templates'], ['customers', 'Customers'], ['automations', 'Automations'], ['analytics', 'Analytics'], ['agents', 'Agents'], ['business', 'Business']] as const

export default function App() {
  const [route, param] = useHash()
  const [me, setMe] = useState<Me | null | undefined>(undefined)
  const [error, setError] = useState('')

  const load = useCallback(async () => {
    try { setMe(await api.me()); setError('') } catch (e) {
      if (e instanceof ApiError && e.status === 401) { setMe(null); setError('') } else setError(errorText(e))
    }
  }, [])
  useEffect(() => { load() }, [load])

  if (route === 'invite' && param) return <InvitePage key={param} token={param} onDone={async () => { location.hash = ''; await load() }} />
  if (error) return <main className="center"><ErrorNote>{error}</ErrorNote><button className="btn" onClick={load}>Try again</button></main>
  if (me === undefined) return <main className="center" aria-busy="true"><p className="muted">Loading...</p></main>
  if (me === null) return <SignIn onDone={load} />

  if (route === 'connect' && param) return <ConnectPage key={param} id={param} email={me.email} />

  const signOut = async () => { try { await api.logout() } finally { location.hash = ''; setMe(null) } }
  const c = me.client
  const paused = c && c.status !== 'active' && !me.is_admin
  const page = tabs.some(([id]) => id === route) ? route : 'studio'

  return <>
    <header className="bar">
      <Logo />
      {c && <span className="bar-client">{me.is_admin && <button className="btn quiet" onClick={async () => { setMe(await api.closeClient()); location.hash = '' }}><ArrowLeft size={16} />All clients</button>}<b>{c.name}</b></span>}
      {c?.onboarded && !paused && <nav>{tabs.map(([id, label]) => <a key={id} href={`#/${id}`} aria-current={page === id ? 'page' : undefined}>{label}</a>)}</nav>}
      <span className="bar-user"><span>{me.email}</span><button className="icon-btn" aria-label="Sign out" title="Sign out" onClick={signOut}><LogOut size={17} /></button></span>
    </header>
    {paused ? <main className="center"><h1>Your account is paused</h1><p className="muted">Passes your customers already saved still work. Contact Superwave to switch it back on.</p></main>
      : !c ? <Admin onOpen={(next) => { location.hash = '#/studio'; setMe(next) }} />
      : !c.onboarded ? <Setup key={c.id} first onSaved={async () => { location.hash = '#/studio'; await load() }} />
      : page === 'passes' ? <Passes key={c.id} />
      : page === 'templates' ? <TemplatesPage key={c.id} admin={me.is_admin} />
      : page === 'customers' ? <Customers key={c.id} />
      : page === 'automations' ? <AutomationsPage key={c.id} />
      : page === 'analytics' ? <Analytics key={c.id} />
      : page === 'agents' ? <Agents key={c.id} />
      : page === 'business' ? <Setup key={c.id} onSaved={load} />
      : <Studio key={c.id} admin={me.is_admin} onPublished={load} />}
  </>
}
