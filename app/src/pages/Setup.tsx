import { useEffect, useState, type FormEvent } from 'react'
import { api, type Business } from '../api'
import { ErrorNote, errorText, Field } from '../ui'

export default function Setup({ first = false, onSaved }: { first?: boolean; onSaved: () => Promise<void> }) {
  const [b, setB] = useState<Business | null>(null)
  const [error, setError] = useState(''), [busy, setBusy] = useState(false), [saved, setSaved] = useState(false)
  useEffect(() => { api.business().then(setB).catch((e) => setError(errorText(e))) }, [])
  const set = (patch: Partial<Business>) => { setSaved(false); setB((x) => x && { ...x, ...patch }) }
  const submit = async (e: FormEvent) => {
    e.preventDefault(); if (!b) return
    setBusy(true); setError('')
    try { const { onboarded: _, ...body } = b; setB(await api.saveBusiness(body)); setSaved(true); await onSaved() } catch (x) { setError(errorText(x)) } finally { setBusy(false) }
  }
  return <main className="page narrow"><h1>{first ? 'Tell us about your business' : 'Business'}</h1>
    {first && <p className="lead">This fills in your first pass. You will design it next.</p>}
    {!b ? <ErrorNote>{error}</ErrorNote> : <form className="stack" onSubmit={submit}>
      {first && <Field label="Brand name" hint="Shown at the top of your pass."><input required maxLength={100} value={b.brand_name} onChange={(e) => set({ brand_name: e.target.value })} /></Field>}
      <Field label="Website" hint="Linked from the back of your pass."><input required inputMode="url" placeholder="example.com" value={b.website} onChange={(e) => set({ website: e.target.value })} /></Field>
      <Field label="Support email"><input type="email" required value={b.support_email} onChange={(e) => set({ support_email: e.target.value })} /></Field>
      <Field label="What does your business do?"><textarea rows={3} maxLength={600} value={b.about} onChange={(e) => set({ about: e.target.value })} /></Field>
      {(first || !b.consent) && <label className="consent"><input type="checkbox" required checked={b.consent} onChange={(e) => set({ consent: e.target.checked })} /><span>I will only add customers who have agreed to get a pass and updates from us.</span></label>}
      <ErrorNote>{error}</ErrorNote>
      <div className="actions start"><button className="btn primary" disabled={busy}>{busy ? 'Saving...' : first ? 'Continue to design' : 'Save'}</button>{saved && !first && <span className="muted" role="status">Saved. Website changes reach your pass the next time you publish.</span>}</div>
    </form>}
  </main>
}
