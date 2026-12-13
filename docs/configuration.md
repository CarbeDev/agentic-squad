# Configuration

Two files at the root of your repo drive the squad: `.factory/project.yaml` (your project)
and `.factory/policy.yaml` (when a human decides). The `install-squad` skill drafts both;
you own them from then on.

After changing either one, merge the change, then ask the foreman: **sync**. It renders the
bots' instructions again from the kit and your files, and updates the automations.

![From your files to the squad: the foreman combines the kit with your .factory files and updates the bots, the labels, the automations and the policy](img/sync.svg)

## The project

[`templates/.factory/project.yaml`](../templates/.factory/project.yaml) is the commented template.

| Field | What it does |
|---|---|
| `repo` | Your repo, as `owner/name`. |
| `product` | How the bots call your product. |
| `context` | A paragraph every bot reads before every task: what the product does, for whom, and the constraints that matter. Worth writing well. |
| `owner` | How the bots address you. |
| `language` | The language your bots write in: issues, comments, release notes, and their messages in Orca. Commits, branches and code stay in English. |
| `timezone` | For the automation schedules. |
| `bot_prefix` | Optional. Several squads on one server? With `shop`, the bots are `shop-foreman`, `shop-po`, `shop-dev`… |
| `large_diff_lines` | Optional, 1000 by default. A PR whose diff is bigger than this, generated files and lockfiles aside, waits for your decision before release. |
| `agent`, `model` | The agent CLI and the model every bot and worker runs. |
| `paths.specs`, `paths.tests` | Where specs and tests live. Each has one owner: only the spec bot writes specs, only the tests bot writes tests. |
| `paths.protected` | Paths no bot ever edits. The CI workflows and `.factory/` itself are protected by default. |
| `commands` | `install`, `check`, `test`, `build`, run from the repo root. `test` is required; leave the others empty if you have none. |
| `test_framework` | Named in the tests bot's instructions. |
| `toolchain.node` | Installs this Node.js major version on the server. |
| `release` | The release branch, the merge method, what a release deploys and the URL to check after it. |
| `support_label` | The label of user feedback issues, triaged by the discovery bot. |

## The policy

[`templates/.factory/policy.yaml`](../templates/.factory/policy.yaml) is the default policy.
Each rule has an `id`, a `when` written in plain words, and optionally a `why`. Rules are
grouped by when they are checked:

- `always`: the product Go / No-go on every new topic, and the release.
- `spec`: checked on the approved spec, before any test is written.
- `process`: loops and guardrails, checked at every checkpoint.
- `size`: checked on the PR before release.

A rule can use any field of `project.yaml` as a placeholder: the default `large-diff` rule reads
`the PR diff exceeds {{large_diff_lines}} lines`, so you change the threshold in `project.yaml`.

Add the rules your project needs, in your own words: "the spec changes the payment flow",
"the PR touches the database schema". Remove the ones you don't want. The gatekeeper applies
them as written, so write them as you would for a careful colleague.

## The guard

The `factory-guard` workflow reads `paths` from `.factory/project.yaml` **on the PR's base
branch**, so a PR cannot widen its own lane. It checks every commit that carries a
`Factory-Role` trailer.

On the squad's branches (`factory/*`), a commit without a trailer is held to the dev's lane:
it may change the code, never the tests, the specs or the protected paths. A bot cannot get
around the guard by leaving its trailer out. If you fix a test or a spec yourself on a squad
branch, add the matching trailer (`Factory-Role: tests` or `Factory-Role: spec`) to your commit.

On every other branch, commits without a trailer are ignored: your own PRs are never blocked.
