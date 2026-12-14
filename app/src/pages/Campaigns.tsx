import { useMemo, useState } from 'react'
import { CalendarClock, ChevronRight, MoreHorizontal, Plus, Search, Send } from 'lucide-react'
import { Badge, Button, Card, PageHeading } from '../components'
import { money, people, type Campaign, type Notify } from '../data'

export default function Campaigns({ campaigns, openCampaign, notify }: { campaigns: Campaign[]; openCampaign: () => void; notify: Notify }) {
  const [search, setSearch] = useState('')
  const [filter, setFilter] = useState('All campaigns')
  const filtered = useMemo(() => campaigns.filter((c) => (filter === 'All campaigns' || c.status === filter) && c.name.toLowerCase().includes(search.toLowerCase())), [campaigns, filter, search])
  return <>
    <PageHeading eyebrow="Engage" title="Campaigns" description="The right message, at the right moment, on their lock screen."><Button icon={<Plus size={17} />} onClick={openCampaign}>Create campaign</Button></PageHeading>
    <div className="list-toolbar"><div className="search-box"><Search size={17} /><input aria-label="Search campaigns" placeholder="Search campaigns…" value={search} onChange={(e) => setSearch(e.target.value)} /></div><div className="filter-tabs">{['All campaigns', 'Sent', 'Draft', 'Scheduled'].map((f) => <button key={f} className={filter === f ? 'active' : ''} onClick={() => setFilter(f)}>{f}</button>)}</div></div>
    <Card className="full-list-card"><div className="table-wrap"><table><thead><tr><th>Campaign</th><th>Status</th><th>Recipients</th><th>Revenue</th><th>Last updated</th><th /></tr></thead><tbody>{filtered.map((campaign) => <tr key={campaign.id}><td><span className="campaign-cell-icon"><Send size={16} /></span><div><strong>{campaign.name}</strong><small className="table-subtitle">{campaign.type}</small></div></td><td><Badge tone={campaign.status === 'Sent' ? 'green' : campaign.status === 'Draft' ? 'neutral' : 'orange'}>{campaign.status}</Badge></td><td>{people(campaign.sent)}</td><td className="revenue">{money(campaign.revenue)}</td><td>{campaign.date}</td><td><button className="icon-button" aria-label={`More options for ${campaign.name}`} onClick={() => notify(`${campaign.name} is selected.`)}><MoreHorizontal size={19} /></button></td></tr>)}</tbody></table>{filtered.length === 0 && <div className="empty-state"><Send size={28} /><h3>No campaigns found</h3><p>Try another search or create a new campaign.</p></div>}</div></Card>
    <div className="split-feature"><Card><span className="feature-icon"><CalendarClock size={22} /></span><h3>Perfect timing, built in</h3><p>Schedule your message around product launches, seasonal moments and your customers’ routines.</p><button onClick={openCampaign}>Schedule a campaign<ChevronRight size={15} /></button></Card><Card><span className="feature-icon"><Send size={22} /></span><h3>Relevance drives results</h3><p>Send to customer segments that actually care, with messages tied to their membership and rewards.</p><button onClick={() => notify('Audience builder opened. Choose a segment when creating your campaign.')}>Explore your audience<ChevronRight size={15} /></button></Card></div>
  </>
}
