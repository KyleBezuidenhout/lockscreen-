import type { CSSProperties, ReactNode } from 'react'
import { ArrowUpRight, Bell, Check, ChevronDown, ChevronRight, Gem, LockKeyhole, X } from 'lucide-react'
import type { Page } from './data'

export function Logo({ small = false }: { small?: boolean }) {
  return <div className={`logo ${small ? 'small' : ''}`}><span className="logo-mark"><span /></span>{!small && <span>latch<span className="logo-dot">.</span></span>}</div>
}

export function PageHeading({ eyebrow, title, description, children }: { eyebrow?: string; title: string; description: string; children?: ReactNode }) {
  return <header className="page-heading"><div>{eyebrow && <span className="eyebrow">{eyebrow}</span>}<h1>{title}</h1><p>{description}</p></div><div className="heading-actions">{children}</div></header>
}

export function Card({ children, className = '' }: { children: ReactNode; className?: string }) {
  return <section className={`card ${className}`}>{children}</section>
}

export function Badge({ children, tone = 'neutral' }: { children: ReactNode; tone?: 'neutral' | 'green' | 'orange' | 'red' }) {
  return <span className={`badge ${tone}`}><i />{children}</span>
}

export function Button({ children, variant = 'primary', icon, onClick, type = 'button', disabled = false }: { children: ReactNode; variant?: 'primary' | 'secondary' | 'ghost'; icon?: ReactNode; onClick?: () => void; type?: 'submit' | 'button'; disabled?: boolean }) {
  return <button type={type} className={`button ${variant}`} onClick={onClick} disabled={disabled}>{children}{icon}</button>
}

export function EmptyButton({ children, onClick }: { children: ReactNode; onClick: () => void }) {
  return <button className="text-button" onClick={onClick}>{children}<ArrowUpRight size={15} /></button>
}

export function Phone({ message = 'Your VIP pass unlocked early access. 24h only.', points = 1240, color = '#e76338', compact = false }: { message?: string; points?: number; color?: string; compact?: boolean }) {
  return <div className={`phone ${compact ? 'compact' : ''}`}><div className="phone-screen"><div className="dynamic-island" /><div className="phone-status"><span>9:41</span><span>● ◒ ▰</span></div><div className="phone-date">Tuesday, May 26</div><h3>9:41</h3><div className="lock-notice"><div className="lock-notice-top"><span className="mini-app" style={{ background: color }}><LockKeyhole size={10} /></span><span>MAISON NOIR</span><small>now</small></div><p>{message}</p></div><div className={`wallet-card ${compact ? 'small' : ''}`} style={{ '--brand': color } as CSSProperties}><div className="card-top"><span className="brand-monogram">MN</span><Gem size={17} /></div><span className="wallet-tier">MAISON NOIR</span><h4>Gold member</h4><div className="points"><strong>{points.toLocaleString()}</strong><span>POINTS</span></div><div className="tier-track"><span style={{ width: `${Math.min(points / 20, 100)}%` }} /></div><div className="wallet-card-bottom"><span>MEMBER SINCE 2026</span><span className="qr-mini" /></div></div><div className="phone-glow" /><div className="phone-home" /></div></div>
}

export function Toggle({ checked, onChange, label }: { checked: boolean; onChange: () => void; label: string }) {
  return <button className={`toggle ${checked ? 'on' : ''}`} aria-label={label} aria-checked={checked} role="switch" onClick={onChange}><span /></button>
}

export function Modal({ title, subtitle, children, onClose }: { title: string; subtitle?: string; children: ReactNode; onClose: () => void }) {
  return <div className="modal-backdrop" onMouseDown={onClose}><div className="modal" role="dialog" aria-modal="true" aria-label={title} onMouseDown={(e) => e.stopPropagation()}><button className="modal-close icon-button" aria-label="Close dialog" onClick={onClose}><X size={20} /></button><span className="modal-icon"><Bell size={22} /></span><h2>{title}</h2>{subtitle && <p className="modal-subtitle">{subtitle}</p>}{children}</div></div>
}

export function SetupRow({ done, title, text, action, onClick }: { done: boolean; title: string; text: string; action: string; onClick: () => void }) {
  return <div className={`setup-row ${done ? 'done' : ''}`}><span className="setup-check">{done && <Check size={14} />}</span><div><strong>{title}</strong><p>{text}</p></div>{done ? <span className="complete-label">Complete</span> : <button onClick={onClick}>{action}<ChevronRight size={15} /></button>}</div>
}

export function SectionTitle({ title, description, action }: { title: string; description?: string; action?: ReactNode }) {
  return <div className="section-title"><div><h2>{title}</h2>{description && <p>{description}</p>}</div>{action}</div>
}

export function StoreSelector() {
  return <button className="store-selector"><span className="store-icon">M</span><span><strong>Maison Noir</strong><small>maisonnoir.com</small></span><ChevronDown size={14} /></button>
}

export function FooterNote() {
  return <div className="footer-note"><span className="status-dot" />All systems operational<span>·</span> Demo workspace<span className="footer-links">Help & resources <ChevronRight size={13} /></span></div>
}

export type Notify = (message: string) => void
export type Navigate = (page: Page) => void
