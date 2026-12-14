"""GitHub state adapter for CarbeTech Factory.

GitHub remains the authoritative source of truth for issues, pull requests,
labels, CI status, and task lifecycle. Provides:
  - `GhCliGitHubClient`: real GitHub CLI (`gh`) implementation parsing full
    issue metadata (timestamps, risk, type, domains, stage labels) and full
    PR state (`files`, `commits` with `Factory-Role` trailers, `statusCheckRollup`).
  - `InMemoryGitHubClient`: thread-safe deterministic in-memory implementation
    for unit tests and offline E2E demos.
"""
from __future__ import annotations

from dataclasses import dataclass, field
from datetime import datetime, timezone
import hashlib
import json
import re
import subprocess
import threading
import time
from typing import Any, Protocol

from factory.config import RISK_ORDER
from factory.guard import CommitRecord


DEPENDS_RE = re.compile(r"depends[-_ ]on:\s*([a-z0-9-]+#\d+|#\d+)", re.I)
FACTORY_ROLE_RE = re.compile(r"(?im)^Factory-Role:\s*([a-z0-9_-]+)\s*$")
PASSING_CHECK_CONCLUSIONS = frozenset({"SUCCESS", "NEUTRAL", "SKIPPED"})
FAILING_OR_PENDING_STATES = frozenset(
    {"FAILURE", "ERROR", "TIMED_OUT", "CANCELLED", "ACTION_REQUIRED", "STARTUP_FAILURE", "STALE", "PENDING", "EXPECTED", "QUEUED", "IN_PROGRESS", "WAITING", "REQUESTED"}
)


def parse_iso8601(value: str | None) -> float:
    """Parse GitHub ISO-8601 UTC timestamp into Unix epoch seconds."""
    if not value:
        return time.time()
    try:
        dt = datetime.fromisoformat(value.replace("Z", "+00:00"))
        if dt.tzinfo is None:
            dt = dt.replace(tzinfo=timezone.utc)
        return dt.timestamp()
    except ValueError:
        return time.time()


def extract_factory_role_from_message(message: str) -> str:
    """Extract the `Factory-Role: <role>` git trailer from a commit message."""
    m = FACTORY_ROLE_RE.search(message or "")
    return m.group(1).strip().lower() if m else ""


def evaluate_status_check_rollup(rollup: list[dict[str, Any]] | None) -> bool:
    """Evaluate GitHub's `statusCheckRollup` fail-closed.

    Returns True ONLY when at least one check/status exists AND every check has
    completed with a passing conclusion (SUCCESS/NEUTRAL/SKIPPED) and no check
    is failing or still pending.
    """
    if not rollup:
        return False
    for entry in rollup:
        typename = entry.get("__typename", "")
        if typename == "StatusContext" or ("state" in entry and "conclusion" not in entry):
            state = str(entry.get("state") or "").upper()
            if state != "SUCCESS":
                return False
        else:
            status = str(entry.get("status") or "").upper()
            conclusion = str(entry.get("conclusion") or "").upper()
            if status and status != "COMPLETED":
                return False
            if conclusion not in PASSING_CHECK_CONCLUSIONS:
                return False
            if status in FAILING_OR_PENDING_STATES or conclusion in FAILING_OR_PENDING_STATES:
                return False
    return True


def parse_gh_issue_json(repo: str, item: dict[str, Any]) -> GitHubIssue:
    """Convert a real `gh issue list/view --json` item into a populated `GitHubIssue`."""
    labels = [l["name"] if isinstance(l, dict) else str(l) for l in (item.get("labels") or [])]
    body = item.get("body") or ""
    deps = [m.group(1) for m in DEPENDS_RE.finditer(body)]

    issue_type = ""
    declared_risk = "low"
    sensitive_domains: list[str] = []
    stage = ""

    for lbl in labels:
        low = lbl.strip().lower()
        if low.startswith("type:") and not issue_type:
            issue_type = low[len("type:") :]
        elif low.startswith("risk:"):
            r = low[len("risk:") :]
            if r in RISK_ORDER and RISK_ORDER[r] >= RISK_ORDER[declared_risk]:
                declared_risk = r
        elif low.startswith("domain:"):
            dom = low[len("domain:") :]
            if dom and dom not in sensitive_domains:
                sensitive_domains.append(dom)
        elif low.startswith("factory:stage:"):
            stage = lbl.strip()[len("factory:stage:") :]

    comments_raw = item.get("comments") or []
    comments: list[dict[str, Any]] = []
    for c in comments_raw:
        if isinstance(c, dict):
            author_val = c.get("author")
            author = author_val.get("login", "") if isinstance(author_val, dict) else str(author_val or "")
            comments.append(
                {
                    "author": author,
                    "body": str(c.get("body") or ""),
                    "created_at": parse_iso8601(c.get("createdAt")),
                }
            )

    return GitHubIssue(
        repo=repo,
        number=int(item["number"]),
        title=str(item.get("title") or ""),
        body=body,
        labels=labels,
        state=str(item.get("state") or "open").lower(),
        issue_type=issue_type,
        declared_risk=declared_risk,
        sensitive_domains=sensitive_domains,
        depends_on=deps,
        created_at=parse_iso8601(item.get("createdAt")),
        comments=comments,
        stage=stage,
    )


def build_gh_merge_args(
    repo: str,
    pr_number: int,
    *,
    merge_method: str = "rebase",
    expected_head_sha: str | None = None,
) -> list[str]:
    """Build exact `gh pr merge` arguments, atomically pinning `--match-head-commit` when SHA is provided."""
    args = ["pr", "merge", str(pr_number), "-R", repo, f"--{merge_method}", "--delete-branch"]
    if expected_head_sha:
        args.extend(["--match-head-commit", expected_head_sha])
    return args


def parse_gh_pr_json(
    repo: str,
    issue_number: int,
    item: dict[str, Any],
    *,
    commit_files_by_sha: dict[str, tuple[str, ...]] | None = None,
) -> GitHubPullRequest:
    """Convert a real `gh pr list/view --json` item into a populated `GitHubPullRequest`."""
    files_raw = item.get("files") or []
    changed_files = [str(f["path"]) for f in files_raw if isinstance(f, dict) and f.get("path")]

    commits_raw = item.get("commits") or []
    commits: list[CommitRecord] = []
    for c in commits_raw:
        if not isinstance(c, dict):
            continue
        sha = str(c.get("oid") or c.get("sha") or "")
        headline = str(c.get("messageHeadline") or "")
        body = str(c.get("messageBody") or "")
        full_msg = f"{headline}\n{body}".strip()
        role = extract_factory_role_from_message(full_msg)
        if commit_files_by_sha is not None and sha in commit_files_by_sha:
            c_files = commit_files_by_sha[sha]
        elif isinstance(c.get("files"), list):
            c_files = tuple(str(f["path"] if isinstance(f, dict) else f) for f in c["files"])
        else:
            c_files = tuple(changed_files)
        commits.append(CommitRecord(sha=sha, role=role, subject=headline, files=c_files))

    ci_passed = evaluate_status_check_rollup(item.get("statusCheckRollup"))
    diff_lines = int(item.get("additions") or 0) + int(item.get("deletions") or 0)

    return GitHubPullRequest(
        repo=repo,
        number=int(item["number"]),
        issue_number=issue_number,
        branch=str(item.get("headRefName") or ""),
        base_branch=str(item.get("baseRefName") or "main"),
        title=str(item.get("title") or ""),
        body=str(item.get("body") or ""),
        draft=bool(item.get("isDraft", False)),
        state=str(item.get("state") or "open").lower(),
        head_sha=str(item.get("headRefOid") or ""),
        changed_files=changed_files,
        diff_lines=diff_lines,
        ci_passed=ci_passed,
        commits=commits,
    )


@dataclass
class GitHubIssue:
    repo: str
    number: int
    title: str
    body: str = ""
    labels: list[str] = field(default_factory=list)
    state: str = "open"  # open | closed
    issue_type: str = ""
    declared_risk: str = "low"
    priority: int = 50
    sensitive_domains: list[str] = field(default_factory=list)
    depends_on: list[str] = field(default_factory=list)  # e.g. ["#12", "hailing#5"]
    created_at: float = field(default_factory=time.time)
    comments: list[dict[str, Any]] = field(default_factory=list)
    workflow: str = ""
    stage: str = ""
    touched_paths: list[str] = field(default_factory=list)


@dataclass
class GitHubPullRequest:
    repo: str
    number: int
    issue_number: int
    branch: str
    base_branch: str
    title: str
    body: str = ""
    draft: bool = True
    state: str = "open"  # open | merged | closed
    head_sha: str = ""
    changed_files: list[str] = field(default_factory=list)
    diff_lines: int = 0
    ci_passed: bool = False
    commits: list[CommitRecord] = field(default_factory=list)
    comments: list[dict[str, Any]] = field(default_factory=list)


class GitHubClient(Protocol):
    def list_open_issues(self, repo: str) -> list[GitHubIssue]: ...
    def get_issue(self, repo: str, number: int) -> GitHubIssue | None: ...
    def create_issue(
        self,
        repo: str,
        *,
        title: str,
        body: str,
        labels: list[str] | None = None,
        issue_type: str = "",
        declared_risk: str = "low",
        priority: int = 50,
        sensitive_domains: list[str] | None = None,
        depends_on: list[str] | None = None,
    ) -> GitHubIssue: ...
    def add_labels(self, repo: str, issue_number: int, labels: list[str]) -> None: ...
    def remove_labels(self, repo: str, issue_number: int, labels: list[str]) -> None: ...
    def comment_issue(self, repo: str, issue_number: int, body: str, author: str = "factory-bot") -> None: ...
    def close_issue(self, repo: str, issue_number: int, reason: str = "completed") -> None: ...
    def get_pr_for_issue(self, repo: str, issue_number: int) -> GitHubPullRequest | None: ...
    def create_or_update_pr(
        self,
        repo: str,
        *,
        issue_number: int,
        branch: str,
        base_branch: str,
        title: str,
        body: str,
        changed_files: list[str],
        diff_lines: int,
        commit: CommitRecord | None = None,
        draft: bool = False,
        ci_passed: bool = True,
    ) -> GitHubPullRequest: ...
    def merge_pr(
        self,
        repo: str,
        pr_number: int,
        merge_method: str = "rebase",
        expected_head_sha: str | None = None,
    ) -> bool: ...
    def create_release(self, repo: str, tag: str, notes: str) -> dict[str, Any]: ...


class InMemoryGitHubClient:
    """Thread-safe deterministic GitHub state implementation for tests and offline demos."""

    def __init__(self) -> None:
        self._lock = threading.RLock()
        self.issues: dict[tuple[str, int], GitHubIssue] = {}
        self.prs: dict[tuple[str, int], GitHubPullRequest] = {}
        self.releases: list[dict[str, Any]] = []
        self._issue_seq: dict[str, int] = {}
        self._pr_seq: dict[str, int] = {}
        self._sha_counter = 0

    def _next_sha(self, seed: str) -> str:
        self._sha_counter += 1
        return hashlib.sha1(f"{seed}:{self._sha_counter}".encode()).hexdigest()

    def list_open_issues(self, repo: str) -> list[GitHubIssue]:
        with self._lock:
            return sorted(
                [i for i in self.issues.values() if i.repo == repo and i.state == "open"],
                key=lambda x: (x.created_at, x.number),
            )

    def get_issue(self, repo: str, number: int) -> GitHubIssue | None:
        with self._lock:
            return self.issues.get((repo, number))

    def create_issue(
        self,
        repo: str,
        *,
        title: str,
        body: str,
        labels: list[str] | None = None,
        issue_type: str = "",
        declared_risk: str = "low",
        priority: int = 50,
        sensitive_domains: list[str] | None = None,
        depends_on: list[str] | None = None,
        created_at: float | None = None,
        touched_paths: list[str] | None = None,
    ) -> GitHubIssue:
        with self._lock:
            num = self._issue_seq.get(repo, 0) + 1
            self._issue_seq[repo] = num
            parsed_deps = list(depends_on or [])
            for m in DEPENDS_RE.finditer(body or ""):
                if m.group(1) not in parsed_deps:
                    parsed_deps.append(m.group(1))
            issue = GitHubIssue(
                repo=repo,
                number=num,
                title=title,
                body=body,
                labels=list(labels or []),
                issue_type=issue_type,
                declared_risk=declared_risk,
                priority=priority,
                sensitive_domains=list(sensitive_domains or []),
                depends_on=parsed_deps,
                created_at=time.time() if created_at is None else created_at,
                touched_paths=list(touched_paths or []),
            )
            self.issues[(repo, num)] = issue
            return issue

    def add_labels(self, repo: str, issue_number: int, labels: list[str]) -> None:
        with self._lock:
            issue = self.issues[(repo, issue_number)]
            for lbl in labels:
                if lbl not in issue.labels:
                    issue.labels.append(lbl)

    def remove_labels(self, repo: str, issue_number: int, labels: list[str]) -> None:
        with self._lock:
            issue = self.issues[(repo, issue_number)]
            issue.labels = [l for l in issue.labels if l not in set(labels)]

    def comment_issue(self, repo: str, issue_number: int, body: str, author: str = "factory-bot") -> None:
        with self._lock:
            issue = self.issues[(repo, issue_number)]
            issue.comments.append({"author": author, "body": body, "created_at": time.time()})

    def close_issue(self, repo: str, issue_number: int, reason: str = "completed") -> None:
        with self._lock:
            issue = self.issues[(repo, issue_number)]
            issue.state = "closed"
            issue.comments.append({"author": "factory-system", "body": f"Closed ({reason})", "created_at": time.time()})

    def get_pr_for_issue(self, repo: str, issue_number: int) -> GitHubPullRequest | None:
        with self._lock:
            for pr in self.prs.values():
                if pr.repo == repo and pr.issue_number == issue_number and pr.state != "closed":
                    return pr
            return None

    def create_or_update_pr(
        self,
        repo: str,
        *,
        issue_number: int,
        branch: str,
        base_branch: str,
        title: str,
        body: str,
        changed_files: list[str],
        diff_lines: int,
        commit: CommitRecord | None = None,
        draft: bool = False,
        ci_passed: bool = True,
    ) -> GitHubPullRequest:
        with self._lock:
            existing = self.get_pr_for_issue(repo, issue_number)
            new_sha = commit.sha if (commit and commit.sha) else self._next_sha(f"{repo}:{issue_number}:{branch}")
            if existing:
                existing.head_sha = new_sha
                existing.draft = draft
                existing.ci_passed = ci_passed
                for f in changed_files:
                    if f not in existing.changed_files:
                        existing.changed_files.append(f)
                existing.diff_lines += diff_lines
                if commit:
                    c = CommitRecord(sha=new_sha, role=commit.role, subject=commit.subject, files=commit.files)
                    existing.commits.append(c)
                return existing

            pr_num = self._pr_seq.get(repo, 0) + 1
            self._pr_seq[repo] = pr_num
            commits = []
            if commit:
                commits.append(CommitRecord(sha=new_sha, role=commit.role, subject=commit.subject, files=commit.files))
            pr = GitHubPullRequest(
                repo=repo,
                number=pr_num,
                issue_number=issue_number,
                branch=branch,
                base_branch=base_branch,
                title=title,
                body=body,
                draft=draft,
                state="open",
                head_sha=new_sha,
                changed_files=list(changed_files),
                diff_lines=diff_lines,
                ci_passed=ci_passed,
                commits=commits,
            )
            self.prs[(repo, pr_num)] = pr
            return pr

    def push_commit_to_pr(
        self, repo: str, pr_number: int, *, role: str, subject: str, files: list[str], diff_lines: int = 10
    ) -> GitHubPullRequest:
        with self._lock:
            pr = self.prs[(repo, pr_number)]
            sha = self._next_sha(f"{repo}:pr:{pr_number}:{subject}")
            pr.head_sha = sha
            for f in files:
                if f not in pr.changed_files:
                    pr.changed_files.append(f)
            pr.diff_lines += diff_lines
            pr.commits.append(CommitRecord(sha=sha, role=role, subject=subject, files=tuple(files)))
            return pr

    def merge_pr(
        self,
        repo: str,
        pr_number: int,
        merge_method: str = "rebase",
        expected_head_sha: str | None = None,
    ) -> bool:
        with self._lock:
            pr = self.prs.get((repo, pr_number))
            if not pr or pr.state != "open":
                return False
            if expected_head_sha and pr.head_sha != expected_head_sha:
                # Mirrors GitHub `--match-head-commit`: reject merge if a new commit arrived!
                return False
            pr.state = "merged"
            pr.comments.append({"author": "factory-release", "body": f"Merged via {merge_method}", "created_at": time.time()})
            return True

    def create_release(self, repo: str, tag: str, notes: str) -> dict[str, Any]:
        with self._lock:
            rel = {"repo": repo, "tag": tag, "notes": notes, "created_at": time.time()}
            self.releases.append(rel)
            return rel


class GhCliGitHubClient:
    """Real GitHub CLI (`gh`) adapter for live GitHub repositories."""

    PR_JSON_FIELDS = (
        "number,headRefName,baseRefName,title,body,isDraft,state,"
        "headRefOid,additions,deletions,files,commits,statusCheckRollup"
    )

    def _run_gh(self, args: list[str]) -> str:
        proc = subprocess.run(["gh", *args], check=True, capture_output=True, text=True)
        return proc.stdout

    def list_open_issues(self, repo: str) -> list[GitHubIssue]:
        raw = self._run_gh(
            [
                "issue",
                "list",
                "-R",
                repo,
                "--state",
                "open",
                "--json",
                "number,title,body,labels,state,createdAt",
                "--limit",
                "100",
            ]
        )
        items = json.loads(raw or "[]")
        return [parse_gh_issue_json(repo, item) for item in items]

    def get_issue(self, repo: str, number: int) -> GitHubIssue | None:
        raw = self._run_gh(
            [
                "issue",
                "view",
                str(number),
                "-R",
                repo,
                "--json",
                "number,title,body,labels,state,createdAt,comments",
            ]
        )
        item = json.loads(raw)
        return parse_gh_issue_json(repo, item)

    def create_issue(
        self,
        repo: str,
        *,
        title: str,
        body: str,
        labels: list[str] | None = None,
        issue_type: str = "",
        declared_risk: str = "low",
        priority: int = 50,
        sensitive_domains: list[str] | None = None,
        depends_on: list[str] | None = None,
    ) -> GitHubIssue:
        all_labels = list(labels or [])
        if issue_type and f"type:{issue_type}" not in all_labels:
            all_labels.append(f"type:{issue_type}")
        if declared_risk and f"risk:{declared_risk}" not in all_labels:
            all_labels.append(f"risk:{declared_risk}")
        for dom in (sensitive_domains or []):
            if f"domain:{dom}" not in all_labels:
                all_labels.append(f"domain:{dom}")
        args = ["issue", "create", "-R", repo, "--title", title, "--body", body]
        for lbl in all_labels:
            args.extend(["--label", lbl])
        out = self._run_gh(args).strip()
        num = int(out.rstrip("/").split("/")[-1])
        return self.get_issue(repo, num) or GitHubIssue(
            repo=repo, number=num, title=title, body=body, labels=all_labels
        )

    def add_labels(self, repo: str, issue_number: int, labels: list[str]) -> None:
        if labels:
            self._run_gh(["issue", "edit", str(issue_number), "-R", repo, "--add-label", ",".join(labels)])

    def remove_labels(self, repo: str, issue_number: int, labels: list[str]) -> None:
        if labels:
            self._run_gh(["issue", "edit", str(issue_number), "-R", repo, "--remove-label", ",".join(labels)])

    def comment_issue(self, repo: str, issue_number: int, body: str, author: str = "factory-bot") -> None:
        self._run_gh(["issue", "comment", str(issue_number), "-R", repo, "--body", body])

    def close_issue(self, repo: str, issue_number: int, reason: str = "completed") -> None:
        self._run_gh(["issue", "close", str(issue_number), "-R", repo, "--reason", reason])

    def _fetch_commit_files(self, repo: str, sha: str) -> tuple[str, ...]:
        raw = self._run_gh(["api", f"repos/{repo}/commits/{sha}", "--jq", "[.files[].filename]"])
        files = json.loads(raw or "[]")
        return tuple(str(f) for f in files)

    def get_pr_for_issue(self, repo: str, issue_number: int) -> GitHubPullRequest | None:
        raw = self._run_gh(
            [
                "pr",
                "list",
                "-R",
                repo,
                "--state",
                "all",
                "--search",
                f"#{issue_number} in:body",
                "--json",
                self.PR_JSON_FIELDS,
            ]
        )
        items = json.loads(raw or "[]")
        # Prefer open or merged PR over closed-unmerged PRs
        candidates = [it for it in items if str(it.get("state") or "").upper() != "CLOSED"]
        if not candidates:
            return None
        it = candidates[0]
        commit_files: dict[str, tuple[str, ...]] = {}
        for c in (it.get("commits") or []):
            sha = str(c.get("oid") or "")
            if sha:
                commit_files[sha] = self._fetch_commit_files(repo, sha)
        return parse_gh_pr_json(repo, issue_number, it, commit_files_by_sha=commit_files)

    def create_or_update_pr(
        self,
        repo: str,
        *,
        issue_number: int,
        branch: str,
        base_branch: str,
        title: str,
        body: str,
        changed_files: list[str],
        diff_lines: int,
        commit: CommitRecord | None = None,
        draft: bool = False,
        ci_passed: bool = True,
    ) -> GitHubPullRequest:
        existing = self.get_pr_for_issue(repo, issue_number)
        if existing:
            if existing.draft and not draft:
                self._run_gh(["pr", "ready", str(existing.number), "-R", repo])
            refreshed = self.get_pr_for_issue(repo, issue_number)
            return refreshed or existing
        args = ["pr", "create", "-R", repo, "--head", branch, "--base", base_branch, "--title", title, "--body", body]
        if draft:
            args.append("--draft")
        self._run_gh(args)
        pr = self.get_pr_for_issue(repo, issue_number)
        if pr is None:
            raise RuntimeError(f"Failed to retrieve created PR for {repo}#{issue_number}")
        return pr

    def merge_pr(
        self,
        repo: str,
        pr_number: int,
        merge_method: str = "rebase",
        expected_head_sha: str | None = None,
    ) -> bool:
        args = build_gh_merge_args(
            repo,
            pr_number,
            merge_method=merge_method,
            expected_head_sha=expected_head_sha,
        )
        try:
            self._run_gh(args)
            return True
        except subprocess.CalledProcessError:
            return False

    def create_release(self, repo: str, tag: str, notes: str) -> dict[str, Any]:
        self._run_gh(["release", "create", tag, "-R", repo, "--notes", notes])
        return {"repo": repo, "tag": tag, "notes": notes}
