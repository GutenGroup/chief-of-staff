// Pure: the values on a card that the owner may need elsewhere, each exactly as written.
// No engine calls here, so it can be tested on its own (tests/test_sidebar_copyables.mts).
import type { Action } from './actions'

export type Copyable = { label: string; value: string }

const CUR = '(?:USD|EUR|GBP|SEK|NOK|DKK|CHF|CAD|AUD|JPY|BTC|ETH|USDT|USDC|SATS|sats|kr|[$€£¥₿])'
const NUM = '(?:\\d{1,3}(?:,\\d{3})+(?:\\.\\d+)?|\\d{1,3}(?:[. \\u00a0]\\d{3})+,\\d{1,2}|\\d+(?:[.,]\\d+)?)'
const END = '(?![A-Za-z0-9_])'
const START = '(?<![A-Za-z0-9_])'

type Rule = { label: string; re: RegExp; ok?: (v: string) => boolean } // label '' = claim the span, offer nothing
const digits = (v: string) => (v.match(/\d/g) || []).length
const mixed = (v: string) => /\d/.test(v) && /[A-Za-z]/.test(v)
const rule = (label: string, src: string, flags = '', ok?: Rule['ok']): Rule => ({ label, re: new RegExp(src, `dg${flags}`), ok })

// Order matters: an earlier rule claims its characters, so a number inside a link is not offered twice.
// A capture group, when there is one, is the value (the amount without its currency, a path without its quotes).
const RULES: Rule[] = [
  rule('Link', '\\b[a-z][a-z0-9+.-]*://[^\\s<>"\'`|…]+', 'i'),
  rule('Email', `${START}[A-Za-z0-9._%+-]+@[A-Za-z0-9-]+(?:\\.[A-Za-z0-9-]+)*\\.[A-Za-z]{2,}${END}`),
  rule('Link', '(?<![\\w@./-])(?:[a-z0-9-]+\\.)+(?:com|org|net|io|ai|app|dev)/[^\\s<>"\'`|…]*', 'i'),
  rule('File path', '`((?:~|\\.{1,2})?/[^`\\n]*/?[^`\\n/ ])`'),
  rule('File path', '"((?:~|\\.{1,2})?/[^"\\n]*/[^"\\n]*[^"\\n/ ])"'),
  rule('File path', '(?<![\\w:/.~-])(?:(?:~|\\.{1,2})/[\\w.@%+=-]+(?:/[\\w.@%+=-]+)*/?|/[\\w.@%+=-]+(?:/[\\w.@%+=-]+)+/?)'),
  rule('File path', '(?<![\\w:/.~-])(?:[\\w.@-]+/)+[\\w.@-]*\\.[A-Za-z][A-Za-z0-9]{0,7}(?![\\w/])'),
  rule('IBAN', `${START}[A-Z]{2}\\d{2}(?:[A-Z0-9]{11,30}|(?: [A-Z0-9]{4})(?: (?=[A-Z]{0,3}\\d)[A-Z0-9]{4}){1,6}(?: (?=[A-Z]{0,3}\\d)[A-Z0-9]{1,3})?)${END}`),
  rule('Bitcoin address', `${START}(?:(?:bc1|tb1)[02-9ac-hj-np-z]{11,87}|(?:BC1|TB1)[02-9AC-HJ-NP-Z]{11,87})${END}`),
  rule('Bitcoin address', `${START}[13][1-9A-HJ-NP-Za-km-z]{25,34}${END}`, '', mixed),
  rule('Address', `${START}0x[0-9a-fA-F]{40}${END}`),
  rule('Hash', `${START}0x[0-9a-fA-F]{16,}${END}`),
  rule('ID', `${START}(?:local_)?[0-9a-fA-F]{8}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{12}${END}`),
  rule('', '(?<![\\w-])\\d{4}-\\d\\d-\\d\\d(?:T\\d\\d:\\d\\d(?::\\d\\d(?:\\.\\d+)?)?(?:Z|[+-]\\d\\d:?\\d\\d)?)?(?![\\w-])'),
  rule('Amount', `(?<![A-Za-z0-9_.,])${CUR}[ \\u00a0]?(-?${NUM})(?![A-Za-z0-9_]|[.,]\\d)`),
  rule('Amount', `(?<![A-Za-z0-9_.,])(${NUM})[ \\u00a0]?${CUR}(?![A-Za-z0-9_])`),
  rule('Hash', '(?<![\\w-])[0-9a-f]{7,128}(?![\\w-])', '', mixed),
  rule('ID', '(?<![\\w-])[A-Za-z0-9][A-Za-z0-9_-]{6,}[A-Za-z0-9](?![\\w-])', '', v => mixed(v) && digits(v) >= 3),
  rule('Amount', '(?<![\\w.,/-])(?:\\d{1,3}(?:,\\d{3})+(?:\\.\\d+)?|\\d{1,3}(?:\\.\\d{3})+,\\d\\d|\\d+\\.\\d\\d)(?![\\w/%-]|[.,]\\d)'),
  rule('Number', '(?<![\\w.,-])(?:\\d{2,}(?:-\\d{2,})+|\\d{7,})(?![\\w-]|[.,]\\d)', '', v => digits(v) >= 7),
]

// Sentence punctuation and an unopened closing bracket are not part of a value.
function trimEnd(v: string): string {
  for (;;) {
    const last = v.slice(-1)
    const open = last === ')' ? '(' : last === ']' ? '[' : last === '}' ? '{' : ''
    if (/[\s.,;:!?*]/.test(last) || (open && v.split(open).length < v.split(last).length)) v = v.slice(0, -1)
    else return v
  }
}

// Every copyable value in one piece of text, in reading order. `cut`: the writer may have shortened the text, so
// a value that runs into its end is not offered (half an address is worse than no button).
export function detect(text: string, cut = false): Copyable[] {
  const taken: [number, number][] = []
  const found: (Copyable & { at: number })[] = []
  for (const r of RULES) {
    for (const m of text.matchAll(r.re)) {
      const span = (m as any).indices[m[1] === undefined ? 0 : 1] as [number, number]
      const value = trimEnd(text.slice(span[0], span[1]))
      const end = span[0] + value.length
      if (!value || (r.ok && !r.ok(value))) continue
      if (taken.some(([a, b]) => span[0] < b && end > a)) continue
      taken.push([span[0], end])
      // "bc1qabc…" is an abbreviation, not the value
      if (/^(?:…|\.\.\.)/.test(text.slice(end)) || (cut && span[1] >= text.length)) continue
      if (r.label) found.push({ label: r.label, value, at: span[0] })
    }
  }
  return found.sort((a, b) => a.at - b.at).map(({ label, value }) => ({ label, value }))
}

// A Verify line "label: value" is copyable as its value; an amount with a currency copies as the number only.
export function verifyLine(v: { label: string; value: string }): Copyable | undefined {
  let { label, value } = v
  if (!label) {
    const m = /^([^:\n]{1,60}):\s+([\s\S]+)$/.exec(value)
    if (!m) return undefined
    label = m[1]!; value = m[2]!
  }
  value = value.trim()
  const wrapped = /^([`"'])([\s\S]*)\1[.,;]?$/.exec(value)
  if (wrapped && !wrapped[2]!.includes(wrapped[1]!)) value = wrapped[2]!.trim()
  const amount = new RegExp(`^(?:${CUR}\\s?(-?${NUM})|(-?${NUM})\\s?${CUR})[.,;]?$`).exec(value)
  value = amount ? (amount[1] || amount[2])! : trimEnd(value)
  return value ? { label, value } : undefined
}

export const SESSION_REASON_MAX = 90 // the panel cuts a session's question to this length (register.tsx)

// One card -> its copy buttons: the card's own copy text, the Verify lines, then every value in what it shows.
export function copyables(a: Action): Copyable[] {
  const out: Copyable[] = []
  const add = (c: Copyable | undefined) => { if (c && !out.some(o => o.value === c.value)) out.push(c) }
  const scan = (text: string | undefined, cut = false) => { for (const c of detect(text || '', cut)) add(c) }
  const pk = a.packet
  if (a.copy && !pk) add({ label: 'Text', value: a.copy })
  for (const v of pk?.verify || []) {
    add(verifyLine(v))
    scan(v.label)
    scan(v.value)
  }
  scan(a.title)
  scan(a.ask, a.source === 'session' && a.ask.length >= SESSION_REASON_MAX)
  if (pk) {
    for (const t of [pk.recommend, ...pk.agree, ...pk.checked]) scan(t)
    if (pk.link) add({ label: 'Link', value: pk.link })
    scan(pk.after)
    scan(pk.time)
  } else {
    scan(a.details)
    for (const o of a.options || []) { scan(o.label); scan(o.why) }
    // links merged in from a duplicate ask are on the card too, though not in its text
    for (const l of a.links) {
      if (l.kind === 'session') continue
      const known = out.some(o => o.value.startsWith(l.target) || l.target.endsWith(o.value.replace(/^~/, '')))
      if (!known) add({ label: l.kind === 'url' ? 'Link' : 'File path', value: l.target })
    }
  }
  return out
}
