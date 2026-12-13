// The plugin's worker: it reads the squad's issues with the GitHub CLI (`gh`) already signed in
// on this computer, in one GraphQL query, and answers the panel with the board. It only reads: no
// label, comment or issue is ever changed from here.
import { execFile } from 'node:child_process'
import { existsSync } from 'node:fs'
import type { OrcaWorkerApi } from 'orca/worker'
import { buildBoard, isRepo, RELEASED, TOPIC_LABELS, type GhAnswer } from './board'
import type { BoardAnswer } from './protocol'

const REPO = 'repo'
/** A second panel or a quick reopen reuses the last answer. */
const CACHE_MS = 30_000
/** The bots move cards every few minutes: look again every minute, tell the panels on a change. */
const POLL_MS = 60_000

/** Small on purpose: a few points of GitHub's 5,000 an hour, so a refresh a minute is cheap. */
export const QUERY = `
query($owner: String!, $name: String!, $support: String!) {
  repository(owner: $owner, name: $name) {
    profile: object(expression: "HEAD:.factory/project.yaml") { ... on Blob { text } }
    topics: issues(states: OPEN, first: 50, labels: ${JSON.stringify(TOPIC_LABELS)},
                   orderBy: { field: UPDATED_AT, direction: DESC }) {
      nodes {
        number title url updatedAt
        labels(first: 20) { nodes { name } }
        timelineItems(last: 20, itemTypes: [LABELED_EVENT]) {
          nodes { ... on LabeledEvent { createdAt label { name } } }
        }
        comments(last: 4) { nodes { body createdAt } }
        closedByPullRequestsReferences(first: 2, includeClosedPrs: true) {
          nodes { number url state isDraft additions deletions statusCheckRollup { state } }
        }
      }
    }
    shipped: issues(states: CLOSED, first: 5, labels: ["${RELEASED}"],
                    orderBy: { field: UPDATED_AT, direction: DESC }) {
      nodes { number title url closedAt comments(last: 2) { nodes { body } } }
    }
    inbox: issues(states: OPEN, first: 50, labels: [$support]) {
      nodes { labels(first: 20) { nodes { name } } }
    }
  }
}`

/** Runs `gh` and answers its stdout. Swapped out by the tests. */
export const deps = {
  gh(args: string[]): Promise<string> {
    // Apps started from the Dock do not get the shell's PATH: try the usual install places too.
    const bin =
      ['/opt/homebrew/bin/gh', '/usr/local/bin/gh', '/usr/bin/gh'].find((p) => existsSync(p)) ?? 'gh'
    return new Promise((resolve, reject) => {
      execFile(
        bin,
        args,
        { timeout: 20_000, maxBuffer: 8 * 1024 * 1024 },
        (error: Error | null, stdout: string, stderr: string) => {
          if (error) reject(new Error((stderr || error.message).trim()))
          else resolve(stdout)
        }
      )
    })
  },
  now: () => Date.now()
}

let cache: { repo: string; at: number; answer: BoardAnswer } | null = null
/** The feedback label of the repo's profile, learnt from the previous answer. */
let supportLabel = 'support'
let timer: ReturnType<typeof setInterval> | null = null
let host: OrcaWorkerApi | null = null

/** What a panel shows, without the time it was read: equal means nothing moved. */
function shown(answer: BoardAnswer | undefined): string {
  if (!answer) return ''
  const { fetchedAt: _ignored, ...rest } = answer as BoardAnswer & { fetchedAt?: number }
  return JSON.stringify(rest)
}

async function board(repo: string, force: boolean): Promise<BoardAnswer> {
  const now = deps.now()
  if (!force && cache && cache.repo === repo && now - cache.at < CACHE_MS) return cache.answer
  const [owner, name] = repo.split('/')
  let answer: BoardAnswer
  try {
    const out = await deps.gh([
      'api', 'graphql',
      '-f', `query=${QUERY}`,
      '-f', `owner=${owner}`,
      '-f', `name=${name}`,
      '-f', `support=${supportLabel}`
    ])
    const built = buildBoard(repo, JSON.parse(out) as GhAnswer, now)
    supportLabel = built.supportLabel
    answer = { state: 'ok', ...built }
  } catch (error) {
    answer = { state: 'error', repo, message: explain(error) }
  }
  cache = { repo, at: now, answer }
  return answer
}

/** One refresh of the stored repo; posts the board to open panels when it changed. */
export async function poll(): Promise<void> {
  const orca = host
  if (!orca) return
  const value = await orca.storage.get(REPO)
  if (typeof value !== 'string' || !isRepo(value)) return
  const before = cache?.repo === value ? shown(cache.answer) : ''
  const answer = await board(value, true)
  if (shown(answer) !== before) orca.panels.post('board.changed', answer)
}

/** A short, actionable message for the panel. */
function explain(error: unknown): string {
  const message = error instanceof Error ? error.message : String(error)
  if (/ENOENT|command not found/i.test(message))
    return 'The GitHub CLI (gh) is not installed on this computer. Install it, then run `gh auth login`.'
  if (/auth login|not logged|authentication/i.test(message))
    return 'The GitHub CLI is not signed in on this computer. Run `gh auth login`.'
  if (/Could not resolve to a Repository|Repo not found|404/i.test(message))
    return 'Repo not found, or the GitHub account signed in here cannot see it.'
  return message.split('\n')[0].slice(0, 200)
}

export default function activate(orca: OrcaWorkerApi): void {
  host = orca
  const storedRepo = async () => {
    const value = await orca.storage.get(REPO)
    return typeof value === 'string' && isRepo(value) ? value : null
  }

  orca.panels.handle('board.get', async ({ force }) => {
    const repo = await storedRepo()
    return repo ? board(repo, Boolean(force)) : { state: 'no-repo' as const }
  })

  orca.panels.handle('repo.set', async ({ repo }) => {
    const value = repo.trim()
    if (!isRepo(value)) {
      throw Object.assign(new Error('Write the repo as owner/name, like acme/shop.'), {
        code: 'invalid_params'
      })
    }
    await orca.storage.set(REPO, value)
    supportLabel = 'support'
    return board(value, true)
  })

  timer = setInterval(() => void poll().catch((e) => orca.log(String(e))), POLL_MS)
  // Never keeps Node alive on its own (tests, shutdown).
  ;(timer as { unref?: () => void }).unref?.()
}

export function deactivate(): void {
  if (timer) clearInterval(timer)
  timer = null
  cache = null
  host = null
  supportLabel = 'support'
}
