// 面板的纯逻辑：过滤、移动、某张卡能做什么、文字按终端宽度截断。

import type { Card, CardsView } from '../types'

export const EMPTY: CardsView = { screen: 'loading', cards: [], query: '', selected: 0, card: null, text: '' }

/** `foreman cards --json` 的输出 → 卡片；格式不对就抛错。 */
export function parsed(json: string): Card[] {
  const str = (x: unknown) => (x == null ? '' : String(x))
  return (JSON.parse(json) as Record<string, unknown>[]).map(r => ({
    id: str(r['id']), title: str(r['标题']), lane: str(r['泳道']), progress: str(r['进度']), next: str(r['下一步']), last: str(r['最近活动']),
    taken: r['接管中'] === true, running: r['正在运行'] === true, opened: str(r['打开于']), plan: str(r['plan']), product: str(r['产物']),
  }))
}

export const status = (c: Card) => (c.running ? '后台运行中' : c.taken ? '人工接管中' : c.progress || '')

export function matched(view: CardsView): Card[] {
  const words = view.query.toLowerCase().split(/\s+/).filter(Boolean)
  return view.cards.filter(c => {
    const text = `${c.title} ${c.lane} ${status(c)}`.toLowerCase()
    return words.every(w => text.includes(w))
  })
}

export function stepped(view: CardsView, step: number): CardsView {
  const last = Math.max(matched(view).length - 1, 0)
  return { ...view, selected: Math.min(Math.max(view.selected + step, 0), last) }
}

/** 从第几行开始画，选中的那行才看得见。 */
export const firstShown = (count: number, selected: number, room: number) =>
  Math.min(Math.max(selected - room + 1, 0), Math.max(count - room, 0))

export type Action =
  | { key: string; label: string; kind: 'run'; argv: string[]; busy: string; opens?: true }
  | { key: string; label: string; kind: 'plan' }
  | { key: string; label: string; kind: 'back' }

/** 一张卡现在能做的事，最可能要做的排第一。 */
export function actions(c: Card): Action[] {
  const list: Action[] = []
  if (c.running) {
    list.push({ key: 'stop', label: '停下后台并接管（已做的部分保留在会话里）', kind: 'run', argv: ['take', c.id, '--stop'], busy: '正在停下后台，最多一分钟…', opens: true })
  } else if (c.taken) {
    list.push({ key: 'take', label: '重新打开会话', kind: 'run', argv: ['take', c.id], busy: '正在打开会话…', opens: true })
    const back = (mode: string, label: string) =>
      list.push({ key: mode, label, kind: 'run', argv: ['handback', mode, c.id], busy: '正在交还…' })
    back('done', '交还：已完成，只整理产物并交付')
    back('continue', '交还：按我改的继续执行')
    back('replan', '交还：重新出 plan')
    list.push({ key: 'cancel', label: '取消接管，恢复原状（后台不运行）', kind: 'run', argv: ['cancel', c.id], busy: '正在恢复…' })
  } else {
    list.push({ key: 'take', label: '接管并打开会话（后台不再碰这张卡）', kind: 'run', argv: ['take', c.id], busy: '正在接管…', opens: true })
  }
  if (c.plan) list.push({ key: 'plan', label: '看 plan', kind: 'plan' })
  if (c.product) list.push({ key: 'product', label: '在浏览器打开产物', kind: 'run', argv: ['open', c.id, 'product'], busy: '正在打开产物…' })
  list.push({ key: 'board', label: '在看板打开这张卡', kind: 'run', argv: ['open', c.id, 'board'], busy: '正在打开看板…' })
  list.push({ key: 'back', label: '返回列表', kind: 'back' })
  return list
}

/** 命令成功后给用户看的话。 */
export function outcome(action: Action, stdout: string): string {
  let r: Record<string, unknown> = {}
  try {
    r = JSON.parse(stdout) as Record<string, unknown>
  } catch {
    return stdout.trim() || '已完成'
  }
  if (action.key === 'take' || action.key === 'stop') {
    return r['已打开']
      ? `已接管，会话已在${String(r['打开在'] || '新窗口')}打开。第一次在这个目录打开时，Claude 会问是否信任此文件夹，要你自己选「是」。做完后回到 /cards 交还。`
      : `已接管，但没能自动打开会话。请手动打开：\n${String(r['手动打开'] ?? '')}`
  }
  if (action.key === 'product' || action.key === 'board') {
    return r['已打开'] ? '已打开。' : `没能自动打开，请手动打开：\n${String(r['地址'] ?? '')}`
  }
  if (action.key === 'cancel') return `已取消接管，卡片回到「${String(r['泳道'] ?? '')}」。`
  return `已交还（${String(r['方式'] ?? '')}），后台会在${String(r['接手'] || '几分钟内接手')}。`
}

const wide = (ch: string) => /[\u1100-\u115f\u2e80-\ua4cf\uac00-\ud7a3\uf900-\ufaff\ufe30-\ufe6f\uff00-\uff60\uffe0-\uffe6]|[\u{1f300}-\u{1faff}\u{20000}-\u{3fffd}]/u.test(ch)

export const width = (text: string) => [...text].reduce((n, ch) => n + (wide(ch) ? 2 : 1), 0)

/** 截到 room 列以内，截断时以 … 结尾。 */
export function fitted(text: string, room: number): string {
  if (width(text) <= room) return text
  let out = '', used = 1
  for (const ch of text) {
    used += wide(ch) ? 2 : 1
    if (used > room) break
    out += ch
  }
  return room < 2 ? '' : `${out.trimEnd()}…`
}
