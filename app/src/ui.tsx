import { useEffect, useRef, useState, type ReactNode } from 'react'
import { Check, Copy, X } from 'lucide-react'

export const errorText = (e: unknown) => (e instanceof Error ? e.message : 'Something went wrong')
export const day = (iso: string) => new Date(iso).toLocaleDateString(undefined, { day: 'numeric', month: 'short', year: 'numeric' })

export function Logo() {
  return <span className="logo"><svg viewBox="0 0 28 28" width="26" height="26" aria-hidden="true"><rect width="28" height="28" rx="8" fill="currentColor" /><path d="M5.5 16.5c2.8 0 2.8-5 5.7-5s2.8 5 5.6 5 2.9-5 5.7-5" fill="none" stroke="var(--paper)" strokeWidth="2.4" strokeLinecap="round" /></svg>Superwave Passes</span>
}

export function Field({ label, hint, children }: { label: string; hint?: ReactNode; children: ReactNode }) {
  return <label className="field"><span>{label}</span>{children}{hint && <small>{hint}</small>}</label>
}

export function Switch({ label, checked, onChange }: { label: string; checked: boolean; onChange: (v: boolean) => void }) {
  return <label className="switch"><span>{label}</span><input type="checkbox" role="switch" checked={checked} onChange={(e) => onChange(e.target.checked)} /></label>
}

export function Tag({ tone = 'plain', children }: { tone?: 'plain' | 'good' | 'warn' | 'bad'; children: ReactNode }) {
  return <span className={`tag ${tone}`}>{children}</span>
}

export function ErrorNote({ children }: { children: ReactNode }) {
  return children ? <p className="error" role="alert">{children}</p> : null
}

export function CopyButton({ text, label = 'Copy link' }: { text: string; label?: string }) {
  const [done, setDone] = useState(false)
  return <button type="button" className="btn" onClick={async () => { await navigator.clipboard.writeText(text); setDone(true); setTimeout(() => setDone(false), 2000) }}>{done ? <Check size={16} /> : <Copy size={16} />}{done ? 'Copied' : label}</button>
}

export function Dialog({ title, children, onClose, wide }: { title: string; children: ReactNode; onClose: () => void; wide?: boolean }) {
  const ref = useRef<HTMLDialogElement>(null)
  useEffect(() => { const d = ref.current; d?.showModal(); d?.querySelector<HTMLElement>('form input, form textarea')?.focus(); return () => d?.close() }, [])
  return <dialog ref={ref} className={wide ? 'wide' : undefined} aria-label={title} onCancel={(e) => { e.preventDefault(); onClose() }} onMouseDown={(e) => { if (e.target === ref.current) onClose() }}>
    <div className="dialog-body"><header><h2>{title}</h2><button type="button" className="icon-btn" aria-label="Close" onClick={onClose}><X size={18} /></button></header>{children}</div>
  </dialog>
}
