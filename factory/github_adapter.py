"""GitHub state adapter for CarbeTech Factory.

GitHub remains the authoritative source of truth for issues, pull requests,
labels, CI status, and task lifecycle. Provides:
  - `GhCliGitHubClient`: real GitHub CLI (`gh`) implementation
  - `InMemoryGitHubClient`: deterministic in-memory implementation for tests and E2E demo
"""
from __future__ import annotations

from dataclasses import dataclass, field
import hashlib
import json
import re
import subprocess
import time
from typing import Any, Protocol

from factory.guard import CommitRecord


DEPENDS_RE = re.compile(r"depends[-_ ]on:\s*([a-z0-9-]+#\d+|#\d+)", re.I)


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
    def merge_pr(self, repo: str, pr_number: int, merge_method: str = "rebase") -> bool: ...
    def create_release(self, repo: str, tag: str, notes: str) -> dict[str, Any]: ...


class InMemoryGitHubClient:
    """Deterministic GitHub state implementation for tests and offline demos."""

    def __init__(self) -> None:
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
        return sorted(
            [i for i in self.issues.values() if i.repo == repo and i.state == "open"],
            key=lambda x: (x.created_at, x.number),
        )

    def get_issue(self, repo: str, number: int) -> GitHubIssue | None:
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
        issue = self.issues[(repo, issue_number)]
        for lbl in labels:
            if lbl not in issue.labels:
                issue.labels.append(lbl)

    def remove_labels(self, repo: str, issue_number: int, labels: list[str]) -> None:
        issue = self.issues[(repo, issue_number)]
        issue.labels = [l for l in issue.labels if l not in set(labels)]

    def comment_issue(self, repo: str, issue_number: int, body: str, author: str = "factory-bot") -> None:
        issue = self.issues[(repo, issue_number)]
        issue.comments.append({"author": author, "body": body, "created_at": time.time()})

    def close_issue(self, repo: str, issue_number: int, reason: str = "completed") -> None:
        issue = self.issues[(repo, issue_number)]
        issue.state = "closed"
        issue.comments.append({"author": "factory-system", "body": f"Closed ({reason})", "created_at": time.time()})

    def get_pr_for_issue(self, repo: str, issue_number: int) -> GitHubPullRequest | None:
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
        pr = self.prs[(repo, pr_number)]
        sha = self._next_sha(f"{repo}:pr:{pr_number}:{subject}")
        pr.head_sha = sha
        for f in files:
            if f not in pr.changed_files:
                pr.changed_files.append(f)
        pr.diff_lines += diff_lines
        pr.commits.append(CommitRecord(sha=sha, role=role, subject=subject, files=tuple(files)))
        return pr

    def merge_pr(self, repo: str, pr_number: int, merge_method: str = "rebase") -> bool:
        pr = self.prs.get((repo, pr_number))
        if not pr or pr.state != "open":
            return False
        pr.state = "merged"
        pr.comments.append({"author": "factory-release", "body": f"Merged via {merge_method}", "created_at": time.time()})
        return True

    def create_release(self, repo: str, tag: str, notes: str) -> dict[str, Any]:
        rel = {"repo": repo, "tag": tag, "notes": notes, "created_at": time.time()}
        self.releases.append(rel)
        return rel


class GhCliGitHubClient:
    """Real GitHub CLI (`gh`) adapter for live GitHub repositories."""

    def _run_gh(self, args: list[str]) -> str:
        proc = subprocess.run(["gh", *args], check=True, capture_output=True, text=True)
        return proc.stdout

    def list_open_issues(self, repo: str) -> list[GitHubIssue]:
        raw = self._run_gh(
            ["issue", "list", "-R", repo, "--state", "open", "--json", "number,title,body,labels,createdAt", "--limit", "100"]
        )
        items = json.loads(raw or "[]")
        issues: list[GitHubIssue] = []
        for item in items:
            labels = [l["name"] for l in (item.get("labels") or [])]
            body = item.get("body") or ""
            deps = [m.group(1) for m in DEPENDS_RE.finditer(body)]
            issues.append(
                GitHubIssue(
                    repo=repo,
                    number=int(item["number"]),
                    title=item["title"],
                    body=body,
                    labels=labels,
                    depends_on=deps,
                )
            )
        return issues

    def get_issue(self, repo: str, number: int) -> GitHubIssue | None:
        raw = self._run_gh(
            ["issue", "view", str(number), "-R", repo, "--json", "number,title,body,labels,state"]
        )
        item = json.loads(raw)
        return GitHubIssue(
            repo=repo,
            number=int(item["number"]),
            title=item["title"],
            body=item.get("body") or "",
            labels=[l["name"] for l in (item.get("labels") or [])],
            state=str(item.get("state", "OPEN")).lower(),
        )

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
        args = ["issue", "create", "-R", repo, "--title", title, "--body", body]
        for lbl in (labels or []):
            args.extend(["--label", lbl])
        out = self._run_gh(args).strip()
        num = int(out.rstrip("/").split("/")[-1])
        return GitHubIssue(repo=repo, number=num, title=title, body=body, labels=list(labels or []))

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

    def get_pr_for_issue(self, repo: str, issue_number: int) -> GitHubPullRequest | None:
        raw = self._run_gh(
            [
                "pr",
                "list",
                "-R",
                repo,
                "--search",
                f"#{issue_number} in:body",
                "--json",
                "number,headRefName,baseRefName,title,body,isDraft,state,headRefOid,additions,deletions",
            ]
        )
        items = json.loads(raw or "[]")
        if not items:
            return None
        it = items[0]
        return GitHubPullRequest(
            repo=repo,
            number=int(it["number"]),
            issue_number=issue_number,
            branch=it["headRefName"],
            base_branch=it["baseRefName"],
            title=it["title"],
            body=it.get("body") or "",
            draft=bool(it.get("isDraft", False)),
            state=str(it.get("state", "OPEN")).lower(),
            head_sha=it.get("headRefOid") or "",
            diff_lines=int(it.get("additions", 0)) + int(it.get("deletions", 0)),
        )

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
            return existing
        args = ["pr", "create", "-R", repo, "--head", branch, "--base", base_branch, "--title", title, "--body", body]
        if draft:
            args.append("--draft")
        self._run_gh(args)
        pr = self.get_pr_for_issue(repo, issue_number)
        assert pr is not None
        return pr

    def merge_pr(self, repo: str, pr_number: int, merge_method: str = "rebase") -> bool:
        self._run_gh(["pr", "merge", str(pr_number), "-R", repo, f"--{merge_method}", "--delete-branch"])
        return True

    def create_release(self, repo: str, tag: str, notes: str) -> dict[str, Any]:
        self._run_gh(["release", "create", tag, "-R", repo, "--notes", notes])
        return {"repo": repo, "tag": tag, "notes": notes}
