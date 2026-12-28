import { ArrowDownRight, ArrowUpRight, Minus } from 'lucide-react'

export function localDay(offset = 0) {
  const d = new Date(); d.setDate(d.getDate() + offset)
  return `${d.getFullYear()}-${String(d.getMonth() + 1).padStart(2, '0')}-${String(d.getDate()).padStart(2, '0')}`
}

/** A signed percent. There is no percent change from zero, so that case says how many more instead. */
export function Change({ now, before, upIsGood }: { now: number; before: number; upIsGood: boolean }) {
  if (now === before) return <span className="change"><Minus size={13} aria-hidden />No change</span>
  const up = now > before
  const text = before ? `${up ? '+' : '-'}${Math.abs(Math.round(((now - before) / before) * 100)).toLocaleString()}%` : `+${now.toLocaleString()} from 0`
  return <span className={`change ${up === upIsGood ? 'good' : 'bad'}`}>{up ? <ArrowUpRight size={13} aria-hidden /> : <ArrowDownRight size={13} aria-hidden />}{text}</span>
}
