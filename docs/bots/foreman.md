# foreman

<img src="../../squad/bots/foreman/avatar.png" width="220" align="right" alt="The foreman robot: a yellow hard hat, a high-visibility vest and a cardboard megaphone">

The site manager. The foreman builds the squad from the kit, keeps it in sync with your
configuration, and tells you how the factory runs. It is the only bot you talk to directly.

## At a glance

- **Wakes up on:** your messages in Orca. It has no automation.
- **May change:** the squad itself: it offers the bots, installs their instructions, creates the
  labels and the automations.
- **Never touches:** the code, the issues or the PRs.
- **Answers to:** "build the squad", "sync", "update" and "factory status".

## What it does

**Build the squad.** It renders the bots' instructions from the kit and from your
`.factory/` files, offers each missing bot in Orca (you accept each card), installs their
instructions, creates the labels, then creates the automations and reports a table of bots,
automations and their state.

**Sync.** After you change `.factory/project.yaml` or `.factory/policy.yaml` and merge it, ask
it to sync: it renders the definitions again, updates the bots and the automations, and reports
any gap without removing anything, unless you ask.

**Update.** The kit is copied onto your server once, at install time. Ask the foreman to
update: it downloads the latest version of the kit, compares it with yours and tells you, in
plain words, what is new and what it changes. Nothing changes until you say Go in Orca. Then it
installs the new kit, keeps the old one as a backup, syncs the squad, and lists what is left to
you: files to copy into your repo (like the `factory-guard` check, which it may not commit),
new options for your profile, or a server script to run again.

**Factory status.** It summarises the open topics per label, those waiting for you, and the
last automation runs, failures included.

## What it never does

- Write code, or act on issues and PRs.
- Edit the rendered definitions by hand: they always come from the kit and from your
  `.factory/` files.

## Why it works this way

The squad is described in files, so it can be rebuilt the same way at any time, and every change
to it goes through a reviewed commit to `.factory/`. The [quick start](../quick-start.md) and
the [manual setup](../manual-setup.md) both end with the foreman building the squad.

## Its instructions

[`squad/bots/foreman/SOUL.md`](../../squad/bots/foreman/SOUL.md). The foreman does not get the
shared rules: it does not work on topics.
