// The panel's page: asks the worker for the board, draws it with src/view.ts, and redraws when
// the worker posts a change. Links open in the browser through Orca, on a click.
import type { BoardAnswer } from './protocol'
import { render } from './view'

const root = document.getElementById('board') as HTMLElement
let answer: BoardAnswer | null = null
let formError = ''
/** True while the person types a repo: a redraw would wipe the field. */
let editing = false

function draw(): void {
  if (editing) return
  root.innerHTML = render(answer, Date.now(), formError)
}

async function load(force = false): Promise<void> {
  root.classList.add('busy')
  try {
    answer = (await orca.plugin.request('board.get', { force })) as BoardAnswer
  } finally {
    root.classList.remove('busy')
    draw()
  }
}

async function follow(repo: string): Promise<void> {
  formError = ''
  editing = false
  try {
    answer = (await orca.plugin.request('repo.set', { repo })) as BoardAnswer
  } catch (error) {
    formError = error instanceof Error ? error.message : String(error)
  }
  draw()
}

root.addEventListener('click', (event) => {
  const target = event.target as HTMLElement
  const anchor = target.closest('a[data-external]') as HTMLAnchorElement | null
  if (anchor) {
    event.preventDefault()
    const url = anchor.getAttribute('href') ?? ''
    if (url.startsWith('https://github.com/')) void orca.shell?.openExternal(url)
    return
  }
  if (target.closest('[data-refresh]')) void load(true)
  if (target.closest('[data-change-repo]')) {
    answer = { state: 'no-repo' }
    formError = ''
    draw()
    ;(root.querySelector('#repo') as HTMLInputElement | null)?.focus()
  }
})

root.addEventListener('focusin', (event) => {
  if ((event.target as HTMLElement).id === 'repo') editing = true
})
root.addEventListener('focusout', (event) => {
  if ((event.target as HTMLElement).id === 'repo') editing = false
})

root.addEventListener('submit', (event) => {
  const form = (event.target as HTMLElement).closest('[data-repo-form]') as HTMLFormElement | null
  if (!form) return
  event.preventDefault()
  const value = (form.elements.namedItem('repo') as HTMLInputElement).value
  void follow(value)
})

// The worker looks again every minute and posts the board when it changed.
orca.plugin.on('board.changed', (next) => {
  answer = next as BoardAnswer
  draw()
})

// Keep "for 12 min" honest between two answers.
setInterval(draw, 30_000)

void load()
