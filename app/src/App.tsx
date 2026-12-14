import { useEffect, useRef, useState } from 'react'
import { BarChart3, BellRing, ChevronDown, ChevronRight, CircleHelp, Gift, LayoutDashboard, LogOut, Menu, Palette, Send, Settings, Sparkles, Users, X, Zap } from 'lucide-react'
import { Logo, Modal, Button, StoreSelector, FooterNote, type Navigate } from './components'
import { initialCampaigns, type Campaign, type Page } from './data'
import Overview from './pages/Overview'
import Campaigns from './pages/Campaigns'
import Automations from './pages/Automations'
import Loyalty from './pages/Loyalty'
import Members from './pages/Members'
import PassDesigner from './pages/PassDesigner'
import Analytics from './pages/Analytics'
import SettingsPage from './pages/Settings'
import './index.css'

const navGroups = [{ label: 'Workspace', items: [{ id: 'overview' as Page, label: 'Overview', icon: LayoutDashboard }, { id: 'campaigns' as Page, label: 'Campaigns', icon: Send }, { id: 'automations' as Page, label: 'Automations', icon: Zap }] }, { label: 'Retain & reward', items: [{ id: 'loyalty' as Page, label: 'Loyalty & referrals', icon: Gift }, { id: 'members' as Page, label: 'Members', icon: Users }, { id: 'pass' as Page, label: 'Wallet pass', icon: Palette }] }, { label: 'Insights', items: [{ id: 'analytics' as Page, label: 'Analytics', icon: BarChart3 }] }]
const titles: Record<Page, string> = { overview: 'Overview', campaigns: 'Campaigns', automations: 'Automations', loyalty: 'Loyalty', members: 'Members', pass: 'Pass designer', analytics: 'Analytics', settings: 'Settings' }

export default function App() {
  const [page, setPage] = useState<Page>('overview')
  const [campaigns, setCampaigns] = useState<Campaign[]>(initialCampaigns)
  const [campaignOpen, setCampaignOpen] = useState(false)
  const [campaignName, setCampaignName] = useState('')
  const [message, setMessage] = useState('Your VIP pass unlocked early access. 24h only.')
  const [audience, setAudience] = useState('All pass holders')
  const [color, setColor] = useState('#e76338')
  const [toast, setToast] = useState('')
  const [mobileOpen, setMobileOpen] = useState(false)
  const [profileOpen, setProfileOpen] = useState(false)
  const toastTimer = useRef<ReturnType<typeof setTimeout>>(null)
  useEffect(() => { window.scrollTo(0, 0); setMobileOpen(false) }, [page])
  const navigate: Navigate = (next) => { setPage(next); setProfileOpen(false) }
  const notify = (text: string) => { setToast(text); if (toastTimer.current) clearTimeout(toastTimer.current); toastTimer.current = setTimeout(() => setToast(''), 4000) }
  const createCampaign = (e: React.FormEvent) => {
    e.preventDefault()
    if (!campaignName.trim()) return
    setCampaigns([{ id: crypto.randomUUID(), name: campaignName, type: 'Campaign', status: 'Draft', sent: 0, revenue: 0, date: 'May 26', message }, ...campaigns])
    setCampaignOpen(false); setCampaignName(''); navigate('campaigns'); notify('Draft campaign created. Nothing was sent.')
  }
  return <div className="app-shell">
    <aside className={`sidebar ${mobileOpen ? 'mobile-open' : ''}`}><div className="sidebar-top"><Logo /><button className="mobile-close icon-button" onClick={() => setMobileOpen(false)} aria-label="Close navigation"><X size={20} /></button></div><StoreSelector /><nav className="sidebar-nav">{navGroups.map((group) => <div className="nav-group" key={group.label}><span className="nav-label">{group.label}</span>{group.items.map((item) => { const Icon = item.icon; return <button className={`nav-item ${page === item.id ? 'active' : ''}`} key={item.id} onClick={() => navigate(item.id)}><Icon size={18} /><span>{item.label}</span>{item.id === 'campaigns' && <span className="nav-count">{campaigns.length}</span>}</button> })}</div>)}</nav><div className="sidebar-bottom"><div className="sidebar-growth"><span className="growth-icon"><Sparkles size={18} /></span><strong>Make every message count</strong><p>Your customers are already listening. Give them a reason to return.</p><button onClick={() => navigate('loyalty')}>Grow with loyalty<ChevronRight size={14} /></button></div><button className="nav-item" onClick={() => navigate('settings')}><Settings size={18} />Settings</button><button className="nav-item" onClick={() => notify('Help center: design a useful pass, connect your store, then start with a loyalty update.')}><CircleHelp size={18} />Help & resources</button><div className="sidebar-user"><span className="avatar">AN</span><div><strong>Alex Noir</strong><small>Growth plan · Demo</small></div><ChevronDown size={14} /></div></div></aside>
    {mobileOpen && <div className="mobile-overlay" onClick={() => setMobileOpen(false)} />}
    <main className="main-content"><header className="mobile-header"><button className="icon-button" onClick={() => setMobileOpen(true)} aria-label="Open navigation"><Menu size={22} /></button><Logo small /><span>{titles[page]}</span></header><div className="topbar"><span className="demo-label"><span className="status-dot" />Demo workspace</span><div className="topbar-right"><span>No real messages will be sent</span><span className="topbar-separator" /><button className="icon-button" aria-label="Help" onClick={() => notify('Start with your pass design. All content stays in this local demo.')}><CircleHelp size={18} /></button><div className="profile-wrap"><button className="avatar profile-avatar" onClick={() => setProfileOpen(!profileOpen)}>AN</button>{profileOpen && <div className="profile-menu"><strong>Alex Noir</strong><small>alex@maisonnoir.com</small><button onClick={() => navigate('settings')}><Settings size={16} />Workspace settings</button><button onClick={() => { setProfileOpen(false); notify('You are using the demo workspace.') }}><LogOut size={16} />Demo mode</button></div>}</div></div></div><div className="page-content">{page === 'overview' && <Overview navigate={navigate} notify={notify} openCampaign={() => setCampaignOpen(true)} />}{page === 'campaigns' && <Campaigns campaigns={campaigns} openCampaign={() => setCampaignOpen(true)} notify={notify} />}{page === 'automations' && <Automations notify={notify} />}{page === 'loyalty' && <Loyalty notify={notify} />}{page === 'members' && <Members notify={notify} />}{page === 'pass' && <PassDesigner color={color} setColor={setColor} message={message} setMessage={setMessage} notify={notify} />}{page === 'analytics' && <Analytics />}{page === 'settings' && <SettingsPage notify={notify} />}<FooterNote /></div></main>
    {campaignOpen && <Modal title="Create a campaign" subtitle="A timely message for the customers you want to bring back." onClose={() => setCampaignOpen(false)}><form onSubmit={createCampaign}><label>Campaign name<input autoFocus placeholder="e.g. Early access for our VIPs" value={campaignName} onChange={(e) => setCampaignName(e.target.value)} required /></label><label>Audience<select value={audience} onChange={(e) => setAudience(e.target.value)}><option>All pass holders</option><option>Gold members</option><option>Silver members</option><option>New members</option></select></label><label>Message<textarea value={message} onChange={(e) => setMessage(e.target.value)} maxLength={110} required /><small className="field-help">{message.length}/110 characters</small></label><div className="campaign-audience"><Users size={18} /><span><strong>{audience}</strong><small>Demo audience · no real recipients</small></span></div><div className="modal-actions"><Button variant="secondary" onClick={() => setCampaignOpen(false)}>Cancel</Button><Button type="submit" icon={<ChevronRight size={16} />}>Save as draft</Button></div></form></Modal>}
    {toast && <div className="toast"><span><BellRing size={19} /></span>{toast}<button className="icon-button" onClick={() => setToast('')} aria-label="Dismiss notification"><X size={16} /></button></div>}
  </div>
}
