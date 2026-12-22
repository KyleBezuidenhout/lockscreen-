// Same-origin API client. The session lives in an HTTP-only cookie the page cannot read.
export class ApiError extends Error {
  status: number
  constructor(status: number, message: string) { super(message); this.status = status }
}

async function call<T>(method: string, path: string, body?: unknown): Promise<T> {
  const form = body instanceof FormData
  let res: Response
  try {
    res = await fetch(`/api${path}`, {
      method, credentials: 'same-origin',
      headers: body && !form ? { 'Content-Type': 'application/json' } : undefined,
      body: form ? body : body === undefined ? undefined : JSON.stringify(body),
    })
  } catch { throw new ApiError(0, 'Cannot reach the server. Check your connection and try again.') }
  if (!res.ok) {
    let message = res.status >= 500 ? 'The server had a problem. Try again in a moment.' : `Request failed (${res.status})`
    try {
      const { detail } = await res.json()
      if (typeof detail === 'string') message = detail
      else if (Array.isArray(detail) && detail[0]) message = `${String(detail[0].loc?.at(-1) ?? '').replaceAll('_', ' ')}: ${String(detail[0].msg).replace('Value error, ', '')}`
    } catch { /* not json */ }
    throw new ApiError(res.status, message)
  }
  return res.json() as Promise<T>
}

export type Me = { email: string; name: string; is_admin: boolean; client: { id: number; name: string; status: string; onboarded: boolean } | null }
export type InviteInfo = { kind: 'client' | 'reset' | 'admin'; email: string; business_name: string }
export type ClientRow = { id: number; name: string; email: string | null; status: string; onboarded: boolean; customers: number; published_at: string | null; google_live: boolean; google_error: string | null }
export type InviteRow = { id: number; email: string; business_name: string; expires_at: string; expired: boolean }
export type Link = { email: string; link: string; expires_at: string }
export type Business = { brand_name: string; website: string; support_email: string; about: string; consent: boolean; onboarded: boolean }
export type Design = {
  brand_name: string; program_name: string; description: string; background_color: string; foreground_color: string; label_color: string
  balance_label: string; tier_label: string; show_balance: boolean; show_tier: boolean; show_member_name: boolean; show_member_since: boolean
  tier_thresholds: Record<string, number>; custom_fields: { label: string; value: string }[]
  logo_asset: string | null; icon_asset: string | null; hero_asset: string | null
}
export type Studio = { design: Design; has_draft: boolean; version: number; published_at: string | null; google: { available: boolean; live: boolean; error: string | null; installed: boolean }; apple: { available: boolean } }
export type Customer = { id: number; email: string; name: string; points_balance: number; tier: string; updates_suppressed: boolean; created_at: string; source: 'manual' | 'import' | 'join'; saved?: boolean }
export type JoinPage = { open: boolean; published: boolean; url: string | null }
export type ImportReport = { added: number; new: number; already: number; repeated: number; invalid: number; problems: { line: number; reason: string }[]; ignored_columns: string[]; sample: { email: string; first_name: string; last_name: string }[] }
export type WalletEvent = { id: number; platform: string; action: string; outcome: 'confirmed' | 'failed' | 'skipped' | 'info'; detail: string; created_at: string }
export type CustomerDetail = Customer & { passes: { google?: { google_has_users: boolean | null; google_removed_at: string | null } }; events: WalletEvent[]; install: { join_url: string | null; qr_svg: string | null } }
export type PushJob = { id: number; status: 'queued' | 'running' | 'done' | 'error'; events: WalletEvent[] }

export const api = {
  me: () => call<Me>('GET', '/auth/me'),
  login: (email: string, password: string) => call('POST', '/auth/login', { email, password }),
  logout: () => call('POST', '/auth/logout'),
  invite: (token: string) => call<InviteInfo>('POST', '/auth/invite', { token }),
  accept: (token: string, name: string, password: string) => call('POST', '/auth/invite/accept', { token, name, password }),
  clients: () => call<{ clients: ClientRow[]; invites: InviteRow[] }>('GET', '/admin/clients'),
  sendInvite: (email: string, business_name: string) => call<Link>('POST', '/admin/invites', { email, business_name }),
  revokeInvite: (id: number) => call('DELETE', `/admin/invites/${id}`),
  openClient: (id: number) => call<Me>('POST', `/admin/clients/${id}/open`),
  closeClient: () => call<Me>('POST', '/admin/close'),
  setActive: (id: number, active: boolean) => call('POST', `/admin/clients/${id}/status`, { active }),
  resetLink: (id: number) => call<Link>('POST', `/admin/clients/${id}/reset-link`),
  business: () => call<Business>('GET', '/business'),
  saveBusiness: (b: Omit<Business, 'onboarded'>) => call<Business>('PUT', '/business', b),
  studio: () => call<Studio>('GET', '/studio'),
  saveDraft: (d: Design) => call<Studio>('PUT', '/studio/draft', d),
  discardDraft: () => call<Studio>('DELETE', '/studio/draft'),
  publish: () => call<Studio>('POST', '/studio/publish'),
  upload: (kind: 'logo' | 'hero', file: File) => { const f = new FormData(); f.append('file', file); return call<{ name: string }>('POST', `/studio/assets/${kind}`, f) },
  testPass: () => call<{ url: string; qr: string }>('POST', '/studio/test-pass'),
  customers: () => call<Customer[]>('GET', '/members'),
  customer: (id: number) => call<CustomerDetail>('GET', `/members/${id}`),
  addCustomer: (b: { email: string; first_name: string; last_name: string }) => call<Customer>('POST', '/members', b),
  importCustomers: (file: File, confirm = false) => { const f = new FormData(); f.append('file', file); if (confirm) { f.append('confirm', 'true'); f.append('consent', 'true') } return call<ImportReport>('POST', '/members/import', f) },
  joinPage: () => call<JoinPage>('GET', '/join-page'),
  setJoinPage: (open: boolean) => call<JoinPage>('PUT', '/join-page', { open }),
  addPoints: (id: number, total: number) => call<{ balance: number }>('POST', `/members/${id}/orders`, { total }),
  refreshGoogle: (id: number) => call('POST', `/members/${id}/google/refresh`),
  push: (member_ids: number[], message: string) => call<{ job_id: number }>('POST', '/push', { member_ids, message: message || null }),
  pushJob: (id: number) => call<PushJob>('GET', `/push/${id}`),
}

export const assetUrl = (name: string | null) => (name ? `/api/studio/assets/${name}` : null)
