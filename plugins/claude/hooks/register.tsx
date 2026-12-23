// `/cards`：在对话旁打开一块面板，列出卡片会话，选一张来接管、交还或查看。
// 这里只负责显示和按键，所有事情都交给 foreman 命令做；不经过模型。

import { atom, read, update } from 'claude-code'
import type { EngineInterface, Register, RenderSurface, UiKeyInput, UiKeyResult } from 'claude-code'

import type { Card, CardsView, Screen } from '../types'
import { actions, EMPTY, firstShown, fitted, handbacks, matched, outcome, parsed, status, stepped, width } from './view'
import type { Action } from './view'

const PANE = 'foreman-cards'
const LIST_TIMEOUT_MS = 60_000
/** 停下后台最多等一分钟，再留些余量。 */
const RUN_TIMEOUT_MS = 120_000

// CardsView 的字段变了就改 shape，旧版本存的值会作废。
const view = atom({ plugin: 'foreman', key: 'cards' } as const, EMPTY, { shape: 'cards-1' })

/** 每次打开、关闭都加一：关掉之后才返回的结果直接丢弃。 */
let turn = 0
/** 操作页里焦点所在的按钮。 */
let focused = ''

export const register: Register = on => {
  on('session.start', async ($, e, next) => {
    await $.command.register({ name: 'cards', description: '主动助理：打开面板，选一张卡片会话来接管、交还或查看', immediate: true })
    return next(e)
  })

  on('command.run', { command: 'cards' }, async $ => {
    await update($, view, () => EMPTY)
    await $.ui.open({ id: PANE, title: '卡片会话', focus: true, closeOnEscape: true })
    void load($)
    return {}
  })

  on('ui.close', async ($, e, next) => {
    if (e.id === PANE) turn += 1
    return next(e)
  }).catch(($, e, next) => next(e))

  on('ui.focus', { component: 'Pane', requestId: PANE }, async ($, e, next) => {
    focused = e.element ?? ''
    return next(e)
  }).catch(($, e, next) => next(e))

  on('ui.key', { component: 'Pane', requestId: PANE, key: 'down' }, ($, e, next) => move($, e, next, 1))
  on('ui.key', { component: 'Pane', requestId: PANE, key: 'up' }, ($, e, next) => move($, e, next, -1))
  on('ui.key', { component: 'Pane', requestId: PANE, key: 'left' }, async ($, e, next) => {
    const { screen } = await read($, view)
    if (screen === 'list' || screen === 'loading' || screen === 'busy') return next(e)     // 列表里 ← 留给搜索框
    void goBack($)
    return {}
  })

  on('ui.render', { component: 'Pane', requestId: PANE }, async ($, e) => {
    const { Box, Text, Input, Button, Markdown } = $.ui.resolve(e)
    const state = await read($, view)
    const columns = e.props.bodyColumns ?? 80
    const cut = (text: string, room: number) => (e.surface === 'terminal' ? fitted(text, room) : text)
    const card = state.cards.find(c => c.id === state.card)
    const back = (first: boolean) => <Button key="back" plain label="‹ 返回" {...(first ? { autoFocus: true as const } : {})} onPress={() => goBack($)} />

    if (state.screen === 'loading' || state.screen === 'busy') return <Text dimColor>{state.text || '正在读取看板…'}</Text>
    if (state.screen === 'failed' || state.screen === 'message') {
      return (
        <Box flexDirection="column" rowGap={1}>
          <Text>{state.text}</Text>
          {back(true)}
        </Box>
      )
    }
    if (state.screen === 'plan') {
      return (
        <Box flexDirection="column" rowGap={1}>
          {back(true)}
          <Markdown text={state.text} />
        </Box>
      )
    }
    if ((state.screen === 'actions' || state.screen === 'handback') && card) {
      return (
        <Box flexDirection="column">
          {back(false)}
          <Text bold>{card.title}</Text>
          <Text dimColor>{facts(card)}</Text>
          {card.opened !== '' && <Text dimColor>会话正在{card.opened}打开着</Text>}
          {state.screen === 'handback' ? <Text>怎么交还？</Text> : card.next && <Text>下一步：{card.next}</Text>}
          <Box flexDirection="column" marginTop={1}>
            {choices(state.screen, card).map((a, i) => (
              <Button key={a.key} plain hotkey={String(i + 1)} label={a.label} {...(i === 0 ? { autoFocus: true as const } : {})} onPress={press => act($, card, a, press.surface)} />
            ))}
          </Box>
          <Box marginTop={1}>
            <Text dimColor>↑ ↓ 或数字键选择 · ↩ 确定 · ← 返回 · ⎋ 关闭</Text>
          </Box>
        </Box>
      )
    }

    const rows = matched(state)
    const chosen = rows[state.selected]
    const room = Math.max(3, (e.props.scroll?.bodyRows ?? 24) - 7)
    const first = firstShown(rows.length, state.selected, room)
    return (
      <Box flexDirection="column">
        <Input key="query" placeholder="搜索卡片" submitLabel="选择" autoFocus onInput={q => type($, q)} onSubmit={() => pick($)} />
        <Text> </Text>
        {rows.length === 0 && <Text dimColor>{state.cards.length ? '没有匹配的卡片。' : '还没有卡片交给过 agent。'}</Text>}
        {rows.slice(first, first + room).map(c => {
          const tail = facts(c)
          return (
            <Button key={`card-${c.id}`} plain onPress={() => pick($, c.id)}>
              <Text bold={c.id === chosen?.id}>
                {c.id === chosen?.id ? '› ' : '  '}
                {cut(c.title, Math.max(10, columns - width(tail) - 4))}
              </Text>
              <Text dimColor> {tail}</Text>
            </Button>
          )
        })}
        {chosen?.next && (
          <Box marginTop={1}>
            <Text dimColor>{cut(`下一步：${chosen.next}`, columns)}</Text>
          </Box>
        )}
        {rows.length > 0 && (
          <Box marginTop={1}>
            <Text dimColor>↑ ↓ 选择 · ↩ 看能做什么 · ⎋ 关闭</Text>
          </Box>
        )}
      </Box>
    )
  })
}

/** 操作页或交还页上能选的。 */
const choices = (screen: Screen, c: Card) => (screen === 'handback' ? handbacks(c) : actions(c))

const facts = (c: Card) => [c.lane, status(c), c.last].filter(Boolean).join(' · ')

async function foreman($: EngineInterface, argv: string[], timeoutMs: number) {
  const script = `${$.plugin.root}/plugins/claude/bin/foreman`
  const { platform } = await $.session.info()
  // Windows 不能直接启动 sh 脚本；参数只有命令名和卡片 ID，经过 cmd.exe 不会走样
  const start = platform === 'windows' ? ['cmd.exe', '/d', '/c', `${script}.cmd`.replaceAll('/', '\\')] : [script]
  return $.process.run([...start, ...argv], { timeoutMs })
}

/** 跑一条命令；失败时把 foreman 说的原因带回来。 */
async function run($: EngineInterface, argv: string[], timeoutMs: number): Promise<{ ok: boolean; text: string }> {
  try {
    const r = await foreman($, argv, timeoutMs)
    if (r.exitCode === 0) return { ok: true, text: r.stdout }
    return { ok: false, text: r.stderr.trim().slice(-600) || `foreman 退出码 ${r.exitCode}` }
  } catch (e) {
    return { ok: false, text: `没能运行 foreman：${e instanceof Error ? e.message : String(e)}` }
  }
}

/** 读看板，显示列表；保留搜索词和选中的卡。 */
async function load($: EngineInterface) {
  const mine = ++turn
  await update($, view, (s): CardsView => ({ ...s, screen: 'loading', text: '' }))
  const r = await run($, ['cards', '--json'], LIST_TIMEOUT_MS)
  if (mine !== turn) return
  let cards: Card[] | undefined
  try {
    if (r.ok) cards = parsed(r.text)
  } catch {
    r.text = '读不懂 foreman 返回的卡片列表'
  }
  await update($, view, (s): CardsView => {
    if (!cards) return { ...s, screen: 'failed', text: `${r.text}\n\n可以运行 /foreman:setup 来安装或检查。` }
    const found = matched({ ...s, cards }).findIndex(c => c.id === s.card)
    return { ...s, screen: 'list', cards, card: null, selected: Math.max(found, 0) }
  })
  await focus($, cards ? 'query' : 'back')
}

const type = ($: EngineInterface, query: string) => update($, view, s => ({ ...s, query, selected: 0 }))

async function pick($: EngineInterface, id?: string) {
  const s = await read($, view)
  const card = id ? s.cards.find(c => c.id === id) : matched(s)[s.selected]
  if (!card) return
  await choose($, card, 'actions')
}

async function choose($: EngineInterface, card: Card, screen: 'actions' | 'handback') {
  await update($, view, (v): CardsView => ({ ...v, screen, card: card.id }))
  void focus($, choices(screen, card)[0]!.key)
}

/** 退回上一层：交还页和 plan 页回到操作页，其他回到列表。 */
async function goBack($: EngineInterface) {
  const s = await read($, view)
  const card = s.cards.find(c => c.id === s.card)
  if (card && (s.screen === 'handback' || s.screen === 'plan')) return choose($, card, 'actions')
  return load($)
}

async function act($: EngineInterface, card: Card, action: Action, surface: RenderSurface) {
  if (action.kind === 'handback') return choose($, card, 'handback')
  const mine = ++turn
  if (action.kind === 'plan') {
    let text: string
    try {
      text = await $.fs.read(card.plan)
    } catch {
      text = `读不到 plan：${card.plan}`
    }
    if (mine === turn) await update($, view, (s): CardsView => ({ ...s, screen: 'plan', text }))
    return focus($, 'back')
  }
  await update($, view, (s): CardsView => ({ ...s, screen: 'busy', text: action.busy }))
  const where = action.opens ? ['--where', surface === 'desktop' ? 'desktop' : 'terminal'] : []
  const r = await run($, [...action.argv, ...where], RUN_TIMEOUT_MS)
  const text = r.ok ? outcome(action, r.text) : r.text
  if (mine !== turn) return $.ui.toast(text)           // 面板已经关了，结果仍要让用户知道
  await update($, view, (s): CardsView => ({ ...s, screen: 'message', text }))
  return focus($, 'back')
}

/** 面板没拿着键盘时会被拒绝，这没关系：下次点进来从 autoFocus 开始。 */
async function focus($: EngineInterface, key: string) {
  try {
    const r = await $.ui.focus({ requestId: PANE, key })
    if (!('deny' in r)) focused = key                  // 自己发起的移动，上面的 ui.focus 钩子听不到
  } catch {
    // 同上
  }
}

async function move($: EngineInterface, e: UiKeyInput, next: (e: UiKeyInput) => Promise<UiKeyResult>, step: number): Promise<UiKeyResult> {
  const s = await read($, view)
  if (s.screen === 'list') {
    await update($, view, v => stepped(v, step))
    return {}
  }
  const card = s.cards.find(c => c.id === s.card)
  if ((s.screen !== 'actions' && s.screen !== 'handback') || !card) return next(e)     // plan 页的 ↑ ↓ 留给滚动
  const keys = choices(s.screen, card).map(a => a.key)
  const to = keys[Math.min(Math.max(keys.indexOf(focused) + step, 0), keys.length - 1)]!
  void focus($, to)
  return {}
}
