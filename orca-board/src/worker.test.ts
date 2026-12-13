// Runs src/worker.ts's activate(orca) over a mock host, with `gh` swapped for canned answers.
import { assert, mockHost, mountWorker, test } from 'orca/testing'
import { answer, issue, NOW } from './fixtures'
import * as main from './worker'

function fakeGh(reply: () => unknown, calls: string[][] = []) {
  main.deps.now = () => NOW
  main.deps.gh = async (args) => {
    calls.push(args)
    return JSON.stringify(reply())
  }
}

test('asks for a repo first', async () => {
  fakeGh(() => answer([]))
  const worker = await mountWorker(main, { host: mockHost() })
  assert.deepEqual(await worker.request('board.get', {}), { state: 'no-repo' })
  await worker.deactivate()
})

test('reads the repo with one GraphQL query and answers the board', async () => {
  const calls: string[][] = []
  fakeGh(() => answer([issue(1, ['factory:intake'])]), calls)
  const worker = await mountWorker(main, { host: mockHost() })
  const board = await worker.request('repo.set', { repo: 'acme/shop' })
  assert.equal(board.state, 'ok')
  if (board.state === 'ok') assert.equal(board.stations[0].cards[0].number, 1)
  assert.deepEqual(calls[0].slice(0, 2), ['api', 'graphql'])
  assert.ok(calls[0].includes('owner=acme') && calls[0].includes('name=shop'))
  await worker.deactivate()
})

test('remembers the repo and reuses a fresh answer', async () => {
  const calls: string[][] = []
  fakeGh(() => answer([]), calls)
  const host = mockHost()
  const worker = await mountWorker(main, { host })
  await worker.request('repo.set', { repo: 'acme/shop' })
  await worker.request('board.get', {})
  assert.equal(calls.length, 1)
  await worker.request('board.get', { force: true })
  assert.equal(calls.length, 2)
  assert.equal(host.data().storage.repo, 'acme/shop')
  await worker.deactivate()
})

test('asks again with the feedback label the profile names', async () => {
  const calls: string[][] = []
  fakeGh(
    () => answer([], { profile: { text: 'support_label: feedback\n' } }),
    calls
  )
  const worker = await mountWorker(main, { host: mockHost() })
  await worker.request('repo.set', { repo: 'acme/shop' })
  await worker.request('board.get', { force: true })
  assert.ok(calls[0].includes('support=support'))
  assert.ok(calls[1].includes('support=feedback'))
  await worker.deactivate()
})

test('refuses a malformed repo', async () => {
  fakeGh(() => answer([]))
  const worker = await mountWorker(main, { host: mockHost() })
  let code = ''
  try {
    await worker.request('repo.set', { repo: 'not a repo' })
  } catch (error) {
    code = (error as { code?: string }).code ?? ''
  }
  assert.equal(code, 'invalid_params')
  await worker.deactivate()
})

test('explains a gh that is not signed in', async () => {
  main.deps.now = () => NOW
  main.deps.gh = async () => {
    throw new Error('To get started with GitHub CLI, please run:  gh auth login')
  }
  const worker = await mountWorker(main, { host: mockHost() })
  const board = await worker.request('repo.set', { repo: 'acme/other' })
  assert.equal(board.state, 'error')
  if (board.state === 'error') assert.match(board.message, /gh auth login/)
  await worker.deactivate()
})

test('tells open panels when a refresh finds the board changed', async () => {
  let labels = ['factory:intake']
  fakeGh(() => answer([issue(1, labels)]))
  const worker = await mountWorker(main, { host: mockHost() })
  await worker.request('repo.set', { repo: 'acme/shop' })

  await main.poll()
  assert.equal(worker.posts.length, 0, 'nothing moved: no post')

  labels = ['factory:ready-for-spec']
  await main.poll()
  assert.equal(worker.posts.length, 1)
  assert.equal(worker.posts[0].event, 'board.changed')
  await worker.deactivate()
})
