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
export type TextKind = 'text' | 'points' | 'level' | 'to_next' | 'name' | 'since' | 'member_id'
export type TextBlock = { id: string; type: TextKind; label: string; value: string }
export type ImageBlock = { id: string; type: 'image'; asset: string | null; ratio: number; fit: 'cover' | 'contain'; x: number; y: number; zoom: number; alt: string }
export type LinkBlock = { id: string; type: 'link'; kind: 'web' | 'phone' | 'email' | 'map'; label: string; value: string }
export type Block = TextBlock | ImageBlock | LinkBlock
export type Layout = {
  rows: TextBlock[][]; banner: ImageBlock | null; button: LinkBlock | null
  code: { type: 'QR_CODE' | 'AZTEC' | 'PDF_417' | 'NONE'; content: string; caption: string }
  above: (TextBlock | ImageBlock)[]; below: (TextBlock | ImageBlock)[]; images: ImageBlock[]; text: TextBlock[]; links: LinkBlock[]
  logo_style: 'round' | 'wide'; wide_logo: string | null; logo_scale: number; logo_color: string | null; show_website: boolean
}
export type Design = {
  brand_name: string; program_name: string; description: string; background_color: string; foreground_color: string; label_color: string
  balance_label: string; tier_label: string; tier_thresholds: Record<string, number>; logo_asset: string | null; icon_asset: string | null; layout: Layout
  sample_points?: number  // preview only: show the pass at this many points
}
export type Check = { level: 'error' | 'warn'; message: string; block: string }
export type Studio = { design: Design; has_draft: boolean; version: number; published_at: string | null; checks: Check[]; website: string; google: { available: boolean; live: boolean; error: string | null; installed: boolean }; google_check?: { confirmed: boolean; detail: string } | null; apple: { available: boolean } }
export type PastPass = { id: number; version: number | null; newest: boolean; users: number; at: string; design: Design }
export type Passes = { passes: PastPass[]; users: number; unknown: number }
export type Template = { id: number; name: string; shared: boolean; mine: boolean; design: Design }
export type Customer = { id: number; email: string; name: string; points_balance: number; tier: string; updates_suppressed: boolean; created_at: string; source: 'manual' | 'import' | 'join'; saved?: boolean }
export type JoinPage = { open: boolean; published: boolean; url: string | null }
export type ImportReport = { added: number; new: number; already: number; repeated: number; invalid: number; problems: { line: number; reason: string }[]; ignored_columns: string[]; sample: { email: string; first_name: string; last_name: string }[] }
export type WalletEvent = { id: number; platform: string; action: string; outcome: 'confirmed' | 'failed' | 'skipped' | 'info'; detail: string; created_at: string }
export type CustomerDetail = Customer & { passes: { google?: { google_has_users: boolean | null; google_removed_at: string | null } }; events: WalletEvent[]; install: { join_url: string | null; qr_svg: string | null } }
export type PushJob = { id: number; status: 'queued' | 'running' | 'done' | 'error'; events: WalletEvent[]; summary: { results?: { member_id: number; error?: string; google?: { updated: boolean; notified: boolean; why: string } }[] } | null }
export type UpdateLink = { label: string; url: string }
export type UpdateBody = { member_ids: number[]; change: { kind: 'none' | 'level' | 'set' | 'add'; level: string; value: number }; title: string; message: string; link: UpdateLink | null; notify: boolean }
export type SavedMessage = { id: number; name: string; title: string; message: string; link: UpdateLink | null }
export type UpdateSetup = { published: boolean; title: string; brand: string; points_label: string; level_label: string; percent: boolean; levels: { name: string; points: number }[]; saved: SavedMessage[] }
export type UpdatePlan = { people: { id: number; name: string; state: string; left: number; before: { points: number; level: string }; after: { points: number; level: string } }[]; counts: Record<string, number>; checks: { level: 'error' | 'warn'; message: string }[]; sample: { name: string; title: string; message: string; link: string } }
export type Words = { title: string; message: string }
export type PublishPlan = { people: number; notify: number; checks: UpdatePlan['checks']; sample: UpdatePlan['sample'] | null }
export type May = { can_publish: boolean; can_notify: boolean }
export type AgentRequest = { name: string; host: string; local: boolean; clients: { id: number; name: string }[]; open: number | null }
export type Agents = { url: string | null; connections: (May & { id: number; name: string; host: string; created_at: string; last_used_at: string | null })[] }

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
  publish: (notify: (Words & { key: string }) | null) => call<Studio & { job_id: number | null }>('POST', '/studio/publish', { notify }),
  previewPublish: (b: Words) => call<PublishPlan>('POST', '/studio/publish/preview', b),
  upload: (kind: 'logo' | 'wide' | 'image', file: File) => { const f = new FormData(); f.append('file', file); return call<{ name: string }>('POST', `/studio/assets/${kind}`, f) },
  testPass: () => call<{ url: string; qr: string }>('POST', '/studio/test-pass'),
  passes: () => call<Passes>('GET', '/studio/passes'),
  usePass: (id: number) => call<Studio>('POST', `/studio/passes/${id}/use`),
  keepDraft: () => call('POST', '/studio/passes/keep'),
  templates: () => call<Template[]>('GET', '/studio/templates'),
  saveTemplate: (b: { name: string; design: Design; shared: boolean; replace: boolean }) => call<Template[]>('POST', '/studio/templates', b),
  editTemplate: (id: number, b: { name: string; shared: boolean }) => call<Template[]>('PUT', `/studio/templates/${id}`, b),
  deleteTemplate: (id: number) => call<Template[]>('DELETE', `/studio/templates/${id}`),
  useTemplate: (id: number) => call<Studio>('POST', `/studio/templates/${id}/use`),
  customers: () => call<Customer[]>('GET', '/members'),
  customer: (id: number) => call<CustomerDetail>('GET', `/members/${id}`),
  addCustomer: (b: { email: string; first_name: string; last_name: string }) => call<Customer>('POST', '/members', b),
  importCustomers: (file: File, confirm = false) => { const f = new FormData(); f.append('file', file); if (confirm) { f.append('confirm', 'true'); f.append('consent', 'true') } return call<ImportReport>('POST', '/members/import', f) },
  joinPage: () => call<JoinPage>('GET', '/join-page'),
  setJoinPage: (open: boolean) => call<JoinPage>('PUT', '/join-page', { open }),
  refreshGoogle: (id: number) => call('POST', `/members/${id}/google/refresh`),
  updateSetup: () => call<UpdateSetup>('GET', '/updates'),
  previewUpdate: (b: UpdateBody) => call<UpdatePlan>('POST', '/updates/preview', b),
  sendUpdate: (b: UpdateBody, key: string) => call<{ job_id: number }>('POST', '/updates', { ...b, key }),
  saveMessage: (b: { name: string; title: string; message: string; link: UpdateLink | null }) => call<SavedMessage[]>('POST', '/updates/saved', b),
  deleteMessage: (id: number) => call<SavedMessage[]>('DELETE', `/updates/saved/${id}`),
  agentRequest: (id: string) => call<AgentRequest>('GET', `/agents/requests/${encodeURIComponent(id)}`),
  approveAgent: (id: string, b: May & { store_id: number }) => call<{ redirect: string }>('POST', `/agents/requests/${encodeURIComponent(id)}/approve`, b),
  denyAgent: (id: string) => call<{ redirect: string }>('POST', `/agents/requests/${encodeURIComponent(id)}/deny`),
  agents: () => call<Agents>('GET', '/agents'),
  changeAgent: (id: number, b: May) => call<Agents>('PUT', `/agents/${id}`, b),
  removeAgent: (id: number) => call<Agents>('DELETE', `/agents/${id}`),
  pushJob: (id: number) => call<PushJob>('GET', `/push/${id}`),
  automations: () => call<Automations>('GET', '/automations'),
  setNotifyCap: (notify_cap: number) => call<{ notify_cap: number; google_ceiling: number }>('PUT', '/automations/settings', { notify_cap }),
  createEndpoint: (b: EndpointIn) => call<Endpoint>('POST', '/automations/endpoints', b),
  updateEndpoint: (id: number, b: EndpointIn) => call<Endpoint>('PUT', `/automations/endpoints/${id}`, b),
  rotateSecret: (id: number) => call<Endpoint>('POST', `/automations/endpoints/${id}/secret`),
  deleteEndpoint: (id: number) => call('DELETE', `/automations/endpoints/${id}`),
  createRule: (endpointId: number, b: RuleIn) => call<Rule>('POST', `/automations/endpoints/${endpointId}/rules`, b),
  updateRule: (id: number, b: RuleIn) => call<Rule>('PUT', `/automations/rules/${id}`, b),
  deleteRule: (id: number) => call('DELETE', `/automations/rules/${id}`),
  saveCrm: (url: string, enabled: boolean) => call<Crm>('PUT', '/automations/crm', { url, enabled }),
  rotateCrmSecret: () => call<Crm>('POST', '/automations/crm/secret'),
  testCrm: () => call<{ ok: boolean; error: string }>('POST', '/automations/crm/test'),
  sendAllCrm: () => call<{ queued: number }>('POST', '/automations/crm/send-all'),
  retryCrm: () => call<{ queued: number }>('POST', '/automations/crm/retry'),
  deleteCrm: () => call('DELETE', '/automations/crm'),
  testFire: (endpointId: number, payload: unknown) => call<TestFire>('POST', `/automations/endpoints/${endpointId}/test`, { payload }),
  analytics: (preset: AnalyticsPreset, start?: string, end?: string) =>
    call<Analytics>('GET', `/analytics?preset=${preset}&tz=${encodeURIComponent(Intl.DateTimeFormat().resolvedOptions().timeZone || 'UTC')}${preset === 'custom' ? `&start=${start}&end=${end}` : ''}`),
}

export const assetUrl = (name: string | null) => (name ? `/api/studio/assets/${name}` : null)

// ---------------------------------------------------------------- automations (inbound webhooks)
export type Endpoint = { id: number; name: string; slug: string; url: string; enabled: boolean; reject_on_limit: boolean; idempotency_path: string; last_called_at: string | null; created_at: string; secret?: string }
export type EndpointIn = { name: string; enabled?: boolean; reject_on_limit?: boolean; idempotency_path?: string }
export type MatchCond = { path: string; op: string; value?: unknown }
export type RuleConfig = { match: MatchCond[]; identify: { path: string; by: 'email' | 'external_id' | 'serial' }; change: { kind: 'none' | 'level' | 'set' | 'add'; level?: string; from_path?: string; map?: Record<string, string>; value?: number }; title: string; message: string; notify: boolean }
export type Rule = { id: number; endpoint_id: number; name: string; position: number; enabled: boolean; config: RuleConfig }
export type RuleIn = { name: string; position?: number; enabled?: boolean; config: RuleConfig }
export type Catalog = { match_ops: [string, string][]; identify_by: [string, string][]; change_kinds: [string, string][]; levels: string[]; points_label: string; level_label: string; member_tokens: string[]; published: boolean; design: Design | null }
export type Automations = { endpoints: Endpoint[]; rules: Rule[]; settings: { notify_cap: number; google_ceiling: number }; catalog: Catalog; crm: Crm | null }
export type Crm = { url: string; enabled: boolean; waiting: number; failed: number; error: string; last_sent_at: string | null; have_pass: number; secret?: string }
export type TestFire = { matched_rule: string | null; member: { id: number; name: string; email: string } | string | null; reason?: string; detail?: string; on_phone?: boolean; change?: RuleConfig['change']; message?: string; notify?: boolean; would_fire?: boolean; notified_today?: number; cap?: number }

// ---------------------------------------------------------------- analytics
export type AnalyticsPreset = 'daily' | 'weekly' | 'monthly' | 'custom'
export type ActivityMetric = 'updates' | 'notifications' | 'suppressed' | 'webhooks_fired'
export type Analytics = {
  preset: string; range: { start: string; end: string }
  passes: { total: number; active_with_users: number; total_users: number; avg_users_per_pass: number }
  activity: { updates: number; silent_updates: number; notifications: number; suppressed: number; notified_share: number; trend: Record<ActivityMetric, { today: number; yesterday: number; change: number | null }> }
  webhooks: { received: number; fired: number; failed: number; by_reason: Record<string, number> }
  unit: 'hour' | 'day'; series: ({ at: string } & Record<ActivityMetric, number>)[]
}
