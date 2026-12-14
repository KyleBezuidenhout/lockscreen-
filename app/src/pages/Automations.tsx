import { useState } from 'react'
import { ArrowUpRight, ChevronRight, Clock3, Gift, Heart, ShoppingCart, Sparkles, Zap } from 'lucide-react'
import { automations as initialAutomations, type Notify } from '../data'
import { Badge, Card, PageHeading, Toggle } from '../components'

const icons = { cart: ShoppingCart, sparkles: Sparkles, heart: Heart, gift: Gift }

export default function Automations({ notify }: { notify: Notify }) {
  const [items, setItems] = useState(initialAutomations)
  return <>
    <PageHeading eyebrow="Grow on autopilot" title="Automations" description="Thoughtful follow-ups that turn moments into lasting relationships." /><div className="automation-intro"><div><span className="feature-icon"><Zap size={24} /></span><div><h2>Set it up once. Grow every day.</h2><p>Connect your highest-intent customer moments to messages they’ll actually see.</p></div></div><Badge tone="green">{items.filter((i) => i.enabled).length} active automations</Badge></div>
    <div className="automation-intro"><div><span className="feature-icon"><Zap size={24} /></span><div><h2>Set it up once. Grow every day.</h2><p>Connect your highest-intent customer moments to messages they’ll actually see.</p></div></div><Badge tone="green">{items.filter((i) => i.enabled).length} active automations</Badge></div>
    <div className="automation-grid">{items.map((item) => { const Icon = icons[item.icon as keyof typeof icons]; return <Card className="automation-card" key={item.id}><div className="automation-top"><span className={`automation-icon ${item.enabled ? 'enabled' : ''}`}><Icon size={21} /></span><Toggle checked={item.enabled} label={`Toggle ${item.title}`} onChange={() => { setItems(items.map((i) => i.id === item.id ? { ...i, enabled: !i.enabled } : i)); notify(`${item.title} ${item.enabled ? 'paused' : 'activated'} in this demo.`) }} /></div><h3>{item.title}</h3><p>{item.description}</p><div className="automation-trigger"><span><Zap size={14} />{item.trigger}</span><span><Clock3 size={14} />{item.delay}</span></div><div className="automation-stats"><div><span>Conversion</span><strong>{item.enabled ? item.conversion : '—'}</strong></div><div><span>Revenue</span><strong>{item.enabled ? item.revenue : '—'}</strong></div><button className="icon-button" onClick={() => notify(`${item.title} settings opened.`)} aria-label={`Edit ${item.title}`}><ChevronRight size={19} /></button></div></Card>})}</div>
    <Card className="automation-footer"><span className="feature-icon"><Zap size={24} /></span><div><h3>Your customer journey, connected</h3><p>Start with a proven automation, then tailor the timing, audience and message to your brand.</p></div><button onClick={() => notify('Automation templates added to your workspace.')}>Browse templates<ArrowUpRight size={16} /></button></Card>
  </>
}
