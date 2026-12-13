# review

<img src="../../squad/bots/review/avatar.png" width="220" align="right" alt="The review robot: a flat inspector cap, a red tie and a clipboard">

The inspector. Review does one code review, in a fresh context, before anything ships: spec
compliance, test integrity, security and quality.

## At a glance

- **Wakes up on:** `factory:in-review`. Checked every 3 minutes.
- **Reads:** the issue, the spec, the full PR diff, the CI result and the code around the diff.
  Not the other bots' exchanges.
- **May change:** nothing. It comments.
- **Hands over to:** the [gatekeeper](gatekeeper.md) with `factory:gate` when the code is ready,
  or back to [dev](dev.md) with `factory:ready-for-dev`.
- **Asks you:** after a third round trip with dev (rule `review-rounds`).

## What it does

It checks, in this order:

1. **Spec compliance:** is every acceptance criterion implemented and covered by a test? Does the
   code do anything the spec does not ask for?
2. **Test integrity:** were the tests changed after the tests bot's commit? Does the code hide
   workarounds, like special cases for tests or hard-coded values that match the expectations?
3. **Security:** user input shown without escaping, injection, authentication and permissions,
   secrets, stored data.
4. **Quality:** readability, consistency with the surrounding code, forgotten edge cases.

Its verdict is a PR comment, summarised on the issue: **ready**, with the checks done, or
**fixes needed**, as a numbered list where each point gives the file and line, the scenario
that breaks and the expected behaviour.

## What it never does

- Fix the code itself.
- Approve or merge the PR.
- Raise a remark it cannot back with a line and a concrete scenario. No style or taste remarks.

## Why it works this way

One careful review that only reports real problems is worth more than many noisy ones. Starting
from a fresh context, it reads the change as it is, not as dev explained it.

## Its instructions

[`squad/bots/review/SOUL.md`](../../squad/bots/review/SOUL.md), plus the
[rules shared by the whole squad](../../squad/bots/COMMON.md).
