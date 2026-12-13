import { assert, test } from 'orca/testing'
import { buildBoard } from './board'
import { answer, issue, labeled, NOW } from './fixtures'
import { duration, render } from './view'

const ok = (topics: Parameters<typeof answer>[0]) => ({
  state: 'ok' as const,
  ...buildBoard('acme/shop', answer(topics), NOW)
})

test('escapes what comes from GitHub', () => {
  const html = render(
    ok([
      issue(1, ['factory:needs-human'], {
        title: '<img src=x onerror=alert(1)>',
        comments: {
          nodes: [
            {
              body: '### 🛡️ Needs a human\n**Rule:** <b>x</b>  ·  **Question:** <script>alert(1)</script>',
              createdAt: '2026-12-13T09:00:00Z'
            }
          ]
        }
      })
    ]),
    NOW
  )
  assert.ok(!html.includes('<img src=x'), 'title escaped')
  assert.ok(!html.includes('<script>'), 'question escaped')
  assert.ok(!html.includes('<b>x</b>'), 'rule escaped')
  assert.ok(html.includes('&lt;script&gt;'))
})

test('only links to GitHub', () => {
  const html = render(ok([issue(1, ['factory:intake'], { url: 'javascript:alert(1)' })]), NOW)
  assert.ok(!html.includes('javascript:'))
})

test('shows who asks, where to answer, and the avatar of the bot', () => {
  const html = render(
    ok([
      issue(1, ['factory:needs-human'], {
        timelineItems: { nodes: [labeled('factory:ready-for-dev', '2026-12-13T09:00:00Z')] }
      })
    ]),
    NOW
  )
  assert.ok(html.includes('Waiting for you'))
  assert.ok(html.includes('<strong>dev</strong> asks'))
  assert.ok(html.includes('Answer <strong>dev</strong> in Orca, under Needs you'))
  assert.ok(html.includes('assets/bots/dev.png'))
})

test('lights the robot that works on a topic', () => {
  const html = render(ok([issue(3, ['factory:ready-for-dev', 'factory:in-progress'])]), NOW)
  assert.ok(html.includes('avatar sm lit'))
  assert.ok(html.includes('<strong>dev</strong> is working on it, for 2 h'))
  assert.ok(html.includes('Nothing waits for you'))
})

test('asks for the repo first, and explains a GitHub problem', () => {
  assert.ok(render({ state: 'no-repo' }, NOW).includes('The GitHub repo your squad works on'))
  const html = render({ state: 'error', repo: 'acme/shop', message: 'Run `gh auth login`.' }, NOW)
  assert.ok(html.includes('GitHub cannot be read'))
  assert.ok(html.includes('Run `gh auth login`.'))
})

test('says durations the way people do', () => {
  assert.equal(duration(20_000), 'less than a minute')
  assert.equal(duration(12 * 60_000), '12 min')
  assert.equal(duration(3 * 3600_000), '3 h')
  assert.equal(duration(26 * 3600_000), '1 day')
  assert.equal(duration(-5000), 'less than a minute')
})
