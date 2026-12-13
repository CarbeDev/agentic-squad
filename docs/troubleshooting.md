# Troubleshooting

Problems met while building and running the kit, and their fix.

## The bots fail with "Claude isn't signed in"
The Claude account was added but not **selected**: Orca stays on its `system` account.
`sudo -iu orca orca-ide account select --agent claude --account <id>`.

## An automation never runs, and nothing says why
Its precheck exits non-zero, so the run is skipped silently. Run the precheck by hand as the
`orca` user (`orca-ide automations show <id>` prints it). Common causes: `gh` is not signed in for
the `orca` user, or the label in the precheck does not exist on the repo.

## The release is tagged but GitHub Pages refuses to deploy
The `github-pages` environment only accepts the default branch. Allow tags:
`gh api -X POST repos/<repo>/environments/github-pages/deployment-branch-policies -f name='v*' -f type=tag`.

## `render.sh` says `.factory/project.yaml` is missing
The squad reads the profile from the **default branch**. Merge the profile PR, then run it again.

## `orca-ide status` reports "Browser automation has no backend"
Expected: the server package has no built-in browser. The squad does not need it.

## On Linux the CLI is `orca-ide`, not `orca`
GNOME's screen reader already owns `/usr/bin/orca`.

## Memory limits per terminal are ignored
`ORCA_TERMINAL_MEMORY_MAX` needs cgroup v2. Some VPS (OpenVZ containers on cgroup v1) don't have it:
size the server instead (8 GB of RAM for agents running in parallel).

## Copying files from a Mac adds `._*` files on the server
macOS `tar` adds resource forks. Use `git archive` (as the skill does), or
`tar --no-mac-metadata --no-xattrs`.

## Nested quotes break with `sudo -iu`
`sudo -i` runs a login shell that re-parses the command. For commands with nested quotes, use
`sudo -u orca -H bash -c '...'`.
