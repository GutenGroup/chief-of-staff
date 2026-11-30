// Copyable values on a Workspace card. Pure: no clipboard, no browser.
// Run: node --test tests/test_sidebar_copyables.mts (Node 23.6+ strips the types).
import { test } from 'node:test'
import assert from 'node:assert/strict'
import { copyables, detect, verifyLine } from '../mods/workspace-sidebar/hooks/copyables.ts'
import { shapePacket } from '../mods/workspace-sidebar/hooks/actions.ts'

// made-up values, in the right shapes only
const BTC = 'bc1q' + 'xw508d6qejxtdg4y5r3zarvary0c5xw7kygt080'.slice(0, 38)
const OLD = '1' + 'BvBMSEYstWetqTFn5Au4m4GFg7xJaNVN2'
const ETH = '0x' + 'AbCdEf0123456789'.repeat(2) + 'aBcDeF01'
const values = (t: string) => detect(t).map(c => c.value)
const card = (extra: object) => ({ key: 'k', source: 'brief', ask: 'x', details: '', at: 0, links: [], ...extra }) as any

test('a packet: Verify lines and the values inside them, byte-exact', () => {
  const packet = shapePacket({
    id: 'a', title: 'Pay', ask: 'Pay the request',
    packet: {
      tag: 'money', recommend: 'Pay it', link: 'https://pay.example.com/r/AbC123?x=1',
      verify: [{ label: 'Address last sent 2026-11-01', value: BTC }, { label: 'Requested total (USD)', value: '10,850.68' },
        { label: 'Fee', value: '$12.50.' }, { label: 'Note', value: `sent before to ${OLD}.` }],
    },
  })!
  const got = copyables(card({ ask: 'Pay the request', packet }))
  assert.deepEqual(got, [
    { label: 'Address last sent 2026-11-01', value: BTC },
    { label: 'Requested total (USD)', value: '10,850.68' },
    { label: 'Fee', value: '12.50' },
    { label: 'Note', value: `sent before to ${OLD}` },
    { label: 'Bitcoin address', value: OLD },
    { label: 'Link', value: 'https://pay.example.com/r/AbC123?x=1' },
  ])
})

test('each kind is found without surrounding punctuation, case kept', () => {
  assert.deepEqual(values(`Send to ${ETH}, then mail billing@acme.example.`), [ETH, 'billing@acme.example'])
  assert.deepEqual(values(`(see https://example.com/a_(b)?q=1,2). Also example.com/docs/x.`), ['https://example.com/a_(b)?q=1,2', 'example.com/docs/x'])
  assert.deepEqual(values('IBAN SE45 5000 0000 0583 9825 7466, or DE89370400440532013000.'), ['SE45 5000 0000 0583 9825 7466', 'DE89370400440532013000'])
  assert.deepEqual(values('Total $1,204 and 10850.68 USD; EU 10 850,68 SEK; paid 99.00.'), ['1,204', '10850.68', '10 850,68', '99.00'])
  assert.deepEqual(values('account 1234-5678-901, ref INV-2026-0042; commit 9f2c1ab; case 88231907.'), ['1234-5678-901', 'INV-2026-0042', '9f2c1ab', '88231907'])
  assert.deepEqual(values('open ~/Documents/a-b/file.pdf and /opt/acme/run.sh, then Context/x/y.md.'), ['~/Documents/a-b/file.pdf', '/opt/acme/run.sh', 'Context/x/y.md'])
  assert.deepEqual(values('file `~/My Files/contract v2.pdf` now'), ['~/My Files/contract v2.pdf'])
})

test('ordinary words, dates, versions and abbreviations are not offered', () => {
  assert.deepEqual(values('Choose and/or wait until 2026-11-30T10:00Z; version 1.7.12, 50% done in the 24-hour window, step 3.'), [])
  assert.deepEqual(values('address bc1qxw508d6qejxtd… and 9f2c1abde...'), [])
})

test('a long address is one string with nothing added', () => {
  const [c] = detect(`Verify: ${BTC}\n`)
  assert.equal(c!.value, BTC)
  assert.doesNotMatch(c!.value, /\s/)
})

test('verify lines: label split, quotes and currency removed; empty ones skipped', () => {
  assert.deepEqual(verifyLine({ label: '', value: 'Entity: Acme Ltd.' }), { label: 'Entity', value: 'Acme Ltd' })
  assert.deepEqual(verifyLine({ label: 'Path', value: '`/srv/a b/c.txt`' }), { label: 'Path', value: '/srv/a b/c.txt' })
  assert.deepEqual(verifyLine({ label: 'Total', value: '10,850.68 USD' }), { label: 'Total', value: '10,850.68' })
  assert.equal(verifyLine({ label: '', value: 'no label here' }), undefined)
  assert.equal(verifyLine({ label: 'Empty', value: '' }), undefined)
})

test('a plain card: copy text verbatim, merged links, no duplicates, cut session questions', () => {
  const got = copyables(card({
    ask: `pay ${BTC}`, details: `again ${BTC}`, copy: 'line one\nline two',
    links: [{ label: 'Open', kind: 'url', target: 'https://example.com/z' }],
  }))
  assert.deepEqual(got.map(c => c.value), ['line one\nline two', BTC, 'https://example.com/z'])
  const cut = `Please confirm this payment can go to the address we have: ${BTC}`.slice(0, 90)
  assert.deepEqual(copyables(card({ source: 'session', ask: cut })), [])
})
