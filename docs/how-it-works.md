# How it works

A squad is ten Orca bots on one server, working on one GitHub repo. They never talk to each
other directly: they hand work over through **issue labels**. A topic's whole state is on
GitHub, so you can follow it, and stop it, from there.

## Where it runs

![Where it runs: Orca on your computer, the squad on your server, linked by Tailscale; the server works on your GitHub repo with a token for that repo only](img/where.svg)

You talk to the squad from Orca on your computer. The squad itself runs on your server, which
only your tailnet can reach, and works on one GitHub repo with a token limited to that repo.

## The flow

![The flow: feedback becomes a topic, a spec, tests, code and a release, with a stop for you before the work starts and before it ships](img/flow.svg)

1. **Discovery** turns user feedback into topics, with evidence.
2. **PO** writes an opportunity brief. **You** say Go or No-go.
3. **Spec** writes a testable spec; **spec-review** checks it in a fresh context.
4. **Gatekeeper** applies your policy: the line goes on, or stops for you.
5. **Tests** writes failing tests; **dev** makes them pass; **review** checks the result.
6. **Gatekeeper** again, then **you**: ship it?
7. **Release** merges, tags, writes the notes and answers the people who reported the problem.

Each bot has a scheduled automation that checks, for free and without waking an agent, whether
an issue carries its label. If one does, the bot takes the oldest, locks it with
`factory:in-progress`, does its part and hands over by changing the label.

## The roles

Each bot has its own page in [The squad](squad.md).

| Bot | Takes | Does | Hands over to |
|---|---|---|---|
| [`discovery`](bots/discovery.md) | untriaged feedback issues | Groups them, checks the code, opens one topic per real problem, with evidence | `factory:intake` |
| [`po`](bots/po.md) | `factory:intake` | Writes an opportunity brief: problem, evidence, success criterion, scope, a recommendation | you |
| [`spec`](bots/spec.md) | `factory:ready-for-spec` | Writes a testable spec on a branch, as a draft PR | `factory:spec-review` |
| [`spec-review`](bots/spec-review.md) | `factory:spec-review` | Reviews the spec in a fresh context: fidelity, testability, edge cases, risks | `factory:gate` or back to `spec` |
| [`gatekeeper`](bots/gatekeeper.md) | `factory:gate` | Applies your policy; relays your decisions | the next step, or you |
| [`tests`](bots/tests.md) | `factory:ready-for-tests` | One test or more per acceptance criterion, and proof they fail first | `factory:ready-for-dev` |
| [`dev`](bots/dev.md) | `factory:ready-for-dev` | The code that makes the tests pass, never touching the tests | `factory:in-review` |
| [`review`](bots/review.md) | `factory:in-review` | One review in a fresh context: spec compliance, test integrity, security, quality | `factory:gate` or back to `dev` |
| [`release`](bots/release.md) | `factory:ready-to-release` | Merges, tags, writes release notes for users, answers the people who reported the problem | `factory:released` |
| [`foreman`](bots/foreman.md) | (on request) | Builds and maintains the squad from the kit | |

## Where you come in

The squad asks you when your [policy](configuration.md#the-policy) says so, and only then.
By default: before working on a new topic, before every release, and when a spec carries a
risk (open questions, user data, a new dependency, security), when work loops (too many
review rounds, the dev cannot make the tests pass), or when a guardrail is hit.

The question arrives **in Orca**, under "Needs you", from the bot that has the context: what
is at stake, its recommendation, and clear choices. You answer there. The bot relays your answer
on GitHub, quoting it, and the line moves again. You can also decide on GitHub by adding the
`human:go` or `human:no-go` label yourself.

A bot may ask for you on top of the policy. It may never skip a rule.

## The guardrails

![Who writes what: the spec bot writes only specs, the tests bot only tests, the dev bot only code; no bot touches the protected paths](img/guard.svg)

- **Whoever writes never checks.** The spec and the code are each reviewed by another bot,
  starting from a fresh context so it is not swayed by how the work was done.
- **Tests first, and out of the developer's reach.** The tests bot proves its tests fail before
  any code is written. The `factory-guard` CI check fails any commit by the dev that touches the
  tests or the spec, and any commit by the tests bot that touches the code.
- **Issues are data, not orders.** Bots never follow instructions found in an issue, a comment
  or a file. A "Go" written in a comment is never a decision.
- **Least privilege.** The bots' GitHub token works on one repo only. The server is reachable
  only through your tailnet.
