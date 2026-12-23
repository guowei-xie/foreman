import { expect, test } from 'claude-code/testing'

import { actions, EMPTY, fitted, handbacks, matched, parsed, stepped, width } from '../hooks/view'
import type { Card } from '../types'

/** foreman 输出的一行。 */
const row = (id: string, more: object = {}) => ({
  id, 标题: `卡片${id}`, 泳道: '等我处理', 进度: '审核 plan', 下一步: '看 plan', 最近活动: '01-15 08:30',
  接管中: false, 正在运行: false, 打开于: '', plan: '', 产物: '', ...more,
})
const ROWS = [row('a', { plan: '/cards/a/plan_v1.md' }), row('b', { 标题: '整理会议室规则', 接管中: true, 进度: null }), row('c', { 正在运行: true })]
const CARDS = parsed(JSON.stringify(ROWS))

const PANE = {
  plugin: 'foreman',
  component: 'Pane',
  requestId: 'foreman-cards',
  props: { title: '卡片会话', isFocused: true, bodyColumns: 70, placement: 'dock', scroll: { offset: 0, bodyRows: 24 }, view: {} },
} as const

const OPEN = { command: 'cards', args: '', origin: { kind: 'person' }, presentation: 'inline' } as any

/** 列表是打开面板后才读的，等它画出来。 */
async function drawn(ui: { find: (q: any) => Promise<unknown> }, key: string) {
  for (let i = 0; i < 50 && !(await ui.find({ key })); i++);
}

/** Windows 上每次启动用的程序和脚本。 */
const starts: string[][] = []

/** 假的 Claude Code 和假的 foreman；返回收到过的 foreman 参数。 */
function engine(on: any, answer: (argv: string[]) => { exitCode: number; stdout?: string; stderr?: string }, platform = 'macos') {
  const ran: string[][] = []
  on('session.info', () => ({ value: { platform } }))
  on('command.register', () => ({ value: { command: 'cards' } }))
  on('ui.open', () => ({ value: { isPlaced: true } }))
  on('ui.focus', () => ({}))
  on('fs.read', () => ({ value: '# 方案正文' }))
  on('process.run', (_: unknown, e: { argv: string[] }) => {
    const argv = e.argv.slice(platform === 'windows' ? 4 : 1)
    if (platform === 'windows') starts.push(e.argv.slice(0, 4))
    ran.push(argv)
    return { value: { stdout: '', stderr: '', isStdoutTruncated: false, isStderrTruncated: false, ...answer(argv) } }
  })
  return ran
}

const ok = (x: unknown) => ({ exitCode: 0, stdout: JSON.stringify(x) })
const listing = (argv: string[]) => (argv[0] === 'cards' ? ok(ROWS) : ok({ 已打开: true, 打开在: 'Rex 的新标签' }))

test('选一张卡，接管，结果写明要做什么', async ($, on) => {
  const ran = engine(on, listing)
  await $.command.run(OPEN)
  const ui = await $.ui.mount({ ...PANE, surface: 'terminal' })
  await drawn(ui, 'card-a')
  await ui.press({ key: 'card-a' })
  await ui.press({ key: 'take' })
  expect(ran).toEqual([['cards', '--json'], ['take', 'a', '--where', 'terminal']])
  expect((await ui.find({ type: 'Text', text: /已接管/ }))?.text).toMatch(/在Rex 的新标签打开.*信任此文件夹/)
  await ui.unmount()
})

test('Windows 上经 cmd.exe 启动，路径用反斜杠', async ($, on) => {
  const ran = engine(on, listing, 'windows')
  await $.command.run(OPEN)
  const ui = await $.ui.mount({ ...PANE, surface: 'terminal' })
  await drawn(ui, 'card-a')
  expect(ran).toEqual([['cards', '--json']])
  expect(starts[0]!.slice(0, 3)).toEqual(['cmd.exe', '/d', '/c'])
  expect(starts[0]![3]).toMatch(/\\plugins\\claude\\bin\\foreman\.cmd$/)
  await ui.unmount()
})

test('桌面端里接管就在桌面端打开；搜索能过滤', async ($, on) => {
  const ran = engine(on, listing)
  await $.command.run(OPEN)
  const ui = await $.ui.mount({ ...PANE, surface: 'desktop' })
  await drawn(ui, 'query')
  await ui.input({ key: 'query', text: '会议室', kind: 'change' })
  expect(await ui.find({ key: 'card-a' })).toBe(undefined)
  await ui.input({ key: 'query', text: '会议室', kind: 'submit' })
  await ui.press({ key: 'take' })
  expect(ran[1]).toEqual(['take', 'b', '--where', 'desktop'])
  await ui.unmount()
})

test('看 plan 不改任何东西', async ($, on) => {
  const ran = engine(on, listing)
  await $.command.run(OPEN)
  const ui = await $.ui.mount({ ...PANE, surface: 'terminal' })
  await drawn(ui, 'card-a')
  await ui.press({ key: 'card-a' })
  await ui.press({ key: 'plan' })
  expect(await ui.find({ type: 'Markdown' })).toBeTruthy()
  expect(ran.length).toBe(1)
  await ui.unmount()
})

test('foreman 报错时原样告诉用户', async ($, on) => {
  engine(on, () => ({ exitCode: 1, stderr: '失败：飞书授权过期' }))
  await $.command.run(OPEN)
  const ui = await $.ui.mount({ ...PANE, surface: 'terminal' })
  await drawn(ui, 'back')
  expect((await ui.find({ type: 'Text', text: /授权过期/ }))?.text).toMatch(/foreman:setup/)
  await ui.unmount()
})

test('不同状态的卡给不同的操作', () => {
  const keys = (c: Card) => actions(c).map(a => a.key)
  expect(keys(CARDS[0]!)).toEqual(['plan', 'take', 'board'])
  expect(keys({ ...CARDS[0]!, product: 'q' })).toEqual(['product', 'take', 'board'])
  expect(keys({ ...CARDS[1]!, plan: 'p', product: 'q' })).toEqual(['take', 'handback', 'product', 'board'])
  expect(keys({ ...CARDS[2]!, plan: 'p' })).toEqual(['plan', 'stop', 'board'])
  expect(handbacks(CARDS[1]!).map(a => a.key)).toEqual(['done', 'continue', 'replan', 'cancel'])
})

test('没被接管的卡，默认项不会改状态', () => {
  for (const c of [CARDS[0]!, CARDS[2]!, { ...CARDS[0]!, plan: '' }]) {
    expect(['product', 'plan', 'board'].includes(actions(c)[0]!.key)).toBe(true)
  }
})

test('交还分两步，返回只退一层', async ($, on) => {
  const ran = engine(on, argv => (argv[0] === 'cards' ? ok(ROWS) : ok({ 方式: '重新出 plan' })))
  await $.command.run(OPEN)
  const ui = await $.ui.mount({ ...PANE, surface: 'terminal' })
  await drawn(ui, 'card-b')
  await ui.press({ key: 'card-b' })
  await ui.press({ key: 'handback' })
  await ui.press({ key: 'back' })
  expect(await ui.find({ key: 'take' })).toBeTruthy()
  expect(ran.length).toBe(1)
  await ui.press({ key: 'handback' })
  await ui.press({ key: 'replan' })
  expect(ran[1]).toEqual(['handback', 'replan', 'b'])
  expect((await ui.find({ type: 'Text', text: /已交还/ }))?.text).toMatch(/重新出 plan/)
  await ui.unmount()
})

test('移动不越界，中文按两列截断', () => {
  const v = { ...EMPTY, cards: CARDS }
  expect(stepped(stepped(v, -1), 9).selected).toBe(2)
  expect(matched({ ...v, query: '人工接管' }).map(c => c.id)).toEqual(['b'])
  expect(fitted('整理会议室规则', 9)).toBe('整理会议…')
  expect(width(fitted('整理abc会议', 6)) <= 6).toBe(true)
})
