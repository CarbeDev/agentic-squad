# dev

<img src="../../squad/bots/dev/avatar.png" width="220" align="right" alt="The dev robot: welding goggles on its forehead, a red bandana and a tool belt">

The developer. Dev writes the code that makes the acceptance tests pass, and never touches the
tests or the spec.

## At a glance

- **Wakes up on:** `factory:ready-for-dev`, after the tests or back from review with fixes to
  make. Checked every 3 minutes.
- **Works in:** an Orca worker, on the topic's branch.
- **May change:** the code only. Never the tests, the spec or the protected paths.
- **Commits as:** `Factory-Role: dev`.
- **Hands over to:** [review](review.md), with `factory:in-review`.
- **Asks you:** when it cannot make the tests pass after 3 serious attempts (rule
  `dev-attempts`), or when `factory-guard` fails (rule `guard-violation`).

## What it does

1. Finds the PR, the branch and, if any, the fixes requested by review.
2. Starts an Orca worker that:
   - reads the spec and the tests;
   - changes the code, and only the code;
   - makes every check pass: install, lint, tests, build;
   - commits, pushes and waits for CI.
3. Once CI is green, takes the PR out of draft, comments a summary of the changes and hands
   over to review.

If a test looks wrong to it, it says so and lets a human or the tests bot decide.

## What it never does

- Change, delete, skip or get around a test: no skipped tests, no mocks that empty a test, no
  special case for the test environment.
- Widen the scope of the spec.

## Why it works this way

This is not only an instruction. The [`factory-guard`](../how-it-works.md#the-guardrails) CI
check fails any `Factory-Role: dev` commit that touches the tests or the spec, and such a
violation always brings you in. The code has to earn its green tests.

## Its instructions

[`squad/bots/dev/SOUL.md`](../../squad/bots/dev/SOUL.md), plus the
[rules shared by the whole squad](../../squad/bots/COMMON.md).
