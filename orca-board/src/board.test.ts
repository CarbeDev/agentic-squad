import { assert, test } from 'orca/testing'
import { buildBoard } from './board'
import { answer, issue, labeled, NOW } from './fixtures'

const where = (board: ReturnType<typeof buildBoard>) =>
  Object.fromEntries(board.stations.map((s) => [s.id, s.cards.map((c) => c.number)]))

test('puts each topic at its station, the bot whose turn it is on it', () => {
  const board = buildBoard(
    'acme/shop',
    answer([
      issue(1, ['factory:intake']),
      issue(2, ['factory:spec-review', 'factory:in-progress']),
      issue(3, ['factory:ready-for-dev']),
      issue(7, ['factory:spec-changes'])
    ]),
    NOW
  )
  assert.deepEqual(where(board), {
    intake: [1],
    spec: [2, 7],
    gate: [],
    tests: [],
    dev: [3],
    review: [],
    release: []
  })
  const spec = board.stations[1].cards
  assert.equal(spec[0].bot, 'spec-review')
  assert.equal(spec[0].working, true)
  assert.equal(spec[1].bot, 'spec')
  assert.equal(board.stations[0].cards[0].bot, 'po')
  assert.deepEqual(board.waiting, [])
})

test('a waiting topic shows the bot that asked, its question and its rule', () => {
  const board = buildBoard(
    'acme/shop',
    answer([
      issue(9, ['factory:needs-human'], {
        timelineItems: {
          nodes: [
            labeled('factory:intake', '2026-12-13T09:00:00Z'),
            labeled('factory:needs-human', '2026-12-13T09:30:00Z')
          ]
        },
        comments: {
          nodes: [
            {
              body: "### 🛡️ Besoin d'un humain\n**Règle :** go-no-go-produit  ·  **Question :** est-ce qu'on corrige maintenant ?\n**Contexte :** 4 tickets.",
              createdAt: '2026-12-13T09:30:00Z'
            }
          ]
        }
      }),
      issue(10, ['factory:needs-human', 'human:go'], {
        timelineItems: {
          nodes: [
            labeled('factory:gate', '2026-12-13T08:00:00Z'),
            labeled('factory:needs-human', '2026-12-13T08:05:00Z')
          ]
        },
        comments: {
          nodes: [
            {
              body: '### 🛡️ Needs a human\n**Rule:** user-data, security  ·  **Question:** Do you approve the spec?\n**Context:** ...',
              createdAt: '2026-12-13T08:00:00Z'
            }
          ]
        }
      })
    ]),
    NOW
  )
  const [first, second] = board.waiting
  assert.equal(first.number, 10, 'the longest wait comes first')
  assert.equal(first.bot, 'gatekeeper')
  assert.equal(first.question, 'Do you approve the spec?')
  assert.equal(first.rule, 'user-data, security')
  assert.equal(first.decided, 'go')
  assert.equal(second.bot, 'po')
  assert.equal(second.question, "est-ce qu'on corrige maintenant ?")
  assert.equal(second.rule, 'go-no-go-produit')
  assert.equal(second.since, Date.parse('2026-12-13T09:30:00Z'))
})

test('does not guess who asked when the history does not say', () => {
  const board = buildBoard('acme/shop', answer([issue(11, ['factory:needs-human'])]), NOW)
  assert.equal(board.waiting[0].bot, null)
  assert.equal(board.waiting[0].question, null)
})

test('reads the PR, its checks, the rounds and the last bot step', () => {
  const board = buildBoard(
    'acme/shop',
    answer([
      issue(5, ['factory:in-review'], {
        timelineItems: {
          nodes: [
            labeled('factory:ready-for-dev', '2026-12-13T08:00:00Z'),
            labeled('factory:in-review', '2026-12-13T09:00:00Z'),
            labeled('factory:ready-for-dev', '2026-12-13T10:00:00Z'),
            labeled('factory:in-review', '2026-12-13T11:00:00Z')
          ]
        },
        comments: {
          nodes: [
            { body: '### 🛠️ dev — Fixes made\nDone.', createdAt: '2026-12-13T10:50:00Z' },
            { body: 'A comment by a person.', createdAt: '2026-12-13T10:55:00Z' }
          ]
        },
        closedByPullRequestsReferences: {
          nodes: [
            {
              number: 6,
              url: 'https://github.com/acme/shop/pull/6',
              state: 'OPEN',
              isDraft: false,
              additions: 120,
              deletions: 4,
              statusCheckRollup: { state: 'FAILURE' }
            }
          ]
        }
      })
    ]),
    NOW
  )
  const card = board.stations[5].cards[0]
  assert.equal(card.since, Date.parse('2026-12-13T11:00:00Z'))
  assert.equal(card.reviewRounds, 1)
  assert.deepEqual(card.pr, {
    number: 6,
    url: 'https://github.com/acme/shop/pull/6',
    state: 'open',
    checks: 'fail',
    additions: 120,
    deletions: 4
  })
  assert.equal(card.lastStep?.text, '🛠️ dev — Fixes made')
})

test('counts untriaged feedback with the profile label, and what shipped this week', () => {
  const board = buildBoard(
    'acme/shop',
    answer([], {
      profile: { text: 'repo: acme/shop\nsupport_label: "feedback"\n' },
      inbox: {
        nodes: [
          { labels: { nodes: [{ name: 'feedback' }] } },
          { labels: { nodes: [{ name: 'feedback' }, { name: 'feedback:triaged' }] } }
        ]
      },
      shipped: {
        nodes: [
          {
            number: 4,
            title: 'Round the cents',
            url: 'https://github.com/acme/shop/issues/4',
            closedAt: '2026-12-12T12:00:00Z',
            comments: { nodes: [{ body: '### 🚀 release — Shipped in v1.2.0\nDone.' }] }
          },
          {
            number: 2,
            title: 'Old one',
            url: 'https://github.com/acme/shop/issues/2',
            closedAt: '2026-11-01T12:00:00Z',
            comments: { nodes: [] }
          }
        ]
      }
    }),
    NOW
  )
  assert.equal(board.supportLabel, 'feedback')
  assert.equal(board.inbox, 1)
  assert.deepEqual(
    board.shipped.map((s) => [s.number, s.version]),
    [[4, 'v1.2.0']]
  )
})

test('says so when the repo cannot be seen', () => {
  assert.throws(() => buildBoard('acme/nope', { data: { repository: null } }, NOW), /Repo not found/)
})
