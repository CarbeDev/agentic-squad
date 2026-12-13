#!/usr/bin/env python3
"""Render the squad for one project.

Reads the project's `.factory/project.yaml` (and `.factory/policy.yaml` if present),
fills the {{placeholders}} of the kit's bots, labels and automations, and writes
everything the foreman installs into an output directory:

    <out>/project.yaml   <out>/policy.yaml   <out>/FLOW.md
    <out>/labels.yaml    <out>/automations.yaml
    <out>/bots/<role>/SOUL.md     (role SOUL + COMMON.md, except for the foreman)

Usage: render.py --project <repo-clone> --out <dir> [--kit <kit-dir>] [--clone <path-on-server>]
Fails loudly on a missing field or an unknown placeholder: a half-rendered SOUL is
worse than no SOUL.
"""
import argparse
import pathlib
import re
import shutil
import sys

import yaml

PLACEHOLDER = re.compile(r"\{\{\s*([a-z_]+)\s*\}\}")
REQUIRED = ["repo", "product", "owner", "language", "agent", "model"]
PREFIX = re.compile(r"[a-z0-9]+(-[a-z0-9]+)*")


def fail(msg):
    sys.exit(f"render: {msg}")


def load_project(path):
    if not path.exists():
        fail(f"{path} not found. Copy templates/.factory/project.yaml into the repo and fill it in.")
    data = yaml.safe_load(path.read_text()) or {}
    missing = [k for k in REQUIRED if not str(data.get(k) or "").strip()]
    if missing:
        fail(f"{path}: missing {', '.join(missing)}")
    if not re.fullmatch(r"[\w.-]+/[\w.-]+", data["repo"]):
        fail(f"{path}: repo must look like owner/name, got {data['repo']!r}")
    prefix = str(data.get("bot_prefix") or "")
    if prefix and not PREFIX.fullmatch(prefix):
        fail(f"{path}: bot_prefix must be lowercase letters, digits and dashes, got {prefix!r}")
    lines = data.get("large_diff_lines", 1000)
    if isinstance(lines, bool) or not isinstance(lines, int) or lines < 1:
        fail(f"{path}: large_diff_lines must be a positive whole number, got {lines!r}")
    return data


def bot_name(p, role):
    """A role's bot name: `<bot_prefix>-<role>`, or just the role without a prefix."""
    prefix = p.get("bot_prefix") or ""
    return f"{prefix}-{role}" if prefix else role


def variables(p, clone, squad_home, kit):
    paths = p.get("paths") or {}
    cmds = p.get("commands") or {}
    release = p.get("release") or {}
    protected = paths.get("protected") or [".github/", ".factory/"]
    steps = [cmds.get(k) for k in ("install", "check", "test", "build") if (cmds.get(k) or "").strip()]
    return {
        "repo": p["repo"],
        "repo_name": p["repo"].split("/", 1)[1],
        "product": p["product"],
        "context": (p.get("context") or "").strip() or f"{p['product']} (no context given in .factory/project.yaml).",
        "owner": p["owner"],
        "language": p["language"],
        "timezone": p.get("timezone") or "UTC",
        "agent": p["agent"],
        "model": p["model"],
        "specs": paths.get("specs") or "specs/",
        "tests": paths.get("tests") or "tests/",
        "protected": ", ".join(f"`{x}`" for x in protected),
        "cmd_install": cmds.get("install") or "(none)",
        "cmd_check": cmds.get("check") or "(none)",
        "cmd_test": cmds.get("test") or fail("commands.test is required: the squad works test-first"),
        "cmd_build": cmds.get("build") or "(none)",
        "cmd_all": " && ".join(steps),
        "test_framework": p.get("test_framework") or "the project's test framework",
        "release_branch": release.get("branch") or "main",
        "merge": release.get("merge") or "rebase",
        "deploy": (release.get("deploy") or "").strip() or "Releases do not deploy anything.",
        "release_url": release.get("url") or "the product",
        "support_label": p.get("support_label") or "support",
        "clone": clone,
        "squad_home": squad_home,
        "kit": kit,
        "bot_prefix": p.get("bot_prefix") or "",
        "foreman": bot_name(p, "foreman"),
        "large_diff_lines": p.get("large_diff_lines", 1000),
    }


def fill(text, values, where):
    def sub(m):
        key = m.group(1)
        if key not in values:
            fail(f"{where}: unknown placeholder {{{{{key}}}}}")
        return str(values[key])

    return PLACEHOLDER.sub(sub, text)


def main():
    here = pathlib.Path(__file__).resolve().parent
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--project", required=True, type=pathlib.Path, help="clone of the target repo")
    ap.add_argument("--out", required=True, type=pathlib.Path)
    ap.add_argument("--kit", default=str(here.parent), help="kit path, as the bots will see it")
    ap.add_argument("--clone", help="clone path, as the bots will see it (default: --project)")
    a = ap.parse_args()

    project_file = a.project / ".factory" / "project.yaml"
    p = load_project(project_file)
    clone = a.clone or str(a.project.resolve())
    v = variables(p, clone, str(a.out), a.kit)

    out = a.out
    if (out / "bots").exists():
        shutil.rmtree(out / "bots")
    (out / "bots").mkdir(parents=True, exist_ok=True)

    common = fill((here / "bots" / "COMMON.md").read_text(), v, "COMMON.md")
    roles = sorted(d.name for d in (here / "bots").iterdir() if d.is_dir())
    for role in roles:
        soul = fill((here / "bots" / role / "SOUL.md").read_text(), v, f"bots/{role}/SOUL.md")
        if role != "foreman":
            soul = soul.rstrip() + "\n\n" + common
        (out / "bots" / bot_name(p, role)).mkdir()
        (out / "bots" / bot_name(p, role) / "SOUL.md").write_text(soul)

    for name in ("labels.yaml", "automations.yaml", "FLOW.md"):
        text = fill((here / name).read_text(), v, name)
        if name.endswith(".yaml"):
            data = yaml.safe_load(text)  # must still parse once filled
            if name == "automations.yaml":
                for auto in data["automations"]:
                    if auto["bot"] not in roles:
                        fail(f"automations.yaml: unknown bot {auto['bot']!r}")
                    auto["bot"] = bot_name(p, auto["bot"])
                header = "# Rendered by squad/render.py for " + p["repo"] + ". Edit the kit, not this file.\n"
                text = header + yaml.safe_dump(data, sort_keys=False, allow_unicode=True, width=200)
        (out / name).write_text(text)

    policy = a.project / ".factory" / "policy.yaml"
    if not policy.exists():
        policy = here.parent / "templates" / ".factory" / "policy.yaml"
    policy_text = fill(policy.read_text(), v, "policy.yaml")
    yaml.safe_load(policy_text)  # must still parse once filled
    (out / "policy.yaml").write_text(policy_text)
    shutil.copyfile(project_file, out / "project.yaml")

    print(f"Rendered {len(roles)} bots for {p['repo']} into {out} (bots write in {p['language']}, model {p['model']}, foreman: {v['foreman']}).")


if __name__ == "__main__":
    main()
