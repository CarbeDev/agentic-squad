# spec

<img src="../../squad/bots/spec/avatar.png" width="220" align="right" alt="The spec robot: a green draftsman visor, a pencil behind its head and a little reading lamp on its antenna">

The writer. Spec turns an approved topic into a testable spec, versioned on the topic's branch
and opened as a draft PR. Every test and every line of code that follows is checked against it.

## At a glance

- **Wakes up on:** `factory:ready-for-spec` (a new spec) or `factory:spec-changes` (a spec to
  fix). Checked every 3 minutes.
- **Works in:** an Orca worker, on the branch `factory/<n>-<slug>`.
- **May change:** the specs folder only (`specs/` by default).
- **Commits as:** `Factory-Role: spec`.
- **Hands over to:** [spec-review](spec-review.md), with `factory:spec-review`.
- **Asks you:** after a third round trip with spec-review (rule `spec-rounds`).

## What it does

For a new spec:

1. Reads the topic, the PO's brief and your decision, comments included.
2. Starts an Orca worker that creates the topic's branch and writes `specs/<n>-<slug>.md`:
   - **Context**, with a link to the issue;
   - **User story**: "As a…, I want…, so that…";
   - **Acceptance criteria**, numbered, in *Given / When / Then* form, each one checkable by an
     automated test and precise about values and edge cases;
   - **Out of scope**;
   - **Technical impact**: files involved, stored data format, dependencies;
   - **Risks**, referring to the rules of your policy;
   - **Open questions**, empty if there are none.
3. Commits, pushes and opens a draft PR that closes the issue.
4. Comments on the issue with the PR link and a summary of the criteria.

For a spec to fix, it reads spec-review's verdict, applies the fixes on the same branch and
answers point by point.

## What it never does

- Write tests or code. It only changes the specs folder, and the
  [`factory-guard`](../how-it-works.md#the-guardrails) check makes sure of it.

## Why it works this way

The acceptance criteria are the contract of the whole line: [tests](tests.md) writes one test
per criterion, [dev](dev.md) makes them pass, [review](review.md) checks each one is really
done. A vague criterion would let every later step interpret it.

## Its instructions

[`squad/bots/spec/SOUL.md`](../../squad/bots/spec/SOUL.md), plus the
[rules shared by the whole squad](../../squad/bots/COMMON.md).
