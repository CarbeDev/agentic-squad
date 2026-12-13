// GitHub answers for the tests, shaped like the worker's GraphQL query, with comments written in
// the squad's real formats (squad/bots/COMMON.md, .factory/policy.yaml).
import type { GhAnswer, GhIssue } from './board'

export const NOW = Date.parse('2026-12-13T12:00:00Z')

export function issue(number: number, labels: string[], extra: Partial<GhIssue> = {}): GhIssue {
  return {
    number,
    title: `Topic ${number}`,
    url: `https://github.com/acme/shop/issues/${number}`,
    updatedAt: '2026-12-13T10:00:00Z',
    labels: { nodes: labels.map((name) => ({ name })) },
    timelineItems: { nodes: [] },
    comments: { nodes: [] },
    closedByPullRequestsReferences: { nodes: [] },
    ...extra
  }
}

export const labeled = (name: string, createdAt: string) => ({ createdAt, label: { name } })

export function answer(
  topics: GhIssue[],
  more: Partial<NonNullable<GhAnswer['data']['repository']>> = {}
): GhAnswer {
  return {
    data: {
      repository: {
        profile: { text: 'repo: acme/shop\nsupport_label: support\n' },
        topics: { nodes: topics },
        shipped: { nodes: [] },
        inbox: { nodes: [] },
        ...more
      }
    }
  }
}
