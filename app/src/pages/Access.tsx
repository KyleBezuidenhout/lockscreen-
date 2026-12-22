import { useEffect, useState, type FormEvent } from 'react'
import { api, type InviteInfo } from '../api'
import { ErrorNote, errorText, Field, Logo } from '../ui'

export function SignIn({ onDone }: { onDone: () => Promise<void> }) {
  const [email, setEmail] = useState(''), [password, setPassword] = useState('')
  const [error, setError] = useState(''), [busy, setBusy] = useState(false)
  const submit = async (e: FormEvent) => {
    e.preventDefault(); setBusy(true); setError('')
    try { await api.login(email, password); await onDone() } catch (x) { setError(errorText(x)); setBusy(false) }
  }
  return <main className="access"><Logo /><form onSubmit={submit}>
    <h1>Sign in</h1>
    <Field label="Email"><input type="email" autoComplete="username" required autoFocus value={email} onChange={(e) => setEmail(e.target.value)} /></Field>
    <Field label="Password"><input type="password" autoComplete="current-password" required value={password} onChange={(e) => setPassword(e.target.value)} /></Field>
    <ErrorNote>{error}</ErrorNote>
    <button className="btn primary wide" disabled={busy}>{busy ? 'Signing in...' : 'Sign in'}</button>
    <p className="muted">Access is by invitation. If you forgot your password, ask Superwave for a new link.</p>
  </form></main>
}

export function InvitePage({ token, onDone }: { token: string; onDone: () => Promise<void> }) {
  const [info, setInfo] = useState<InviteInfo | null>(null)
  const [name, setName] = useState(''), [password, setPassword] = useState('')
  const [error, setError] = useState(''), [busy, setBusy] = useState(false)
  useEffect(() => { api.invite(token).then(setInfo).catch((e) => setError(errorText(e))) }, [token])
  const submit = async (e: FormEvent) => {
    e.preventDefault(); setBusy(true); setError('')
    try { await api.accept(token, name, password); await onDone() } catch (x) { setError(errorText(x)); setBusy(false) }
  }
  if (!info) return <main className="access"><Logo /><form><h1>{error ? 'This link does not work' : 'Checking your link...'}</h1><ErrorNote>{error}</ErrorNote>{error && <a className="btn wide" href="#/">Go to sign in</a>}</form></main>
  const reset = info.kind === 'reset'
  return <main className="access"><Logo /><form onSubmit={submit}>
    <h1>{reset ? 'Choose a new password' : info.kind === 'admin' ? 'Set up your admin account' : `Set up ${info.business_name}`}</h1>
    <Field label="Email"><input type="email" autoComplete="username" value={info.email} readOnly /></Field>
    {!reset && <Field label="Your name"><input autoComplete="name" required autoFocus value={name} onChange={(e) => setName(e.target.value)} /></Field>}
    <Field label="Password" hint="At least 10 characters"><input type="password" autoComplete="new-password" minLength={10} required value={password} onChange={(e) => setPassword(e.target.value)} /></Field>
    <ErrorNote>{error}</ErrorNote>
    <button className="btn primary wide" disabled={busy}>{busy ? 'Saving...' : reset ? 'Save password' : 'Create account'}</button>
  </form></main>
}
