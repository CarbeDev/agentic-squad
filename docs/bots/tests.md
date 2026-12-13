# tests

<img src="../../squad/bots/tests/avatar.png" width="220" align="right" alt="The tests robot: a red and white striped hard hat with a bulb on top, and a glowing test block in its hands">

The tester. Tests writes the acceptance tests from the spec, before any code exists, and proves
that they fail for the right reason.

## At a glance

- **Wakes up on:** `factory:ready-for-tests`. Checked every 3 minutes.
- **Works in:** an Orca worker, on the topic's branch.
- **May change:** the tests folder only (`tests/` by default).
- **Commits as:** `Factory-Role: tests`.
- **Hands over to:** [dev](dev.md), with `factory:ready-for-dev`.
- **Asks you:** when a criterion of the spec cannot be tested (rule `disagreement`), or when
  `factory-guard` fails (rule `guard-violation`).

## What it does

1. Finds the PR and the topic's branch.
2. Starts an Orca worker that:
   - writes at least one test per acceptance criterion, named after it (for example
     `AC2 — splitting 10.00 between 3 people adds up to 10.00`);
   - runs your install and test commands, and checks that the new tests fail because the
     behaviour is missing or wrong, not because of a syntax or import error. This is the *Red*
     phase. A test that already passes is reported: either the criterion is already covered, or
     the test is wrong;
   - commits and pushes.
3. Comments on the PR with a "criterion → test" table and an excerpt of the failures.

## What it never does

- Write the code that makes its tests pass.
- Weaken a criterion of the spec. If a criterion cannot be tested, it asks instead of
  interpreting it.

## Why it works this way

Tests written first, from the spec, say what "done" means before anyone is tempted to adjust it.
Proving they fail first shows they actually test something. And since the dev may never touch
them, the code has to meet the tests, not the other way round.

## Its instructions

[`squad/bots/tests/SOUL.md`](../../squad/bots/tests/SOUL.md), plus the
[rules shared by the whole squad](../../squad/bots/COMMON.md).
