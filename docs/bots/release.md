# release

<img src="../../squad/bots/release/avatar.png" width="220" align="right" alt="The release robot: a postman cap, a paper scarf, a mail bag and a parcel">

The postman. After your Go, release merges, versions, publishes and tells the users who reported
the problem that it is fixed.

## At a glance

- **Wakes up on:** `factory:ready-to-release`, which only happens after your `human:go`, relayed
  by the gatekeeper. Checked every 3 minutes.
- **May change:** it merges the PR, pushes a tag and publishes a GitHub Release. It never
  changes code.
- **Hands over to:** nobody: the topic ends with `factory:released`.
- **Asks you:** when the PR is not ready to merge, or when the deploy fails.

## What it does

1. Checks before acting: the PR is out of draft, CI is green and it can be merged. Otherwise it
   asks you, without merging anything.
2. Merges the PR, with the merge method of your project, and deletes the branch.
3. Computes the next version from the last `v*` tag: a `feat:` commit makes a minor version,
   otherwise a `fix:` makes a patch. Never a major one without your decision.
4. Tags the release branch and publishes a GitHub Release, with notes written for your users,
   in your project's language.
5. Checks the deploy, if your project has one, and that your site answers.
6. Closes the loop: comments "Shipped in vX.Y.Z" on the topic, writes a short, friendly message
   on each feedback issue it fixes, and closes them.

## What it never does

- Merge without your `human:go`.
- Change code, rewrite history or delete a published tag.
- Retry a failed deploy blindly.

## Why it works this way

Shipping is always your decision: the gatekeeper asks you before every release, whatever the
rest of your policy says. Once you said Go, everything after it is mechanical, and the people
who reported the problem hear back without you writing a word.

## Its instructions

[`squad/bots/release/SOUL.md`](../../squad/bots/release/SOUL.md), plus the
[rules shared by the whole squad](../../squad/bots/COMMON.md).
