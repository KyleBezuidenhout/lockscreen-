// Client for the internal wallet-slice backend (admin API on 127.0.0.1:8000, no auth).
export const API_URL: string = (import.meta.env.VITE_API_URL as string | undefined) ?? 'http://127.0.0.1:8000'

async function call<T>(path: string, init?: RequestInit): Promise<T> {
  const res = await fetch(`${API_URL}${path}`, { ...init, headers: init?.body instanceof FormData ? init?.headers : { 'Content-Type': 'application/json', ...init?.headers } })
  if (!res.ok) {
    let detail = `${res.status} ${res.statusText}`
    try { const body = await res.json(); detail = typeof body.detail === 'string' ? body.detail : JSON.stringify(body.detail ?? body) } catch { /* not json */ }
    throw new Error(detail)
  }
  return res.json() as Promise<T>
}

export type Status = { store: { name: string; domain: string }; google_configured: boolean; apple_configured: boolean; public_base_url: string | null; public_base_url_https: boolean; app_secret_set: boolean; points_per_currency_unit: number }
export type Template = { brand_name: string; program_name: string; description: string; background_color: string; foreground_color: string; label_color: string; balance_label: string; tier_label: string; show_member_name: boolean; show_member_since: boolean; tier_thresholds: Record<string, number>; logo_asset: string | null; icon_asset: string | null; version: number; updated_at: string }
export type MemberSummary = { id: number; email: string; first_name: string; last_name: string; name: string; serial_number: string; points_balance: number; lifetime_points: number; tier: string; pass_message: string | null; created_at: string }
export type WalletEvent = { id: number; job_id: number | null; member_id: number | null; platform: string; action: string; outcome: 'confirmed' | 'failed' | 'skipped' | 'info'; detail: string; created_at: string }
export type PassInfo = { identifier: string; confirmed_balance: number | null; confirmed_at: string | null; content_updated_at: string; google_has_users: boolean | null; registered_devices: number }
export type LedgerRow = { id: number; kind: string; points: number; balance_after: number; idempotency_key: string; source_type: string; source_id: string; note: string; created_at: string }
export type MemberDetail = MemberSummary & { passes: Partial<Record<'apple' | 'google', PassInfo>>; reconciliation: { cached_balance: number; ledger_sum: number; last_balance_after: number; ok: boolean }; ledger: LedgerRow[]; events: WalletEvent[]; install: { join_url: string | null; qr_svg: string | null; apple_pkpass: string } }
export type OrderResult = { order_id: string; replayed: boolean; points_awarded: number; balance: number; push_job_id: number | null }
export type PushJob = { id: number; status: 'queued' | 'running' | 'done' | 'error'; member_ids: number[]; message: string | null; events: WalletEvent[]; summary: unknown }

export const api = {
  status: () => call<Status>('/api/status'),
  template: () => call<Template>('/api/pass-template'),
  saveTemplate: (t: Omit<Template, 'logo_asset' | 'icon_asset' | 'version' | 'updated_at'>) => call<Template>('/api/pass-template', { method: 'PUT', body: JSON.stringify(t) }),
  uploadAsset: (kind: 'logo' | 'icon', file: File) => { const fd = new FormData(); fd.append('file', file); return call<Template>(`/api/pass-template/assets/${kind}`, { method: 'POST', body: fd }) },
  members: () => call<MemberSummary[]>('/api/members'),
  member: (id: number) => call<MemberDetail>(`/api/members/${id}`),
  createMember: (body: { email: string; first_name: string; last_name: string }) => call<MemberSummary>('/api/members', { method: 'POST', body: JSON.stringify(body) }),
  addOrder: (id: number, body: { external_order_id?: string; total: number }) => call<OrderResult>(`/api/members/${id}/orders`, { method: 'POST', body: JSON.stringify(body) }),
  googleSaveLink: (id: number) => call<{ save_url: string }>(`/api/members/${id}/google/save-link`, { method: 'POST' }),
  googleRefresh: (id: number) => call<{ has_users: boolean | null }>(`/api/members/${id}/google/refresh`, { method: 'POST' }),
  push: (member_ids: number[], message?: string) => call<{ job_id: number }>('/api/push', { method: 'POST', body: JSON.stringify({ member_ids, message: message || null }) }),
  pushJob: (id: number) => call<PushJob>(`/api/push/${id}`),
}

export const assetUrl = (path: string) => `${API_URL}${path}`
