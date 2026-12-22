import { useEffect, useState, type FormEvent } from 'react'
import { Download, FileUp } from 'lucide-react'
import { api, type ImportReport, type JoinPage } from '../api'
import { CopyButton, Dialog, ErrorNote, errorText, Switch } from '../ui'

const count = (n: number, one: string, many = `${one}s`) => `${n.toLocaleString()} ${n === 1 ? one : many}`

export function JoinPageDialog({ onClose }: { onClose: () => void }) {
  const [page, setPage] = useState<JoinPage | null>(null), [error, setError] = useState('')
  useEffect(() => { api.joinPage().then(setPage).catch((e) => setError(errorText(e))) }, [])
  const set = async (open: boolean) => { setError(''); try { setPage(await api.setJoinPage(open)) } catch (e) { setError(errorText(e)) } }
  return <Dialog title="Join page" onClose={onClose}>
    <p className="muted">One link and QR code for all your customers. They enter their name and email, then add the pass.</p>
    {page && !page.published && <p className="note">Publish your design first, then you can turn this on.</p>}
    {page && page.published && !page.url && <ErrorNote>Phones cannot reach the platform yet, so there is no link.</ErrorNote>}
    {page?.published && page.url && <Switch label="Let customers join" checked={page.open} onChange={set} />}
    {page?.open && page.url && <><img className="qr" src="/api/join-page/qr.svg" alt="QR code for your join page" />
      <input className="link-box" readOnly aria-label="Join page link" value={page.url} onFocus={(e) => e.target.select()} />
      <div className="actions"><a className="btn" href="/api/join-page/qr.png" download><Download size={16} />QR for print</a><CopyButton text={page.url} /></div></>}
    <ErrorNote>{error}</ErrorNote>
  </Dialog>
}

export function ImportDialog({ onClose, onAdded }: { onClose: () => void; onAdded: () => Promise<unknown> }) {
  const [file, setFile] = useState<File | null>(null), [report, setReport] = useState<ImportReport | null>(null), [done, setDone] = useState(false)
  const [consent, setConsent] = useState(false), [error, setError] = useState(''), [busy, setBusy] = useState(false)
  const run = async (fn: () => Promise<unknown>) => { setBusy(true); setError(''); try { await fn() } catch (e) { setError(errorText(e)) } finally { setBusy(false) } }
  const choose = (f: File | undefined) => f && run(async () => { setReport(null); setFile(f); setReport(await api.importCustomers(f)) })

  if (done && report) return <Dialog title={`${count(report.added, 'customer')} added`} onClose={onClose}>
    <p>Nobody has been contacted. Download their personal pass links and send them with your own email or text tool.</p>
    <div className="actions"><a className="btn" href="/api/members/links.csv" download><Download size={16} />Download pass links</a><button className="btn primary" onClick={onClose}>Done</button></div></Dialog>

  return <Dialog title="Import customers" onClose={onClose}><form onSubmit={(e: FormEvent) => { e.preventDefault(); if (file) run(async () => { setReport(await api.importCustomers(file, true)); setDone(true); await onAdded() }) }}>
    <p className="muted">Use a CSV whose first row names the columns. Email is required. First name, last name and customer ID are optional.</p>
    <label className="file-pick"><FileUp size={18} /><span>{file ? file.name : 'Choose a CSV file'}</span><input type="file" accept=".csv,.txt,text/csv" aria-label="CSV file" disabled={busy} onChange={(e) => { choose(e.target.files?.[0]); e.target.value = '' }} /></label>
    {report && <>
      <ul className="counts"><li><b>{count(report.new, 'new customer')}</b>{!!report.sample.length && <small>{report.sample.map((s) => `${s.first_name} ${s.last_name}`.trim() || s.email).join(', ')}{report.new > report.sample.length && '...'}</small>}</li>
        {!!report.already && <li>{report.already.toLocaleString()} already added, will not change</li>}
        {!!report.repeated && <li>{count(report.repeated, 'repeated row')} skipped</li>}
        {!!report.invalid && <li>{count(report.invalid, 'row')} cannot be used<small>{report.problems.slice(0, 5).map((p) => `Line ${p.line}: ${p.reason}`).join('. ')}{report.invalid > 5 && '...'}</small></li>}
        {!!report.ignored_columns.length && <li>Columns not used<small>{report.ignored_columns.join(', ')}</small></li>}</ul>
      {!!report.new && <label className="consent"><input type="checkbox" required checked={consent} onChange={(e) => setConsent(e.target.checked)} /><span>These customers agreed to get a pass and updates from us.</span></label>}
    </>}
    <ErrorNote>{error}</ErrorNote>
    {!!report?.new && <div className="actions"><button className="btn primary" disabled={busy}>{busy ? 'Adding...' : `Add ${count(report.new, 'customer')}`}</button></div>}
  </form></Dialog>
}
