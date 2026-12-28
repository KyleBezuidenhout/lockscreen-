import type { Catalog, Design, RuleConfig } from '../api'

export const EXAMPLE = `{
  "deal": { "id": "D-1", "status": "Approved", "owner": "Sam" },
  "lead": { "email": "customer@example.com" }
}`
type Json = Record<string, unknown>
export const noValue = (op: string) => op === 'exists' || op === 'missing'

export function readSample(text: string): Json | null {
  try { const v: unknown = JSON.parse(text); return v && typeof v === 'object' && !Array.isArray(v) ? v as Json : null } catch { return null }
}

/** Every value in the example with the path the server reads it by: deal.status, items[0].id. Same paths as dig() in automations.py. */
export function fieldsOf(payload: Json | null): [string, string][] {
  const out: [string, string][] = []
  const walk = (v: unknown, path: string) => {
    if (out.length >= 200) return
    if (Array.isArray(v)) v.slice(0, 3).forEach((x, i) => walk(x, `${path}[${i}]`))
    else if (v && typeof v === 'object') for (const [k, x] of Object.entries(v)) { if (!/[.[\]]/.test(k)) walk(x, path ? `${path}.${k}` : k) }
    else if (path && v !== null) out.push([path, String(v)])
  }
  walk(payload, '')
  return out
}

/** Fields a message can hold: {{deal.owner}} allows plain names only. */
export const lines = (fields: [string, string][]) => fields.map(([p]) => p).filter((p) => /^[a-zA-Z0-9_.[\]]+$/.test(p)).slice(0, 12)
export const fillFields = (s: string, payload: Json | null) => { const f = new Map(fieldsOf(payload)); return s.replace(/\{\{\s*([a-zA-Z0-9_.[\]]+)\s*\}\}/g, (_, p: string) => f.get(p) ?? '') }
export const showsLevel = (d: Design) => /"type":"(level|points|to_next)"|\{(level|points|to_next)\}/.test(JSON.stringify(d.layout))

/** A rule in one sentence. */
export function sentence(c: RuleConfig, cat: Catalog): string {
  const ops = Object.fromEntries(cat.match_ops), stage = cat.level_label.toLowerCase() || 'level', points = cat.points_label.toLowerCase() || 'points', ch = c.change
  const when = c.match.length ? `When ${c.match.map((m) => `${m.path} ${ops[m.op] ?? m.op}${noValue(m.op) ? '' : ` "${Array.isArray(m.value) ? m.value.join('" or "') : m.value}"`}`).join(' and ')}` : 'Every time'
  const what = ch.kind === 'level' ? (ch.level ? `move them to ${ch.level}` : `set their ${stage} from ${ch.from_path} (${Object.entries(ch.map ?? {}).map(([a, b]) => `${a} to ${b}`).join(', ')})`)
    : ch.kind === 'set' ? `set ${points} to ${ch.from_path || ch.value}` : ch.kind === 'add' ? `add ${ch.from_path || ch.value} ${points}` : 'leave the pass as it is'
  return `${when}, ${what} and ${c.notify ? 'send a notification' : 'do not notify'}.`
}

/** Names a rule uses that the published pass no longer has. */
export const lost = (c: RuleConfig, cat: Catalog) => c.change.kind !== 'level' ? [] : [...new Set([c.change.level, ...Object.values(c.change.map ?? {})])].filter((l): l is string => !!l && !cat.levels.includes(l))
