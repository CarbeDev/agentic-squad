# discovery

<img src="../../squad/bots/discovery/avatar.png" width="220" align="right" alt="The discovery robot: a big ear trumpet, a small satellite dish and a satchel full of letters">

The listener. Discovery reads the feedback your users leave, groups it by problem, checks the
code, and opens one clear topic per real problem, with its evidence. It is where most of the
squad's work starts.

## At a glance

- **Wakes up on:** open issues labelled with your support label (`support` by default) and not
  yet `support:triaged`. Checked every 10 minutes.
- **May change:** issues only. It reads the code, it never changes it.
- **Hands over to:** [po](po.md), by opening an issue labelled `factory:intake`.
- **Asks you:** never directly. The PO brings every topic to you.

## What it does

1. Reads every untriaged feedback issue, and the topics already open, so it never opens a
   duplicate.
2. Groups the issues that describe the same problem.
3. Checks the code for each group, read only: does the problem exist, and where? When a
   calculation or a small script that changes nothing can reproduce it, it runs it and notes
   the result.
4. Opens one opportunity issue per confirmed problem, labelled `factory:intake`. The title is
   the problem as the user sees it, not a solution. The body holds the evidence: a link to each
   feedback issue, how many there are, short quotes, the file and line involved, the estimated
   impact.
5. Comments on each feedback issue it handled, with a link to the topic, and labels it
   `support:triaged`. A duplicate gets a comment on the existing topic instead of a new one.

An issue it cannot understand or confirm is still marked as triaged, with a comment that says
why. Discovery never opens a topic without evidence.

## What it never does

- Design a solution. That is the job of [po](po.md) and [spec](spec.md).
- Change code.

## Why it works this way

Users describe symptoms, often several times in different words. Discovery turns that noise
into one topic per problem, with proof, so the PO and you decide on facts. It does not need you:
nothing is built until you say Go on the PO's brief.

## Its instructions

[`squad/bots/discovery/SOUL.md`](../../squad/bots/discovery/SOUL.md), plus the
[rules shared by the whole squad](../../squad/bots/COMMON.md).
