// What the /cards pane keeps in $.state. ASCII only: `claude plugin validate`
// refuses a contract that holds anything else.

/** One row of `foreman cards --json`, its keys translated by `parsed` in hooks/view.ts. */
export type Card = {
  id: string
  title: string
  lane: string
  progress: string
  next: string
  last: string
  taken: boolean
  running: boolean
  /** Where its session is open now; empty when it is not. */
  opened: string
  /** Path of the latest plan; empty when there is none. */
  plan: string
  /** Path of the delivered page; empty when there is none. */
  product: string
}

export type Screen = 'loading' | 'list' | 'actions' | 'handback' | 'plan' | 'busy' | 'message' | 'failed'

export type CardsView = {
  screen: Screen
  cards: Card[]
  query: string
  /** Index into the filtered rows. */
  selected: number
  /** The card being acted on. */
  card: string | null
  /** What busy, message and failed say, or the plan itself. */
  text: string
}

declare module 'claude-code' {
  interface PluginState {
    foreman: { cards: Shaped<CardsView> }
  }
}
