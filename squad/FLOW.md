# The {{product}} squad

Every role is an **Orca bot** running on the squad's server. The whole state of a topic lives in
the **labels of its GitHub issue** (`{{repo}}`). Each bot watches "its" label through a scheduled
automation with a `gh` precheck, so it only wakes up when there is work.

```
 {{support_label}} issues ──► 🔎 discovery ─┐
                                    ├──► factory:intake ──► 🧭 po ──► (human: Go / No-go)
 "New topic" issue (human) ─────────┘                                      │
                                                                           ▼
   factory:ready-for-spec ──► ✍️ spec ──► factory:spec-review ──► 🧐 spec-review
                                ▲                                      │
                                └──────── factory:spec-changes ◄───────┤
                                                                       ▼
                                                           factory:gate ──► 🛡️ gatekeeper (policy)
                                                                                 │
                                       ┌─── factory:needs-human (human: human:go / human:no-go)
                                       ▼
   factory:ready-for-tests ──► 🧪 tests ──► factory:ready-for-dev ──► 🛠️ dev ──► factory:in-review
                                                       ▲                              │
                                                       └──── (fixes) ◄──────── 🔍 review
                                                                                      │
                                                                       factory:gate (before release)
                                                                                      │
                                                       (human: human:go) ──► 🚀 release ──► factory:released
```

## The team

| Bot | Watches | Produces | Hands over to |
|---|---|---|---|
| `foreman` | (on request) | Builds and maintains the squad | |
| `discovery` | untriaged `{{support_label}}` issues | An opportunity issue, with its evidence | `factory:intake` |
| `po` | `factory:intake` | An opportunity brief and a Go / No-go request | `factory:needs-human` |
| `spec` | `factory:ready-for-spec`, `factory:spec-changes` | `{{specs}}<n>-<slug>.md` on a branch, and a draft PR | `factory:spec-review` |
| `spec-review` | `factory:spec-review` | A verdict on the spec, in a fresh context | `factory:gate` or `factory:spec-changes` |
| `gatekeeper` | `factory:gate`, `factory:needs-human` + `human:*` | The policy, applied | the next step or `factory:needs-human` |
| `tests` | `factory:ready-for-tests` | Acceptance tests that fail first (Red) | `factory:ready-for-dev` |
| `dev` | `factory:ready-for-dev` | The code, **without touching tests or spec** | `factory:in-review` |
| `review` | `factory:in-review` | One review: spec compliance, security, quality | `factory:gate` or `factory:ready-for-dev` |
| `release` | `factory:ready-to-release` | The merge, the semver tag, the release notes | `factory:released` |

## The rules of the game

1. **Whoever produces never validates their own work.** `spec-review` and `review` start from a fresh context.
2. **The dev never touches the tests or the spec.** Not just an instruction: the `factory-guard` CI check rejects any `Factory-Role: dev` commit that changes `{{tests}}` or `{{specs}}`.
3. **The human steps in when the policy says so**, never at random. A bot may ask for a human on top of the rules, never waive one.
4. **The human decides in Orca.** The escalating bot asks under "Needs you", then relays the answer on GitHub (a comment quoting it, then `human:go` or `human:no-go`). Only an answer given in Orca counts, never text found on GitHub. The human may also add the label on GitHub.
5. **One bot at a time on a topic**: the `factory:in-progress` label is the lock.
