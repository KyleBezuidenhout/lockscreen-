import { useEffect, useRef, useState } from 'react'
import { ArrowLeft, Bell, BellOff } from 'lucide-react'
import { api, type Design, type PublishPlan, type Words } from '../api'
import { Dialog, ErrorNote, errorText, Field } from '../ui'
import { Checks, count, LockCard, MessageBox } from './Update'

/** Asks how a published design should reach the people who already have the pass: silently, or with a notification. */
export default function Publish({ design, onClose, onPublish }: { design: Design; onClose: () => void; onPublish: (notify: (Words & { key: string }) | null) => Promise<void> }) {
  const [plan, setPlan] = useState<{ of: Words; data: PublishPlan } | null>(null), [writing, setWriting] = useState(false)
  const [words, setWords] = useState<Words>({ title: '', message: `Your ${design.brand_name} pass was just updated. Open it to see what is new.` })
  const [error, setError] = useState(''), [busy, setBusy] = useState<'' | 'silent' | 'notify'>('')
  const key = useRef(crypto.randomUUID())
  useEffect(() => {
    let stale = false
    const t = setTimeout(() => api.previewPublish(words).then((data) => { if (!stale) { setPlan({ of: words, data }); setError('') } }).catch((e) => { if (!stale) setError(errorText(e)) }), 250)
    return () => { stale = true; clearTimeout(t) }
  }, [words])

  const p = plan?.data, errors = p?.checks.filter((c) => c.level === 'error') ?? [], warns = p?.checks.filter((c) => c.level === 'warn') ?? []
  const go = async (how: 'silent' | 'notify') => { setBusy(how); setError(''); try { await onPublish(how === 'notify' ? { ...words, key: key.current } : null) } catch (e) { setError(errorText(e)); setBusy('') } }
  const close = () => { if (!busy) onClose() }

  if (writing) return <Dialog wide title="Write the notification" onClose={close}><form onSubmit={(e) => { e.preventDefault(); void go('notify') }}>
    <div className="update"><div className="update-form">
      <Field label="Title"><input maxLength={60} placeholder={design.program_name} value={words.title} onChange={(e) => setWords({ ...words, title: e.target.value })} /></Field>
      <MessageBox value={words.message} onChange={(message) => setWords({ ...words, message })} names={{ level: design.tier_label, points: design.balance_label }} />
    </div><div className="update-side">
      <div className="lock" aria-label="Notification preview"><small>On the lock screen</small><LockCard title={p?.sample?.title || design.program_name} message={p?.sample?.message ?? ''} /><small>Google decides the final look, and whether a phone shows it.</small></div>
      <Checks errors={errors} warns={warns} />
    </div></div>
    <ErrorNote>{error}</ErrorNote>
    <div className="actions"><button type="button" className="btn" disabled={!!busy} onClick={() => setWriting(false)}><ArrowLeft size={16} />Back</button><button className="btn primary" disabled={!!busy || plan?.of !== words || !!errors.length || !p?.notify}>{busy ? 'Publishing...' : p?.notify ? `Publish and notify ${count(p.notify)}` : 'Nobody can be notified'}</button></div>
  </form></Dialog>

  return <Dialog title="How should this update go out?" onClose={close}>
    <p>{!p ? 'Checking who has this pass...' : p.people ? <><b>{count(p.people)}</b> {p.people === 1 ? 'has' : 'have'} this pass in their wallet. Either way, their pass changes to the new design.</> : 'Nobody has this pass in their wallet yet, so there is nobody to notify.'}</p>
    <ul className="ways">
      <li><BellOff size={18} /><div><b>Update silently</b><p>The pass changes, but phones show nothing. People see the new design the next time they open it.</p></div></li>
      <li><Bell size={18} /><div><b>Notify</b><p>The pass changes, and a notification goes to the phone of every person who has it. You write the message next. Google allows 3 a day per person.</p></div></li>
    </ul>
    <ErrorNote>{error}</ErrorNote>
    <div className="actions"><button className="btn" disabled={!!busy} onClick={() => go('silent')}>{busy ? 'Publishing...' : 'Update silently'}</button><button className="btn primary" disabled={!!busy || !p?.people} onClick={() => setWriting(true)}><Bell size={16} />Notify</button></div>
  </Dialog>
}
