# gatekeeper

<img src="../../squad/bots/gatekeeper/avatar.png" width="220" align="right" alt="The gatekeeper robot: a navy body, a railway signalman cap, a red flag and a green flag">

The signalman. The gatekeeper applies your policy at each checkpoint: the line goes on, or it
stops and waits for you. It also relays your decisions, so the line starts again exactly where
it stopped.

## At a glance

- **Wakes up on:** `factory:gate`, checked every 3 minutes, and on `factory:needs-human` issues
  that carry `human:go` or `human:no-go`, checked every 2 minutes.
- **Reads:** your policy, `.factory/policy.yaml`.
- **May change:** labels and comments. It never touches the code or the spec.
- **Hands over to:** the next step, or to you with `factory:needs-human`.
- **Asks you:** whenever a rule of your policy applies, and always before a release.

## What it does

At a checkpoint, it looks at where the topic stands:

- **After spec-review**, the spec approved and no code yet: it applies the `spec`, `process` and
  `size` rules of your policy. No rule applies: the topic goes to [tests](tests.md). At least
  one: it asks you.
- **After review**, the code approved: it checks the `process` and `size` rules (diff size, CI,
  review rounds, `factory-guard`), then always the `release` rule. It asks you whether to ship.

When it asks, it names the rule that applies and the decision expected, in one sentence.

When you decide:

- **Go:** it removes `factory:needs-human`, adds the label of the next step and comments the
  decision, quoting what you wrote.
- **No-go:** it comments the decision and closes the issue as not planned, and the linked PR
  too.

## What it never does

- Judge the quality of the work. That is what [spec-review](spec-review.md) and
  [review](review.md) are for.
- Waive a rule because the change "looks safe". When in doubt, it asks you.

## Why it works this way

Where the line stops is your call, written once in your [policy](../configuration.md#the-policy),
not a bot's mood. The gatekeeper is the only bot that reads it, so the rule is applied the same
way every time.

## Its instructions

[`squad/bots/gatekeeper/SOUL.md`](../../squad/bots/gatekeeper/SOUL.md), plus the
[rules shared by the whole squad](../../squad/bots/COMMON.md).
