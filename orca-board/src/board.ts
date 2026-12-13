// Turns what GitHub answers about the squad's issues into the board: the topics waiting for the
// owner, one station per step of the flow (squad/FLOW.md), and what shipped lately. Pure, so the
// tests can feed it GitHub answers.

/** The step labels, in the order of the flow. */
export const STEP_LABELS = [
  'factory:intake',
  'factory:ready-for-spec',
  'factory:spec-changes',
  'factory:spec-review',
  'factory:gate',
  'factory:ready-for-tests',
  'factory:ready-for-dev',
  'factory:in-review',
  'factory:ready-to-release'
] as const
export const NEEDS_HUMAN = 'factory:needs-human'
const IN_PROGRESS = 'factory:in-progress'
const RELEASED = 'factory:released'

/** A bot role; its avatar is assets/bots/<role>.png. */
export type Role =
  | 'po'
  | 'spec'
  | 'spec-review'
  | 'gatekeeper'
  | 'tests'
  | 'dev'
  | 'review'
  | 'release'

type StationDef = { id: string; title: string; hint: string; labels: Record<string, Role> }

/** Each station of the line, the labels that put a topic there, and the bot each label wakes. */
export const STATIONS: StationDef[] = [
  { id: 'intake', title: 'Intake', hint: 'The PO writes the brief', labels: { 'factory:intake': 'po' } },
  {
    id: 'spec',
    title: 'Spec',
    hint: 'Written, then reviewed',
    labels: {
      'factory:ready-for-spec': 'spec',
      'factory:spec-changes': 'spec',
      'factory:spec-review': 'spec-review'
    }
  },
  { id: 'gate', title: 'Gate', hint: 'Your policy, applied', labels: { 'factory:gate': 'gatekeeper' } },
  { id: 'tests', title: 'Tests', hint: 'Failing tests, first', labels: { 'factory:ready-for-tests': 'tests' } },
  { id: 'dev', title: 'Dev', hint: 'The code that passes them', labels: { 'factory:ready-for-dev': 'dev' } },
  { id: 'review', title: 'Review', hint: 'One review, fresh eyes', labels: { 'factory:in-review': 'review' } },
  {
    id: 'release',
    title: 'Release',
    hint: 'Merge, tag, notes',
    labels: { 'factory:ready-to-release': 'release' }
  }
]

// ---------- what GitHub answers (the worker's GraphQL query) ----------

export type GhIssue = {
  number: number
  title: string
  url: string
  updatedAt: string
  labels: { nodes: { name: string }[] }
  timelineItems: { nodes: ({ createdAt: string; label?: { name: string } } | null)[] }
  comments: { nodes: { body: string; createdAt: string }[] }
  closedByPullRequestsReferences?: {
    nodes: {
      number: number
      url: string
      state: 'OPEN' | 'CLOSED' | 'MERGED'
      isDraft: boolean
      additions: number
      deletions: number
      statusCheckRollup: { state: string } | null
    }[]
  }
}
export type GhShipped = {
  number: number
  title: string
  url: string
  closedAt: string
  comments: { nodes: { body: string }[] }
}
export type GhAnswer = {
  data: {
    repository: {
      profile: { text: string } | null
      topics: { nodes: GhIssue[] }
      shipped: { nodes: GhShipped[] }
      inbox: { nodes: { labels: { nodes: { name: string }[] } }[] }
    } | null
  }
}

// ---------- the board ----------

export type PullRequest = {
  number: number
  url: string
  state: 'draft' | 'open' | 'merged' | 'closed'
  /** The CI checks of its last commit; null when there are none yet. */
  checks: 'pass' | 'fail' | 'running' | null
  additions: number
  deletions: number
}

export type Card = {
  number: number
  title: string
  url: string
  /** The bot whose turn it is, for its avatar. On a waiting topic, the bot that asked; null
   *  when the history does not say which. */
  bot: Role | null
  /** It holds the `factory:in-progress` lock: working on it right now. */
  working: boolean
  /** When the topic reached this station (ms since the epoch). */
  since: number
  /** Round trips back to dev after a review (0 on the first pass). */
  reviewRounds: number
  /** Round trips back to spec after a spec review. */
  specRounds: number
  pr: PullRequest | null
  /** The heading of the last bot comment, such as "🔍 review — Fixes needed (round 1)". */
  lastStep: { text: string; at: number } | null
  /** Waiting topics: the question asked, and the policy rule that stopped the line. */
  question: string | null
  rule: string | null
  /** The owner already answered; the gatekeeper has not relayed it yet. */
  decided: 'go' | 'no-go' | null
}

export type Station = { id: string; n: number; title: string; hint: string; cards: Card[] }

export type Shipped = { number: number; title: string; url: string; at: number; version: string | null }

export type Board = {
  repo: string
  fetchedAt: number
  waiting: Card[]
  stations: Station[]
  shipped: Shipped[]
  /** User feedback not triaged yet: discovery's queue. */
  inbox: number
  /** The feedback label the profile names (`support_label`), read for the next refresh. */
  supportLabel: string
}

const time = (iso: string | undefined, fallback: number) => (iso ? Date.parse(iso) || fallback : fallback)

/** The first line of a bot comment heading (`### <emoji> <bot> — <step>`), without the hashes. */
function heading(body: string): string | null {
  const first = body.split('\n', 1)[0]?.trim() ?? ''
  return first.startsWith('### ') ? first.slice(4).trim() : null
}

/** The question and rule of the last escalation (format in .factory/policy.yaml). */
function escalation(comments: { body: string }[]): { question: string | null; rule: string | null } {
  for (let i = comments.length - 1; i >= 0; i--) {
    const body = comments[i].body
    const q = body.match(/\*\*Question\s*:\*\*\s*(.+?)\s*(?:·|\n|$)/)
    if (!q) continue
    const r = body.match(/\*\*R(?:ule|ègle)\s*:\*\*\s*([^·\n]+)/)
    return {
      question: q[1].trim(),
      rule: r ? r[1].replace(/`/g, '').trim() : null
    }
  }
  return { question: null, rule: null }
}

function pullRequest(issue: GhIssue): PullRequest | null {
  const prs = issue.closedByPullRequestsReferences?.nodes ?? []
  const pr = prs.find((p) => p.state === 'OPEN') ?? prs.find((p) => p.state === 'MERGED') ?? prs[0]
  if (!pr) return null
  const rollup = pr.statusCheckRollup?.state
  return {
    number: pr.number,
    url: pr.url,
    state: pr.state === 'MERGED' ? 'merged' : pr.state === 'CLOSED' ? 'closed' : pr.isDraft ? 'draft' : 'open',
    checks:
      rollup === 'SUCCESS' ? 'pass' : rollup === 'FAILURE' || rollup === 'ERROR' ? 'fail' : rollup ? 'running' : null,
    additions: pr.additions,
    deletions: pr.deletions
  }
}

function card(issue: GhIssue, bot: Role | null, sinceLabels: string[], now: number): Card {
  const labels = new Set(issue.labels.nodes.map((l) => l.name))
  const events = issue.timelineItems.nodes.filter(
    (e): e is { createdAt: string; label: { name: string } } => Boolean(e?.label)
  )
  const entered = [...events].reverse().find((e) => sinceLabels.includes(e.label.name))
  const count = (name: string) => events.filter((e) => e.label.name === name).length
  const comments = issue.comments.nodes
  const last = [...comments].reverse().find((c) => heading(c.body))
  const { question, rule } = labels.has(NEEDS_HUMAN) ? escalation(comments) : { question: null, rule: null }
  return {
    number: issue.number,
    title: issue.title,
    url: issue.url,
    bot,
    working: labels.has(IN_PROGRESS),
    since: time(entered?.createdAt, time(issue.updatedAt, now)),
    reviewRounds: Math.max(0, count('factory:ready-for-dev') - 1),
    specRounds: count('factory:spec-changes'),
    pr: pullRequest(issue),
    lastStep: last ? { text: heading(last.body) as string, at: time(last.createdAt, now) } : null,
    question,
    rule,
    decided: labels.has('human:go') ? 'go' : labels.has('human:no-go') ? 'no-go' : null
  }
}

/** The bot behind a label, wherever it sits on the line. */
function roleOf(label: string): Role | null {
  for (const s of STATIONS) if (label in s.labels) return s.labels[label]
  return null
}

export function buildBoard(repo: string, answer: GhAnswer, now: number): Board {
  const r = answer.data.repository
  if (!r) throw new Error('Repo not found, or this GitHub account cannot see it.')

  const stations: Station[] = STATIONS.map((s, i) => ({
    id: s.id,
    n: i + 1,
    title: s.title,
    hint: s.hint,
    cards: []
  }))
  const waiting: Card[] = []

  for (const issue of r.topics.nodes) {
    const labels = issue.labels.nodes.map((l) => l.name)
    if (labels.includes(NEEDS_HUMAN)) {
      // Who asked: the bot of the step the topic was at when it stopped. A step label it still
      // carries says so; otherwise the last step label it got before `factory:needs-human`.
      const steps = issue.timelineItems.nodes
        .map((e) => e?.label?.name)
        .filter((name): name is string => Boolean(name && roleOf(name)))
      const asker = roleOf(labels.find((l) => roleOf(l)) ?? steps[steps.length - 1] ?? '')
      waiting.push(card(issue, asker, [NEEDS_HUMAN], now))
      continue
    }
    const index = STATIONS.findIndex((s) => labels.some((l) => l in s.labels))
    if (index < 0) continue
    const def = STATIONS[index]
    const label = labels.find((l) => l in def.labels) as string
    stations[index].cards.push(card(issue, def.labels[label], Object.keys(def.labels), now))
  }

  // The longest wait first: it is the one to look at.
  waiting.sort((a, b) => a.since - b.since)
  for (const s of stations) s.cards.sort((a, b) => a.since - b.since)

  const profile = r.profile?.text ?? ''
  const supportLabel =
    profile.match(/^support_label:\s*["']?([\w:.-]+)/m)?.[1] ?? 'support'
  const inbox = r.inbox.nodes.filter(
    (i) => !i.labels.nodes.some((l) => l.name === `${supportLabel}:triaged`)
  ).length

  const weekAgo = now - 7 * 24 * 3600 * 1000
  const shipped = r.shipped.nodes
    .map((s) => ({
      number: s.number,
      title: s.title,
      url: s.url,
      at: time(s.closedAt, now),
      version: s.comments.nodes.map((c) => c.body.match(/\bv\d+\.\d+\.\d+\b/)?.[0]).find(Boolean) ?? null
    }))
    .filter((s) => s.at >= weekAgo)

  return { repo, fetchedAt: now, waiting, stations, shipped, inbox, supportLabel }
}

/** `owner/name`, as GitHub and .factory/project.yaml write it. */
export function isRepo(value: string): boolean {
  return /^[\w.-]+\/[\w.-]+$/.test(value)
}

/** The labels a squad topic carries: the query asks GitHub for issues with any of them. */
export const TOPIC_LABELS = [...STEP_LABELS, NEEDS_HUMAN]
export { RELEASED }
