// The panel's Copy buttons, drawn and pressed headless: `claude plugin test mods/workspace-sidebar`.
// Every engine call is answered here; the clipboard is a list in memory.
import { expect, test } from 'claude-code/testing'

const ADDRESS = 'bc1qxw508d6qejxtdg4y5r3zarvary0c5xw7kygt0' // made up
const BRIEF = JSON.stringify({
  generatedAt: new Date().toISOString(), headline: 'h', cooking: [],
  needsOwner: [{ id: 'a', title: 'Pay', ask: 'Pay the request', packet: { tag: 'money', recommend: 'Pay', verify: [
    { label: 'Address last sent 2026-11-01', value: ADDRESS }, { label: 'Requested total (USD)', value: '10,850.68' },
  ] } }],
})

for (const surface of ['terminal', 'desktop'] as const) {
  test(`Copy puts exactly the value on the clipboard (${surface})`, async ($, on) => {
    const clipboard: string[] = []
    const said: string[] = []
    on('env.get', () => ({ value: '/home/test' }))
    on('fs.read', (_$, e) => { if (e.path.endsWith('cos-brief.json')) return { value: BRIEF }; throw new Error('no such file') })
    on('fs.list', () => ({ value: [] }))
    on('fs.write', () => ({ value: undefined }))
    on('fs.exists', () => ({ value: false }))
    on('mcp.call', () => ({ value: { content: [{ type: 'text', text: '[]' }], isError: false } }))
    on('process.run', () => ({ value: { exitCode: 1, stdout: '', stderr: '', isStdoutTruncated: false, isStderrTruncated: false } }))
    on('session.id', () => ({ value: 'local_test' }))
    on('ui.open', () => ({ value: { isDrawn: true } as any }))
    on('ui.copy', (_$, e) => { clipboard.push(e.text); return { value: { isCopied: true } } })
    on('ui.toast', (_$, e) => { said.push(e.text); return { value: undefined } })
    await $.command.run({ command: 'workspace' } as any)
    const ui = await $.ui.mount({
      plugin: 'workspace-sidebar', surface, component: 'Pane', requestId: 'workspace-sidebar',
      props: { title: 'Workspace' },
    } as any)
    expect(await ui.find({ type: 'Text', text: ADDRESS })).toBeDefined()
    await ui.press({ key: 'cp-0-0' })
    await ui.press({ key: 'cp-0-1' })
    expect(clipboard).toEqual([ADDRESS, '10,850.68'])
    expect(said[0]).toBe('Copied: Address last sent 2026-11-01')
    await ui.unmount()
  })
}
