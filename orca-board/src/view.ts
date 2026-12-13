// Draws the board as HTML. Pure: the panel calls it on each answer, the tests call it directly.
// Everything that comes from GitHub (titles, comments, labels) is escaped: it is data written by
// anyone who can open an issue.
import type { Card, Role, Shipped, Station } from './board'
import type { BoardAnswer } from './protocol'

const AMP = /[&<>"']/g
const ENTITIES: Record<string, string> = { '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;' }
export const esc = (value: unknown) => String(value ?? '').replace(AMP, (c) => ENTITIES[c])

/** Only GitHub pages open from the board. */
const safeUrl = (url: string) => (/^https:\/\/github\.com\//.test(url) ? url : '#')

/** "just now", "12 min", "3 h", "2 days": how long a topic has waited. */
export function duration(ms: number): string {
  const min = Math.floor(Math.max(0, ms) / 60_000)
  if (min < 1) return 'less than a minute'
  if (min < 60) return `${min} min`
  const h = Math.floor(min / 60)
  if (h < 24) return `${h} h`
  const d = Math.floor(h / 24)
  return d === 1 ? '1 day' : `${d} days`
}

const avatar = (bot: Role | null, size: 'sm' | 'lg', lit = false) =>
  bot
    ? `<span class="avatar ${size}${lit ? ' lit' : ''}"><img src="../assets/bots/${bot}.png" alt="" width="96" height="96"></span>`
    : ''

const link = (url: string, text: string, cls = '') =>
  `<a class="${cls}" href="${esc(safeUrl(url))}" data-external>${text}</a>`

function prChip(card: Card): string {
  const pr = card.pr
  if (!pr) return ''
  const state = { draft: 'draft', open: 'ready', merged: 'merged', closed: 'closed' }[pr.state]
  const checks =
    pr.checks === 'pass'
      ? '<span class="check pass" title="Checks pass">checks pass</span>'
      : pr.checks === 'fail'
        ? '<span class="check fail" title="Checks fail">checks fail</span>'
        : pr.checks === 'running'
          ? '<span class="check running" title="Checks running">checks running</span>'
          : ''
  return `<span class="chip pr">${link(pr.url, `PR #${pr.number}`)} ${state}</span>${checks ? `<span class="chip">${checks}</span>` : ''}<span class="chip diff"><ins>+${pr.additions}</ins> <del>−${pr.deletions}</del></span>`
}

function rounds(card: Card): string {
  const out: string[] = []
  if (card.specRounds > 0) out.push(`<span class="chip">spec round ${card.specRounds + 1}</span>`)
  if (card.reviewRounds > 0) out.push(`<span class="chip">review round ${card.reviewRounds + 1}</span>`)
  return out.join('')
}

/** A topic on the line: a cardboard box with the bot whose turn it is. */
function box(card: Card, now: number): string {
  const who = card.bot
    ? card.working
      ? `<strong>${card.bot}</strong> is working on it`
      : `Waiting for <strong>${card.bot}</strong>`
    : 'Waiting'
  const chips = prChip(card) + rounds(card)
  return `<li class="box${card.working ? ' working' : ''}">
  ${avatar(card.bot, 'sm', card.working)}
  <div class="box-body">
    <p class="box-title">${link(card.url, `<span class="num">#${card.number}</span> ${esc(card.title)}`)}</p>
    <p class="box-who">${who}, for ${duration(now - card.since)}</p>
    ${chips ? `<p class="chips">${chips}</p>` : ''}
    ${card.lastStep ? `<p class="box-last">${esc(card.lastStep.text)}</p>` : ''}
  </div>
</li>`
}

/** A topic waiting for the owner: a printed sheet, lit like a window. */
function sheet(card: Card, now: number): string {
  const asker = card.bot ? `<strong>${card.bot}</strong> asks` : 'The squad asks'
  const where = card.bot
    ? `Answer <strong>${card.bot}</strong> in Orca, under Needs you, or add <code>human:go</code> or <code>human:no-go</code> on GitHub.`
    : 'Answer in Orca, under Needs you, or add <code>human:go</code> or <code>human:no-go</code> on GitHub.'
  const decided =
    card.decided === 'go'
      ? '<p class="decided go">You said Go. The gatekeeper relays it within 2 minutes.</p>'
      : card.decided === 'no-go'
        ? '<p class="decided nogo">You said No-go. The gatekeeper closes the topic within 2 minutes.</p>'
        : ''
  return `<li class="sheet">
  <div class="sheet-head">
    ${avatar(card.bot, 'lg')}
    <p class="sheet-asker"><span>${asker}</span>${card.rule ? `<span class="rule">rule ${esc(card.rule)}</span>` : ''}</p>
    <p class="sheet-wait">for ${duration(now - card.since)}</p>
  </div>
  <p class="question">${esc(card.question ?? 'A decision is needed on this topic.')}</p>
  <p class="sheet-topic">${link(card.url, `<span class="num">#${card.number}</span> ${esc(card.title)}`)}</p>
  ${prChip(card) ? `<p class="chips">${prChip(card)}</p>` : ''}
  ${decided || `<p class="where">${where}</p>`}
  ${link(card.url, 'Open the topic on GitHub', 'button')}
</li>`
}

function station(s: Station, now: number): string {
  const busy = s.cards.length > 0
  return `<li class="station${busy ? ' busy' : ''}">
  <div class="station-head">
    <span class="station-n" aria-hidden="true">${s.n}</span>
    <h3>${esc(s.title)}</h3>
    ${busy ? `<span class="count">${s.cards.length}</span>` : ''}
    <p class="hint">${esc(s.hint)}</p>
  </div>
  ${busy ? `<ol class="boxes">${s.cards.map((c) => box(c, now)).join('')}</ol>` : ''}
</li>`
}

function shippedList(items: Shipped[], now: number): string {
  if (items.length === 0) return ''
  return `<section class="shipped" aria-labelledby="shipped-title">
  <h2 id="shipped-title">Shipped this week</h2>
  <ul>${items
    .map(
      (s) =>
        `<li>${s.version ? `<span class="version">${esc(s.version)}</span>` : ''}${link(s.url, `<span class="num">#${s.number}</span> ${esc(s.title)}`)}<span class="ago">${duration(now - s.at)} ago</span></li>`
    )
    .join('')}</ul>
</section>`
}

const refresh = `<button class="refresh" type="button" data-refresh aria-label="Refresh now" title="Refresh now">
  <svg viewBox="0 0 24 24" aria-hidden="true"><path d="M20 11a8 8 0 1 0-2.3 5.7M20 4v7h-7"/></svg>
</button>`

function repoForm(value = '', error = ''): string {
  return `<form class="repo-form" data-repo-form>
  <label for="repo">The GitHub repo your squad works on</label>
  <div class="field">
    <input id="repo" name="repo" placeholder="owner/name" value="${esc(value)}" autocomplete="off" spellcheck="false" ${error ? 'aria-invalid="true"' : ''}>
    <button type="submit">Follow</button>
  </div>
  ${error ? `<p class="form-error" role="alert">${esc(error)}</p>` : ''}
</form>`
}

/** The whole panel for one answer of the worker. */
export function render(answer: BoardAnswer | null, now: number, formError = ''): string {
  if (answer === null) return '<p class="loading">Reading the line…</p>'

  if (answer.state === 'no-repo') {
    return `<section class="welcome">
  <h1>Squad board</h1>
  <p class="tag-line"><span class="tag">experimental</span> It may break with any release.</p>
  <p>Every topic your squad works on, station by station, and the ones waiting for you first.</p>
  ${repoForm('', formError)}
</section>`
  }

  const [owner, name] = answer.repo.split('/')
  const head = (status: string) => `<header class="top">
  <div>
    <h1>${esc(name)}</h1>
    <p class="owner">${esc(owner)}<span class="tag" title="This panel may break with any release">experimental</span></p>
  </div>
  ${refresh}
  <p class="status">${status}</p>
</header>`

  if (answer.state === 'error') {
    return `${head('The board cannot be read.')}
<section class="problem" role="alert">
  <h2>GitHub cannot be read</h2>
  <p>${esc(answer.message)}</p>
</section>
${repoForm(answer.repo, formError)}`
  }

  const onLine = answer.stations.reduce((n, s) => n + s.cards.length, 0)
  const parts = [
    onLine === 0 ? 'Nothing on the line' : `${onLine} topic${onLine === 1 ? '' : 's'} on the line`,
    answer.waiting.length > 0 ? `${answer.waiting.length} waiting for you` : '',
    answer.inbox > 0 ? `${answer.inbox} user report${answer.inbox === 1 ? '' : 's'} to triage` : ''
  ].filter(Boolean)
  const status = `${parts.join(', ')}. Read ${duration(now - answer.fetchedAt) === 'less than a minute' ? 'just now' : `${duration(now - answer.fetchedAt)} ago`}.`

  const desk =
    answer.waiting.length > 0
      ? `<section class="desk" aria-labelledby="desk-title">
  <h2 id="desk-title">Waiting for you</h2>
  <ol class="sheets">${answer.waiting.map((c) => sheet(c, now)).join('')}</ol>
</section>`
      : `<p class="calm">Nothing waits for you. The squad goes on alone.</p>`

  return `${head(status)}
${desk}
<section class="line" aria-labelledby="line-title">
  <h2 id="line-title">The line</h2>
  <ol class="stations" style="--line: ${answer.stations
    .map((s) => (s.cards.length > 0 ? 'minmax(190px, 1fr)' : 'minmax(68px, auto)'))
    .join(' ')}">${answer.stations.map((s) => station(s, now)).join('')}</ol>
</section>
${shippedList(answer.shipped, now)}
<p class="other"><button type="button" class="quiet" data-change-repo>Follow another repo</button></p>`
}
