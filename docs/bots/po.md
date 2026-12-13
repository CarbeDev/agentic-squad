# po

<img src="../../squad/bots/po/avatar.png" width="220" align="right" alt="The po robot: a small bowler hat, a paper compass on its chest and a long kraft coat">

The product owner. The PO qualifies every new topic, whether discovery or a human opened it,
and brings it to you with a reasoned recommendation. Nothing is built before your Go.

## At a glance

- **Wakes up on:** `factory:intake`. Checked every 3 minutes.
- **May change:** issues only, by commenting. It reads the code, it never changes it.
- **Hands over to:** you, with `factory:needs-human`. After your Go, the
  [gatekeeper](gatekeeper.md) sends the topic to [spec](spec.md).
- **Asks you:** always, for every topic (rule `product-go-no-go`).

## What it does

1. Reads the topic. If a human opened it, it restates it as a problem, not a solution.
2. Enriches it: related feedback, the current state of the code, related topics already shipped
   or in progress.
3. Posts an opportunity brief as a comment:
   - **Problem:** who, when, and what it costs them.
   - **Evidence:** links and numbers.
   - **Hypothesis:** "if we do X, then Y".
   - **Success criterion:** how we will know it is solved, in a way anyone can check.
   - **Scope:** what is in, what is out.
   - **Size** (S, M or L) and **its recommendation**, Go or No-go, with its reason in one
     sentence.
4. Asks at most three questions, when something is missing that only you can tell.
5. Asks for your decision, in Orca under "Needs you" and on the issue.

If you answer its questions and put `factory:intake` back, it updates the brief and asks again.

## What it never does

- Write the spec, or pick the technical solution.
- Decide in your place.

## Why it works this way

This is the most important stop of the line: you only spend agents' time and your attention on
topics you chose. The brief is written so you can decide in 30 seconds, from your phone.

## Its instructions

[`squad/bots/po/SOUL.md`](../../squad/bots/po/SOUL.md), plus the
[rules shared by the whole squad](../../squad/bots/COMMON.md).
