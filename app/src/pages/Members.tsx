import { useMemo, useState } from 'react'
import { ChevronRight, Download, Gift, Search, Users } from 'lucide-react'
import { Badge, Button, Card, PageHeading } from '../components'
import { members, money, type Notify } from '../data'

export default function Members({ notify }: { notify: Notify }) {
  const [search, setSearch] = useState('')
  const [tier, setTier] = useState('All tiers')
  const filtered = useMemo(() => members.filter((m) => (tier === 'All tiers' || m.tier === tier) && `${m.name} ${m.email}`.toLowerCase().includes(search.toLowerCase())), [tier, search])
  const exportMembers = () => {
    const csv = ['Name,Email,Tier,Points,Total spent', ...filtered.map((m) => [m.name, m.email, m.tier, m.points, m.spent].map((v) => `"${v}"`).join(','))].join('\n')
    const link = document.createElement('a')
    link.href = URL.createObjectURL(new Blob([csv], { type: 'text/csv' }))
    link.download = 'maison-noir-demo-members.csv'
    link.click()
    URL.revokeObjectURL(link.href)
    notify('Demo member list exported.')
  }
  return <>
    <PageHeading eyebrow="Your community" title="Members" description="Know your best customers. Help them get more from your brand."><Button variant="secondary" icon={<Download size={16} />} onClick={exportMembers}>Export list</Button></PageHeading>
    <div className="member-metrics"><Card><Users size={21} /><div><strong>3,842</strong><span>Pass holders</span></div><small>+12.8% this month</small></Card><Card><Gift size={21} /><div><strong>1,248</strong><span>Rewards redeemed</span></div><small>All-time</small></Card><Card><span className="gold-metric">$</span><div><strong>$186</strong><span>Average member spend</span></div><small>2.4× non-members</small></Card></div>
    <div className="list-toolbar"><div className="search-box"><Search size={17} /><input placeholder="Search members by name or email…" aria-label="Search members" value={search} onChange={(e) => setSearch(e.target.value)} /></div><select className="tier-filter" aria-label="Filter member tier" value={tier} onChange={(e) => setTier(e.target.value)}><option>All tiers</option><option>Gold</option><option>Silver</option><option>Bronze</option></select></div>
    <Card className="full-list-card"><div className="table-wrap"><table><thead><tr><th>Member</th><th>Tier</th><th>Points balance</th><th>Total spent</th><th>Last active</th><th /></tr></thead><tbody>{filtered.map((member) => <tr key={member.id} onClick={() => notify(`${member.name}: ${member.points} points, ${member.tier} member since ${member.joined}.`)}><td><span className="avatar" style={{ background: member.color }}>{member.initials}</span><div><strong>{member.name}</strong><small className="table-subtitle">{member.email}</small></div></td><td><Badge tone={member.tier === 'Gold' ? 'orange' : 'neutral'}>{member.tier}</Badge></td><td>{member.points.toLocaleString()} pts</td><td className="revenue">{money(member.spent)}</td><td>{member.lastActive}</td><td><ChevronRight size={17} className="muted" /></td></tr>)}</tbody></table>{filtered.length === 0 && <div className="empty-state"><Users size={28} /><h3>No members found</h3><p>Try a different name, email or tier.</p></div>}</div></Card>
  </>
}
