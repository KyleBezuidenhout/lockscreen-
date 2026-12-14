export type Page = 'overview' | 'campaigns' | 'automations' | 'loyalty' | 'members' | 'pass' | 'analytics' | 'settings'
export type Notify = (message: string) => void
export type Navigate = (page: Page) => void

export type Campaign = {
  id: string
  name: string
  type: string
  status: 'Sent' | 'Draft' | 'Scheduled'
  sent: number
  revenue: number
  date: string
  message: string
}

export const initialCampaigns: Campaign[] = [
  { id: 'c1', name: 'A little something for our VIPs', type: 'Campaign', status: 'Sent', sent: 2480, revenue: 18420, date: 'May 22', message: 'Your VIP pass unlocked early access. 24h only.' },
  { id: 'c2', name: 'Weekend ritual', type: 'Campaign', status: 'Sent', sent: 1834, revenue: 12480, date: 'May 18', message: 'Your weekend edit is here. Discover what’s new.' },
  { id: 'c3', name: 'Welcome to the inner circle', type: 'Campaign', status: 'Sent', sent: 1491, revenue: 8960, date: 'May 11', message: 'Welcome to the inner circle. Your membership starts here.' },
  { id: 'c4', name: 'Your new arrivals are here', type: 'Campaign', status: 'Draft', sent: 0, revenue: 0, date: 'May 23', message: 'New arrivals, just for you. Explore the collection.' },
]

export const automations = [
  { id: 'cart', title: 'Abandoned cart recovery', description: 'Bring customers back while their interest is still high.', trigger: 'Checkout started', delay: 'After 30 minutes', conversion: '18.4%', revenue: '$8,420', enabled: true, icon: 'cart' },
  { id: 'welcome', title: 'A memorable welcome', description: 'Make a first impression with your brand on their lock screen.', trigger: 'Pass installed', delay: 'Immediately', conversion: '12.8%', revenue: '$4,230', enabled: true, icon: 'sparkles' },
  { id: 'winback', title: 'We miss you', description: 'Re-engage customers before they slip away.', trigger: '60 days inactive', delay: 'Once per customer', conversion: '8.2%', revenue: '$2,840', enabled: false, icon: 'heart' },
  { id: 'post', title: 'The perfect next thing', description: 'Turn a first order into a lasting relationship.', trigger: 'Order fulfilled', delay: 'After 7 days', conversion: '14.6%', revenue: '$3,760', enabled: true, icon: 'gift' },
]

export const members = [
  { id: '1', name: 'Olivia Martin', email: 'olivia.martin@example.com', tier: 'Gold', points: 1480, spent: 1420, joined: 'Feb 14, 2026', lastActive: '2 hours ago', initials: 'OM', color: '#d5bd99' },
  { id: '2', name: 'Liam Anderson', email: 'liam.anderson@example.com', tier: 'Silver', points: 720, spent: 890, joined: 'Mar 2, 2026', lastActive: 'Yesterday', initials: 'LA', color: '#a6aeb2' },
  { id: '3', name: 'Sophia Wilson', email: 'sophia.wilson@example.com', tier: 'Gold', points: 1210, spent: 1240, joined: 'Jan 26, 2026', lastActive: '3 days ago', initials: 'SW', color: '#cb9c80' },
  { id: '4', name: 'Noah Thompson', email: 'noah.thompson@example.com', tier: 'Bronze', points: 260, spent: 310, joined: 'Apr 18, 2026', lastActive: '1 week ago', initials: 'NT', color: '#c99a76' },
  { id: '5', name: 'Isabella Garcia', email: 'isabella.garcia@example.com', tier: 'Silver', points: 830, spent: 760, joined: 'Apr 12, 2026', lastActive: '4 days ago', initials: 'IG', color: '#b5a497' },
  { id: '6', name: 'Ethan Davis', email: 'ethan.davis@example.com', tier: 'Gold', points: 1720, spent: 1890, joined: 'Dec 8, 2025', lastActive: 'Just now', initials: 'ED', color: '#b18465' },
  { id: '7', name: 'Mia Rodriguez', email: 'mia.rodriguez@example.com', tier: 'Bronze', points: 180, spent: 190, joined: 'May 20, 2026', lastActive: 'Today', initials: 'MR', color: '#be9084' },
  { id: '8', name: 'James Miller', email: 'james.miller@example.com', tier: 'Silver', points: 540, spent: 640, joined: 'Mar 29, 2026', lastActive: '5 days ago', initials: 'JM', color: '#989489' },
]

export const chartData = [
  { day: 'May 1', revenue: 1400, orders: 8 }, { day: 'May 4', revenue: 2800, orders: 16 },
  { day: 'May 7', revenue: 1800, orders: 11 }, { day: 'May 10', revenue: 3600, orders: 21 },
  { day: 'May 13', revenue: 5200, orders: 30 }, { day: 'May 16', revenue: 4700, orders: 28 },
  { day: 'May 19', revenue: 7800, orders: 44 }, { day: 'May 22', revenue: 6400, orders: 38 },
  { day: 'May 25', revenue: 9200, orders: 51 },
]

export const money = (amount: number) => `$${amount.toLocaleString('en-US')}`
export const people = (amount: number) => amount.toLocaleString('en-US')
