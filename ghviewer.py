#!/usr/bin/env python3
"""ghviewer — a wxPython GUI for browsing and managing GitHub issues & PRs.

Requires the `gh` CLI (https://cli.github.com/) and wxPython.
"""

from __future__ import annotations

from concurrent.futures import ThreadPoolExecutor, TimeoutError as FutureTimeout
import argparse
import contextlib
import os
import re
import subprocess
import tempfile
import sys
import threading
import unicodedata
import webbrowser
from dataclasses import dataclass, replace as dataclass_replace
from types import SimpleNamespace
from typing import Callable, Optional
from urllib.parse import quote, unquote, urlsplit

import wx

import updater
from version import __version__ as APP_VERSION
from pinned_repos import (
    add_pinned, hide_repo, load_hidden, load_pinned, remove_pinned, unhide_repos,
)
import announce
import bugreport
import gh_data
import alertview
import codeview
import compareview
import commands
import diffview
import discussionview
import insightview
import gistview
import peopleview
import milestoneview
import across
import permissions
import settings
import search_help
import speech
from favorites import FavoriteEntry, load_favorites, save_favorites, is_favorite, toggle_favorite
from saved_searches import (
    KIND_ISSUES, KIND_REPOS, SavedSearch, add_saved_search, load_saved_searches,
    remove_saved_search,
)

from checklist import Checklist, change_said
from columns import ColumnSet, LayoutEditor, cell_text, names_cell, row_text
from gh_columns import ACROSS_SETS
from gh_columns import (
    COLUMN_SETS, ACTIVITY_SET, ARTIFACT_SET, ASSET_SET, BRANCH_SET, CHANGED_FILE_SET, COMMIT_SET,
    FAVORITES_SET,
    ISSUE_SET, JOB_SET, LABEL_SET, MY_WORK_SET, NOTIFICATION_SET, ORG_SET,
    PAGEFILE_SET, PAGES_SET, RELEASE_SET, REPO_FILE_SET, REPO_SET, SEARCH_ITEM_SET, TAG_SET,
    SECURITY_SET, WORKFLOW_RUN_SET, WORKFLOW_SET, DISCUSSION_SET, MILESTONE_SET,
    INSIGHT_SET, GIST_SET, PEOPLE_SET,
)
from gh_data import (
    ACTIVITY_MAX,
    ActivityEvent,
    Notification,
    RepoEntry,
    RepoFile,
    ALERT_DEPENDABOT,
    ALERT_KIND_LABELS,
    ALERT_KINDS,
    SecurityAlert,
    fetch_security_alerts,
    Discussion,
    add_discussion_comment,
    fetch_discussion,
    fetch_discussion_comments,
    fetch_discussions,
    Milestone,
    fetch_milestones,
    InsightRow,
    fetch_insights,
    Gist,
    count_gists,
    fetch_gist,
    fetch_gists,
    Person,
    count_followers,
    count_following,
    fetch_people,
    fetch_person,
    fetch_repo_forks,
    fetch_user_repos,
    fetch_user_starred,
    follow_user,
    unfollow_user,
    ALL_BRANCHES,
    ALL_BRANCHES_PER_BRANCH_MAX,
    GhError,
    Item,
    SORT_ORDERS,
    Artifact,
    Branch,
    ChangedFile,
    Commit,
    MAX_CHANGED_FILES,
    Label,
    PagesBuild,
    PagesFile,
    PagesSite,
    Release,
    ReleaseAsset,
    Tag,
    Workflow,
    WorkflowRun,
    ComparePull,
    CompareResult,
    DispatchSpec,
    WorkflowInput,
    add_comment,
    close_item,
    IssueCreatedUnreadable,
    MERGE_METHODS,
    allowed_merge_methods,
    fetch_pr_checks,
    merge_pr,
    request_reviewers,
    review_pr,
    set_item_milestone,
    create_milestone,
    create_label_in,
    create_project,
    can_change_items,
    change_item_labels,
    change_item_assignees,
    fetch_item_now,
    edit_item,
    fetch_assignable_users,
    fetch_label_names,
    fetch_item_projects,
    add_to_project,
    remove_from_project,
    ItemFilter,
    resolve_issue_repo,
    set_pr_ready,
    update_pr_branch,
    WorkflowJob,
    cancel_workflow_run,
    fetch_failed_log,
    fetch_job_annotations,
    fetch_job_log,
    fetch_run_jobs,
    fetch_workflow_run,
    rerun_workflow_run,
    SEARCH_MAX,
    fetch_my_work,
    search_issues,
    search_repos,
    MissingScope,
    WATCH_ALL,
    WATCH_IGNORE,
    WATCH_PARTICIPATING,
    get_watch_level,
    repo_admin,
    delete_repo,
    set_archived,
    list_accounts,
    set_watch_level,
    switch_account,
    create_issue,
    create_pull_request,
    is_branch,
    create_label,
    detect_repo,
    delete_label,
    delete_workflow_run,
    dispatch_workflow,
    download_artifact,
    download_release_asset,
    fetch_branches,
    fetch_branch_names,
    fetch_dispatch_spec,
    fetch_run_artifacts,
    fetch_branch_counts,
    fetch_compare,
    fetch_all_branch_commits,
    fetch_commits,
    fetch_commit_detail,
    fetch_commit_diff,
    fetch_commit_files,
    fetch_pr_diff,
    fetch_pr_files,
    fetch_pr_head_sha,
    fetch_pr_review_comments,
    add_review_comment,
    comments_by_path,
    fetch_blame,
    fetch_blob_text,
    fetch_readme_path,
    fetch_commit_file,
    fetch_default_branch,
    fetch_file_history,
    fetch_ref_names,
    fetch_repo_folder,
    file_diff,
    fetch_issues,
    fetch_item_by_number,
    fetch_labels,
    fetch_pages_builds,
    fetch_pages_files,
    fetch_pages_site,
    fetch_prs,
    fetch_release_assets,
    fetch_releases,
    fetch_tags,
    total_downloads,
    fetch_workflow_runs,
    fetch_workflows,
    fetch_activity,
    fetch_notifications,
    count_unread_notifications,
    mark_all_notifications_read,
    mark_notification_done,
    mark_notification_read,
    release_page,
    unsubscribe_notification,
    list_repos,
    count_starred_repos,
    count_watched_repos,
    fetch_starred_repos,
    fetch_watched_repos,
    fetch_org_repos,
    fetch_orgs,
    fetch_shared_repos,
    OrgEntry,
    RepoListing,
    open_in_browser,
    known_parent,
    parent_repo,
    reopen_item,
    sort_items,
)


# ── Helpers ───────────────────────────────────────────────────────────


def _parse_repo_spec(value: str) -> str | None:
    """Parse a GitHub repo URL or OWNER/NAME into normalized OWNER/NAME.

    Accepts:
      - https://github.com/owner/name
      - https://github.com/owner/name.git
      - git@github.com:owner/name.git
      - owner/name
    Returns None if the input can't be parsed.
    """
    v = value.strip()
    if not v:
        return None
    # SSH form: git@github.com:owner/name.git
    if v.startswith("git@github.com:"):
        v = v[len("git@github.com:"):]
    # HTTPS form: strip scheme + host
    elif "github.com/" in v:
        v = v.split("github.com/", 1)[1]
    # Strip trailing .git
    if v.endswith(".git"):
        v = v[:-4]
    # Strip trailing slash or extra path (e.g. /issues, /pull/123)
    v = v.split("/", 2)
    if len(v) < 2 or not v[0] or not v[1]:
        return None
    owner, name = v[0], v[1].split("?", 1)[0].split("#", 1)[0]
    if not owner or not name:
        return None
    return f"{owner}/{name}"


@dataclass
class GitHubTarget:
    """Where a GitHub address points, in GHManage's terms.

    ``kind`` is one of:
      repo     the repository itself
      inside   a page in the repository GHManage has no view for (a file,
               the wiki); it opens the repository
      item     an issue or pull request; ``ref`` is its number
      discussion  a discussion; ``ref`` is its number
      milestone   a milestone; ``ref`` is its number
      commit   a commit; ``ref`` is its SHA (possibly abbreviated)
      release  a release; ``ref`` is its tag
      run      a workflow run; ``ref`` is its id
      branch   a branch; ``ref`` is its name
      view     one of the repo's lists; ``ref`` is the view mode
      user     a person or organisation, not a repository; ``repo`` is empty
    """

    repo: str
    kind: str = "repo"
    ref: str = ""


# Repo sub-pages that map onto a whole view rather than one thing in it.
_URL_VIEWS = {
    "issues": "issues",
    "pulls": "issues",
    "branches": "branches",
    "commits": "commits",
    "tags": "tags",
    "releases": "releases",
    "actions": "workflow",
    "labels": "labels",
    "discussions": "discussions",
    "milestones": "milestones",
}

# github.com pages that are not OWNER/NAME, though they look like it.
_SITE_PAGES = {
    "about", "account", "advisories", "apps", "codespaces", "collections",
    "copilot", "dashboard", "enterprise", "enterprises", "explore", "features",
    "login", "logout", "marketplace", "new", "notifications", "organizations",
    "pricing", "pulls", "issues", "search", "security", "settings", "signup",
    "sponsors", "stars", "topics", "trending",
}

_GITHUB_HOSTS = ("github.com", "www.github.com")
# Underscores appear in Enterprise Managed User logins (name_shortcode).
_OWNER_RE = re.compile(r"^[A-Za-z0-9](?:[A-Za-z0-9_-]{0,38})$")
_NAME_RE = re.compile(r"^[A-Za-z0-9._-]+$")
_SHA_RE = re.compile(r"^[0-9a-fA-F]{4,40}$")
# Pasted from email, chat or Markdown, an address arrives wrapped or followed
# by punctuation that is not part of it.
_WRAPPERS = "<>()[]{}\"'`"
_TRAILING = ".,;:!?"


def _clean_address(value: str) -> str:
    # Zero-width and other invisible format characters come along with
    # text copied out of rich editors and web pages.
    v = "".join(ch for ch in value if unicodedata.category(ch) != "Cf").strip()
    for _ in range(3):
        v = v.strip(_WRAPPERS).rstrip(_TRAILING).strip()
    return v


_URL_IN_TEXT = re.compile(
    r"https?://(?:(?:www\.)?github\.com|patch-diff\.githubusercontent\.com)/[^\s<>\"'`]+",
    re.IGNORECASE)


def first_github_url(text: str) -> str:
    """The first github.com address in ``text`` that GHManage can open, or ""."""
    for match in _URL_IN_TEXT.finditer(text[:10000]):
        url = _clean_address(match.group(0))
        if parse_github_url(url):
            return url
    return ""


def parse_github_url(value: str) -> GitHubTarget | None:
    """Work out what a github.com address, or OWNER/NAME, points at.

    Addresses on other hosts (GitHub Enterprise, gists, raw files, the API)
    are not read: GHManage works with github.com through gh.
    """
    v = _clean_address(value)
    if not v:
        return None
    if v.lower().startswith("git@github.com:"):
        repo = _parse_repo_spec(v)
        return GitHubTarget(repo) if repo else None
    raw = re.match(r"(?:https?://)?patch-diff\.githubusercontent\.com/raw/"
                   r"([^/]+)/([^/]+)/pull/(\d+)\.(?:diff|patch)$", v, re.I)
    if raw:
        # Where github.com's …/pull/12.diff redirects; the browser shows this.
        return GitHubTarget(f"{raw.group(1)}/{raw.group(2)}", "item", raw.group(3))
    if "://" in v or v.lower().startswith(("github.com/", "www.github.com/")):
        if "://" not in v:
            v = "https://" + v
        parts_url = urlsplit(v)
        if parts_url.scheme.lower() not in ("http", "https"):
            return None
        if (parts_url.hostname or "").lower() not in _GITHUB_HOSTS:
            return None
        is_url = True
        path = parts_url.path
    elif "@" in v or ":" in v:
        return None
    else:
        is_url = False
        path = v.split("#", 1)[0].split("?", 1)[0]
    parts = [unquote(p) for p in path.split("/") if p]
    if not parts:
        return None
    if is_url and parts[0].lower() in ("orgs", "users") and len(parts) > 1:
        return GitHubTarget("", "user", parts[1])
    if is_url and parts[0].lower() in _SITE_PAGES:
        return None
    if len(parts) == 1:
        # github.com/someone is a profile. A bare word is not an address.
        if is_url and _OWNER_RE.match(parts[0]):
            return GitHubTarget("", "user", parts[0])
        return None
    owner, name = parts[0], parts[1]
    if name.endswith(".git"):
        name = name[:-4]
    if not _OWNER_RE.match(owner) or not _NAME_RE.match(name) or name in (".", ".."):
        return None
    repo = f"{owner}/{name}"
    rest = parts[2:]
    if not rest:
        return GitHubTarget(repo)
    section = rest[0]
    arg = rest[1] if len(rest) > 1 else ""
    if section in ("issues", "pull") and arg.isdigit():
        return GitHubTarget(repo, "item", arg)
    if section == "pull" and re.fullmatch(r"\d+\.(diff|patch)", arg):
        return GitHubTarget(repo, "item", arg.split(".")[0])
    if section == "discussions" and arg.isdigit():
        return GitHubTarget(repo, "discussion", arg)
    if section == "milestone" and arg.isdigit():
        return GitHubTarget(repo, "milestone", arg)
    if section == "commit" and arg:
        sha = arg
        for suffix in (".patch", ".diff"):
            if sha.endswith(suffix):
                sha = sha[: -len(suffix)]
        if _SHA_RE.match(sha):
            return GitHubTarget(repo, "commit", sha)
        return GitHubTarget(repo, "inside")
    if section == "releases" and arg == "tag" and len(rest) > 2:
        return GitHubTarget(repo, "release", "/".join(rest[2:]))
    if section == "actions" and arg == "runs" and len(rest) > 2 and rest[2].isdigit():
        return GitHubTarget(repo, "run", rest[2])
    if section == "actions" and arg == "workflows":
        return GitHubTarget(repo, "view", "workflows")
    if section == "compare" and arg:
        # Branch names can hold slashes, so everything after "compare" is the refs.
        ref = "/".join(rest[1:])
        for suffix in (".patch", ".diff"):
            if ref.endswith(suffix):
                ref = ref[: -len(suffix)]
        return GitHubTarget(repo, "compare", ref)
    if section in ("tree", "commits") and len(rest) == 2:
        # tree/<name> is a branch, and commits/<name> its history. With more
        # after it, it is a folder, and where a branch name ends and the path
        # begins can't be told apart.
        return GitHubTarget(repo, "branch", arg)
    if section in _URL_VIEWS and len(rest) == 1:
        return GitHubTarget(repo, "view", _URL_VIEWS[section])
    return GitHubTarget(repo, "inside")


# How long Branches waits for the ahead and behind counts once its rows are in,
# in seconds, before showing them without and filling the counts in after.
BRANCH_COUNT_WAIT = 3
BRANCH_COUNT_POOL = ThreadPoolExecutor(max_workers=2, thread_name_prefix="branch-counts")


def read_branch_counts(repo: str, limit: int) -> tuple[str, dict]:
    """(default branch, each branch's counts). Nothing if GitHub won't say: the
    list is still right without them."""
    try:
        default = fetch_default_branch(repo)
        return default, fetch_branch_counts(repo, default, limit) if default else {}
    except Exception:  # noqa: BLE001 — never costs the list its rows
        return "", {}


def apply_branch_counts(branches: list, default: str, counts: dict) -> None:
    """Each branch's counts, but the default branch's: it is what they count from."""
    for b in branches:
        if b.name != default and b.name in counts:
            b.ahead, b.behind = counts[b.name]
            b.compared_with = default


def compare_choice_problem(base: str, head: str) -> str:
    """What is wrong with comparing these two, or "" if nothing."""
    if not base:
        return "Choose or type the base to compare from."
    if not head:
        return "Choose or type the head to compare to."
    if base == head:
        return f"The base and the head are both {base}. Choose two different ones."
    return ""


def compare_refs(ref: str) -> tuple[str, str]:
    """(base, head) of a compare address's ``main...feature``. With only one
    named it is the head, compared with the default branch, as on GitHub."""
    for dots in ("...", ".."):
        if dots in ref:
            base, _, head = ref.partition(dots)
            return base, head
    return "", ref


# ── Workflow run reports ────────────────────────────────────────────────

# Lines of each failed step's log in the "what failed" report: enough to
# hold the error and what led to it, short enough to read.
FAILED_TAIL_LINES = 40
# A job log longer than this keeps only its end, where failures are.
JOB_LOG_MAX_LINES = 20000


# gh labels every line this way when it can't tell the steps of a log apart,
# which happens on some repositories; the whole job's log then comes back.
UNKNOWN_STEP = "UNKNOWN STEP"

FAILED_CONCLUSIONS = ("failure", "timed_out", "startup_failure")


def format_failure_report(run, jobs: list, annotations: dict, failed_log: list) -> str:
    """What failed in ``run``, as text to read top to bottom.

    ``annotations`` maps job id to that job's annotations; ``failed_log`` is
    fetch_failed_log's (job, step, lines).
    """
    failed = [j for j in jobs if j.conclusion in FAILED_CONCLUSIONS]
    cancelled = [j for j in jobs if j.conclusion == "cancelled"]
    head = f"Run #{run.run_number} {run.name} on {run.branch} — {run.conclusion or run.status}"
    lines = [head]
    if not jobs:
        lines.append("It failed before any job started: a problem in the workflow file, or "
                     "it is waiting for someone to approve it. The run's page on GitHub says which.")
        return "\n".join(lines)
    if not failed and not cancelled:
        lines.append("No job failed.")
        return "\n".join(lines)
    if failed:
        lines.append(f"{len(failed)} of {len(jobs)} jobs failed: {', '.join(j.name for j in failed)}.")
    if cancelled:
        names = ", ".join(j.name for j in cancelled[:10])
        more = f" and {len(cancelled) - 10} more" if len(cancelled) > 10 else ""
        lines.append(f"{len(cancelled)} cancelled, often because another job failed first: "
                     f"{names}{more}.")
    for job in failed:
        lines.append("")
        lines.append("─" * 60)
        steps = job.failed_steps
        where = f" at step \"{steps[0].name}\"" if steps else ""
        took = f" after {job.duration}" if job.duration else ""
        lines.append(f"Job {job.name} — {job.conclusion}{where}{took}")
        lines.append("─" * 60)
        flagged = [a for a in annotations.get(job.id, []) if a.level == "failure"]
        if flagged:
            lines.append("")
            lines.append("What GitHub flagged:")
            for a in flagged:
                # An annotation on ".github" points into the raw log, not a
                # file; its line number means nothing here.
                place = f"{a.path} line {a.line}: " if a.path and a.path != ".github" and a.line else ""
                title = f"{a.title}: " if a.title else ""
                lines.append(f"  {place}{title}{a.message}")
        for log_job, step, step_lines in failed_log:
            if log_job != job.name:
                continue
            kept = [ln for ln in step_lines if ln.strip()]
            tail = kept[-FAILED_TAIL_LINES:]
            if step == UNKNOWN_STEP:
                name = f"the job's log (it failed at \"{steps[0].name}\")" if steps else "the job's log"
            else:
                name = f"\"{step}\""
            lines.append("")
            lines.append(f"Last {len(tail)} lines of {name}:" if len(tail) < len(kept)
                         else f"Log of {name}:")
            lines.extend(f"  {ln}" for ln in tail)
    return "\n".join(lines)


def format_job_log(job, log: list) -> tuple[str, int]:
    """A job's log as text, and the line its first error is on (or 0).

    A line number rather than a character offset: text controls count in
    UTF-16 units, so an emoji earlier in the log would put an offset off.
    """
    lines = [f"Log of job {job.name} — {job.conclusion or job.status}"]
    body: list[str] = []
    for _job, step, step_lines in log:
        if step != UNKNOWN_STEP:
            body.append("")
            body.append(f"── Step: {step} ──")
        body.extend(step_lines)
    if len(body) > JOB_LOG_MAX_LINES:
        dropped = len(body) - JOB_LOG_MAX_LINES
        body = body[dropped:]
        lines.append(f"(The first {dropped:,} lines are left out; this is the end of the log.)")
    lines.extend(body)
    first_error = next((i for i, ln in enumerate(lines) if ln.startswith("ERROR: ")), 0)
    return "\n".join(lines), first_error


# ── Copy ────────────────────────────────────────────────────────────────


def clone_url(repo: str, kind: str = "https") -> str:
    """The address ``git clone`` takes for OWNER/NAME, over HTTPS or SSH."""
    if kind == "ssh":
        return f"git@github.com:{repo}.git"
    return f"https://github.com/{repo}.git"


@dataclass
class CopyValues:
    """What the Copy commands put on the clipboard for one item.

    ``ident`` is the short thing you would type to find the item again — an
    issue number, a SHA, a tag, a branch name — and ``ident_noun`` says which,
    for the status bar. ``text`` is the visible part of the Markdown link.
    """

    link: str = ""
    title: str = ""
    ident: str = ""
    ident_noun: str = "Name"
    text: str = ""

    @property
    def spoken_noun(self) -> str:
        """The noun as the status bar says it: lower case, acronyms kept,
        so a screen reader says "S H A" and not "shah"."""
        return " ".join(w if w.isupper() else w.lower() for w in self.ident_noun.split())

    @property
    def markdown(self) -> str:
        """``[#12 Fix the thing](https://…)``, or "" when there is no link."""
        if not self.link:
            return ""
        label = (self.text or self.title or self.ident or self.link)
        # Brackets and backslashes in a title would end or break the label.
        for ch in ("\\", "[", "]"):
            label = label.replace(ch, "\\" + ch)
        return f"[{label}]({self.link})"


def _utc_now_iso() -> str:
    from datetime import datetime, timezone
    return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def _first_line(text: str) -> str:
    return text.splitlines()[0].strip() if text else ""


# What Select Branch lists for ALL_BRANCHES.
ALL_BRANCHES_CHOICE = "All branches"


def _commit_branch_label(branch: str) -> str:
    """``commit_branch`` as words: ALL_BRANCHES reads "all branches"."""
    return "all branches" if branch == ALL_BRANCHES else branch


def copy_values(item) -> CopyValues | None:
    """The Copy commands' view of ``item``, or None for an unknown kind."""
    if isinstance(item, across.Row):
        return copy_values(item.item)  # Categories mode (#130): the item itself
    if isinstance(item, Item):
        # Across repositories (search, My Work) a bare #208 says too little.
        number = f"{item.repo}#{item.number}" if item.repo else f"#{item.number}"
        return CopyValues(item.url, item.title, number, "Number",
                          f"{number} {item.title}")
    if isinstance(item, Branch):
        return CopyValues(item.url, item.name, item.name, "Branch Name", item.name)
    if isinstance(item, Commit):
        msg = _first_line(item.message)
        return CopyValues(item.url, msg, item.sha, "SHA",
                          f"{item.short_sha} {msg}".strip())
    if isinstance(item, Tag):
        return CopyValues(item.url, item.name, item.name, "Tag", item.name)
    if isinstance(item, Release):
        title = item.name or item.tag
        text = f"{item.tag} {item.name}" if item.name and item.name != item.tag else item.tag
        return CopyValues(item.url, title, item.tag, "Tag", text)
    if isinstance(item, ReleaseAsset):
        return CopyValues(item.url, item.name, item.name, "File Name", item.name)
    if isinstance(item, Workflow):
        return CopyValues(item.url, item.name, item.path, "File Path", item.name)
    if isinstance(item, WorkflowRun):
        return CopyValues(item.url, item.name, str(item.run_id) if item.run_id else "", "Run ID",
                          f"{item.name} #{item.run_number}")
    if isinstance(item, WorkflowJob):
        return CopyValues(item.url, item.name, str(item.id) if item.id else "", "Job ID", item.name)
    if isinstance(item, Artifact):
        # Artifacts have no page of their own on github.com.
        return CopyValues("", item.name, item.name, "Name", item.name)
    if isinstance(item, Label):
        return CopyValues(item.url, item.name, item.name, "Label Name", item.name)
    if isinstance(item, PagesBuild):
        text = f"{item.commit[:7]} {item.status}".strip()
        return CopyValues(item.url, text, item.commit, "Commit", text)
    if isinstance(item, PagesFile):
        return CopyValues(item.url, item.path, item.path, "Path", item.path)
    if isinstance(item, ChangedFile):
        return CopyValues(item.url, item.filename, item.filename, "Path", item.filename)
    if isinstance(item, RepoFile):
        return CopyValues(item.url, item.path, item.path, "Path", item.path)
    if isinstance(item, RepoEntry):
        return CopyValues(item.url, item.name, item.name, "Repository Name", item.name)
    if isinstance(item, OrgEntry):
        return CopyValues(item.url, item.login, item.login, "Organization Name", item.login)
    if isinstance(item, ActivityEvent):
        # What the event is about, when it is about something with an address
        # of its own — the same thing F favorites.
        if item.number:
            number = f"#{item.number}"
            text = f"{number} {item.title}".strip()
            return CopyValues(item.subject_url or item.url, item.title or item.action,
                              number, "Number", text)
        if item.subject_kind == "release" and "/releases/tag/" in item.subject_url:
            tag = item.subject_url.split("/releases/tag/", 1)[1]
            text = f"{tag} {item.title}".strip()
            return CopyValues(item.subject_url, item.title or tag, tag, "Tag", text)
        return CopyValues(item.subject_url or item.url, item.title or item.summary,
                          item.repo, "Repository Name", item.title or item.summary)
    if isinstance(item, Notification):
        if item.number:
            number = f"#{item.number}"
            return CopyValues(item.url, item.title, number, "Number",
                              f"{number} {item.title}")
        return CopyValues(item.url, item.title, item.repo, "Repository Name", item.title)
    if isinstance(item, Milestone):
        return CopyValues(item.url, item.title, item.title, "Milestone Title", item.title)
    if isinstance(item, Gist):
        return CopyValues(item.url, item.title, item.id, "Gist ID", item.title)
    if isinstance(item, Person):
        return CopyValues(item.url, item.title, item.login, "User Name",
                          peopleview.person_details(item))
    if isinstance(item, InsightRow):
        text = ", ".join(x for x in (item.section, item.name, item.count_display,
                                     item.uniques_display) if x)
        return CopyValues(item.url, item.name, item.name, "Name", text)
    if isinstance(item, Discussion):
        number = f"#{item.number}"
        return CopyValues(item.url, item.title, number, "Number", f"{number} {item.title}")
    if isinstance(item, SecurityAlert):
        text = f"{item.ident} {item.summary}".strip()
        return CopyValues(item.url, item.summary, item.ident, item.ident_noun, text)
    if isinstance(item, FavoriteEntry):
        # A favorite keeps no number or SHA of its own, only how it was
        # titled, so Copy Name and Copy Title give the same thing.
        return CopyValues(item.url, item.title, item.title, "Name", item.title)
    return None


def security_status(repo: str, report, state: str, limit: int) -> str:
    """The Security Alerts status message: how many of each kind, then why
    any kind is missing, then whether there may be more."""
    alerts = report.alerts
    n = len(alerts)
    which = {"open": "open ", "closed": "closed "}.get(state, "")
    head = f"{repo} — {n} {which}security alert{'s' if n != 1 else ''}"
    counts = []
    for kind in ALERT_KINDS:
        k = sum(1 for a in alerts if a.kind == kind)
        if k:
            label = ALERT_KIND_LABELS[kind]
            counts.append(f"{k} {label if kind == ALERT_DEPENDABOT else label.lower()}")
    parts = [head + (": " + ", ".join(counts) if counts else "") + "."]
    parts += report.notes()
    if report.full:
        parts.append(f"Showing up to {limit} of each kind; Ctrl++ shows more.")
    return " ".join(parts)


def write_diff_file(stem: str, text: str) -> str:
    """Save a diff where Open Diff can hand it to another app: GHManage's
    folder in the temp folder, one file per diff, written over each time."""
    folder = os.path.join(tempfile.gettempdir(), "GHManage")
    os.makedirs(folder, exist_ok=True)
    safe = re.sub(r"[^\w.-]+", "-", stem).strip("-.") or "changes"
    path = os.path.join(folder, f"{safe}.diff")
    with open(path, "w", encoding="utf-8", newline="") as f:
        f.write(text)
    return path


def open_in_default_app(path: str) -> bool:
    """Open a file in whatever app the system opens it with. On Windows,
    Notepad when nothing is set to open .diff files."""
    try:
        if sys.platform == "win32":
            try:
                os.startfile(path)  # type: ignore[attr-defined]
            except OSError:
                subprocess.Popen(["notepad.exe", path])
        elif sys.platform == "darwin":
            # TextEdit (-t) when no app claims .diff files.
            if subprocess.call(["open", path]) != 0:
                subprocess.Popen(["open", "-t", path])
        else:
            subprocess.Popen(["xdg-open", path])
    except OSError:
        return False
    return True


_PR_FILES_RE = re.compile(r"/pull/\d+(?:/(?:files|changes)\b|\.(?:diff|patch)\b)", re.I)


def wants_changed_files(value: str) -> bool:
    """Whether an address is a pull request's changes rather than the pull
    request: ``…/pull/12/files``, ``…/pull/12.diff``. Those open its
    Changed Files, as H on it does."""
    return bool(_PR_FILES_RE.search(value or ""))


def opening_label(kind: str, ref: str) -> str:
    """What an address opens, said while its list loads: "#14845",
    "commit abc1234", "release v1.2", "run 42"."""
    if kind == "item":
        return f"#{ref}"
    if kind == "commit":
        return f"commit {ref[:7]}"
    return f"{kind} {ref}"


def repo_copy_values(name: str) -> CopyValues:
    """Copy values for a repository named in the repository list."""
    return CopyValues(f"https://github.com/{name}", name, name, "Repository Name", name)


# ── IDs ─────────────────────────────────────────────────────────────────

ID_REFRESH = wx.NewIdRef()
ID_CLOSE_ITEM = wx.NewIdRef()
ID_REOPEN = wx.NewIdRef()
ID_COMMENT = wx.NewIdRef()
ID_SET_MILESTONE = wx.NewIdRef()
ID_NAV_REPOS = wx.NewIdRef()
ID_ACROSS_KINDS = [wx.NewIdRef() for _ in range(8)]
ID_ACROSS_NEXT = wx.NewIdRef()
ID_ACROSS_PREV = wx.NewIdRef()
ID_NAV_CATEGORIES = wx.NewIdRef()
ID_CHOOSE_ACROSS = wx.NewIdRef()
ID_LATEST_RELEASE = wx.NewIdRef()
ID_GROUP_BY_REPO = wx.NewIdRef()
ID_PERMISSIONS = wx.NewIdRef()
ID_SET_LABELS = wx.NewIdRef()
ID_SET_ASSIGNEES = wx.NewIdRef()
ID_SET_PROJECTS = wx.NewIdRef()
ID_EDIT_ITEM = wx.NewIdRef()
ID_FILTER_MINE = wx.NewIdRef()
ID_FILTER_ASSIGNEE = wx.NewIdRef()
ID_FILTER_AUTHOR = wx.NewIdRef()
ID_FILTER_MY_OWN = wx.NewIdRef()
ID_FILTER_NO_MILESTONE = wx.NewIdRef()
ID_FILTER_NO_ASSIGNEE = wx.NewIdRef()
ID_FILTER_CLEAR = wx.NewIdRef()
ID_OPEN_BROWSER = wx.NewIdRef()
ID_QUICK_MODE = wx.NewIdRef()
ID_FULL_MODE = wx.NewIdRef()
ID_CHOOSE_COLUMNS = wx.NewIdRef()
ID_STATE_OPEN = wx.NewIdRef()
ID_STATE_CLOSED = wx.NewIdRef()
ID_STATE_ALL = wx.NewIdRef()
ID_TAB_ISSUES = wx.NewIdRef()
ID_TAB_PRS = wx.NewIdRef()
ID_TAB_BOTH = wx.NewIdRef()
ID_COMMENT_DLG = wx.NewIdRef()
ID_GOTO = wx.NewIdRef()
ID_NEXT_COMMENT = wx.NewIdRef()
ID_PREV_COMMENT = wx.NewIdRef()
ID_VIEW_MORE = wx.NewIdRef()
ID_VIEW_ISSUES = wx.NewIdRef()
ID_VIEW_BRANCHES = wx.NewIdRef()
ID_VIEW_COMMITS = wx.NewIdRef()
ID_VIEW_TAGS = wx.NewIdRef()
ID_VIEW_RELEASES = wx.NewIdRef()
ID_VIEW_WORKFLOWS = wx.NewIdRef()
ID_VIEW_WORKFLOW = wx.NewIdRef()
ID_VIEW_LABELS = wx.NewIdRef()
ID_VIEW_FAVORITES = wx.NewIdRef()
ID_VIEW_PAGES = wx.NewIdRef()
ID_VIEW_ACTIVITY = wx.NewIdRef()
ID_VIEW_STARRED = wx.NewIdRef()
ID_VIEW_WATCHED = wx.NewIdRef()
ID_VIEW_SHARED = wx.NewIdRef()
ID_VIEW_ORGS = wx.NewIdRef()
ID_FAVORITE = wx.NewIdRef()
ID_VIEW_NOTIFICATIONS = wx.NewIdRef()
ID_MARK_READ = wx.NewIdRef()
ID_MARK_ALL_READ = wx.NewIdRef()
ID_UNSUBSCRIBE = wx.NewIdRef()
ID_SHOW_READ = wx.NewIdRef()
ID_SPEAK_RESULTS = wx.NewIdRef()
ID_USER_GUIDE = wx.NewIdRef()
ID_SHORTCUTS = wx.NewIdRef()
ID_COMMAND_PALETTE = wx.NewIdRef()
ID_GO_TO_EVENT_REPO = wx.NewIdRef()
ID_NEW_LABEL = wx.NewIdRef()
ID_DELETE_LABEL = wx.NewIdRef()
# Actions menu. ID_DELETE_ITEM is one item that deletes whatever the current
# view can delete, so a single Ctrl+D covers labels and workflow runs alike.
ID_DELETE_ITEM = wx.NewIdRef()
ID_OPEN_PAGES_SITE = wx.NewIdRef()
ID_FILTER = wx.NewIdRef()
ID_SELECT_BRANCH = wx.NewIdRef()
ID_COMPARE_BRANCHES = wx.NewIdRef()
ID_COMPARE_WITH = wx.NewIdRef()
ID_COMPARE_NEXT_LIST = wx.NewIdRef()
ID_COMPARE_SWAP = wx.NewIdRef()
ID_COMPARE_PULL = wx.NewIdRef()
ID_COMPARE_SUMMARY = wx.NewIdRef()
ID_COMPARE_WEB = wx.NewIdRef()
ID_OPEN_REPO = wx.NewIdRef()
ID_REMOVE_REPO = wx.NewIdRef()
ID_HIDDEN_REPOS = wx.NewIdRef()
ID_ARCHIVE_REPO = wx.NewIdRef()
ID_DELETE_REPO = wx.NewIdRef()
ID_CHECK_UPDATES = wx.NewIdRef()
ID_AUTO_UPDATE = wx.NewIdRef()
ID_REPORT_BUG = wx.NewIdRef()
ID_OPEN_LOG_FOLDER = wx.NewIdRef()
ID_NEW_ISSUE = wx.NewIdRef()
ID_SWITCH_ACCOUNT = wx.NewIdRef()
ID_SEARCH = wx.NewIdRef()
# Enter's action in the item list: the first entry of the Actions menu and so
# of the list's context menu. Then the repository list's own context entries.
ID_CTX_OPEN = wx.NewIdRef()
# Backspace, Escape and F6 / Shift+F6, on the menus so they can be found (they
# are keys, not accelerators: see _build_menu).
ID_BACK = wx.NewIdRef()
ID_CLEAR_FILTER = wx.NewIdRef()
ID_NEXT_PANE = wx.NewIdRef()
ID_PREV_PANE = wx.NewIdRef()
ID_REPO_OPEN = wx.NewIdRef()
ID_REPO_BROWSER = wx.NewIdRef()
ID_SEARCH_REPO = wx.NewIdRef()
ID_READ_README = wx.NewIdRef()
ID_RUN_JOBS = wx.NewIdRef()
ID_PR_CHECKS = wx.NewIdRef()
ID_PR_REVIEW = wx.NewIdRef()
ID_PR_MERGE = wx.NewIdRef()
ID_PR_DRAFT = wx.NewIdRef()
ID_PR_REVIEWERS = wx.NewIdRef()
ID_PR_UPDATE = wx.NewIdRef()
ID_RUN_FAILED = wx.NewIdRef()
ID_RUN_RERUN = wx.NewIdRef()
ID_RUN_CANCEL = wx.NewIdRef()
ID_SAVE_SEARCH = wx.NewIdRef()
ID_VIEW_MY_WORK = wx.NewIdRef()
ID_VIEW_SEARCH_RESULTS = wx.NewIdRef()
ID_WATCH_SETTINGS = wx.NewIdRef()
ID_COPY_LINK = wx.NewIdRef()
ID_COPY_MARKDOWN = wx.NewIdRef()
ID_COPY_TITLE = wx.NewIdRef()
ID_COPY_IDENT = wx.NewIdRef()
ID_COPY_CLONE_HTTPS = wx.NewIdRef()
ID_COPY_CLONE_SSH = wx.NewIdRef()
ID_COPY_DETAILS = wx.NewIdRef()
ID_COPY_DIFF = wx.NewIdRef()
ID_CHANGED_FILES = wx.NewIdRef()
ID_OPEN_DIFF = wx.NewIdRef()
ID_VIEW_CODE = wx.NewIdRef()
ID_FILE_HISTORY = wx.NewIdRef()
ID_BLAME = wx.NewIdRef()
ID_WHOLE_FILE = wx.NewIdRef()
ID_COMMENT_LINE = wx.NewIdRef()
ID_VIEW_SECURITY = wx.NewIdRef()
ID_VIEW_DISCUSSIONS = wx.NewIdRef()
ID_VIEW_MILESTONES = wx.NewIdRef()
ID_VIEW_INSIGHTS = wx.NewIdRef()
ID_VIEW_GISTS = wx.NewIdRef()
ID_VIEW_FOLLOWING = wx.NewIdRef()
ID_VIEW_FOLLOWERS = wx.NewIdRef()
ID_VIEW_USER = wx.NewIdRef()
ID_PERSON_FOLLOWERS = wx.NewIdRef()
ID_PERSON_FOLLOWING = wx.NewIdRef()
ID_PERSON_STARRED = wx.NewIdRef()
ID_PERSON_ACTIVITY = wx.NewIdRef()
ID_FOLLOW = wx.NewIdRef()
ID_UNFOLLOW = wx.NewIdRef()
ID_REPO_STARGAZERS = wx.NewIdRef()
ID_REPO_WATCHERS = wx.NewIdRef()
ID_REPO_FORKS = wx.NewIdRef()


# View modes
VIEW_ISSUES = "issues"
VIEW_BRANCHES = "branches"
VIEW_COMMITS = "commits"
VIEW_TAGS = "tags"
VIEW_RELEASES = "releases"
VIEW_WORKFLOWS = "workflows"   # workflow definitions (files)
VIEW_WORKFLOW = "workflow"     # workflow runs
VIEW_ARTIFACTS = "artifacts"   # artifacts of a single workflow run (drill-down)
VIEW_JOBS = "jobs"             # jobs of a single workflow run (drill-down)
VIEW_ASSETS = "assets"         # files attached to a single release (drill-down)
VIEW_FILES = "files"           # files a pull request or commit changed (drill-down)
VIEW_CODE = "code"             # a repository's files and folders (Files)
VIEW_HISTORY = "history"       # the commits that changed one file (drill-down)
VIEW_COMPARE = "compare"       # a comparison's commits; its files are in VIEW_FILES
VIEW_LABELS = "labels"
VIEW_FAVORITES = "favorites"
VIEW_PAGES = "pages"           # GitHub Pages: site config + publish history
VIEW_PAGEFILES = "pagefiles"   # the pages that site serves (drill-down)
VIEW_ACTIVITY = "activity"     # your GitHub activity feed (not tied to a repo)
VIEW_STARRED = "starred"       # repositories you have starred
VIEW_WATCHED = "watched"       # repositories you watch
VIEW_NOTIFICATIONS = "notifications"  # your GitHub notifications
VIEW_MY_WORK = "my_work"       # open issues and PRs that need you, everywhere
VIEW_SEARCH_ISSUES = "search_issues"  # GitHub-wide search: issues and PRs
VIEW_SEARCH_REPOS = "search_repos"    # GitHub-wide search: repositories
VIEW_ORGS = "orgs"             # the organizations you belong to
VIEW_ORG = "org"               # one organization's repositories (drill-down; which: _org)
VIEW_SHARED = "shared"         # others' repositories you are a collaborator on
VIEW_SECURITY = "security"     # Dependabot, code scanning and secret scanning alerts
VIEW_DISCUSSIONS = "discussions"  # a repository's discussions (GraphQL)
VIEW_MILESTONES = "milestones"   # a repository's milestones and their progress
VIEW_INSIGHTS = "insights"       # traffic of the last 14 days, and contributors
VIEW_GISTS = "gists"             # your gists (not of a repository)
VIEW_PEOPLE = "people"           # people: followers, following, or one profile (_people)
VIEW_USER_REPOS = "user_repos"   # one person's repositories or stars (_user_repos)

# Views that are not views *of a repo*, so they work with none selected.
REPOLESS_VIEWS = (VIEW_FAVORITES, VIEW_NOTIFICATIONS, VIEW_MY_WORK, VIEW_ACTIVITY,
                  VIEW_STARRED, VIEW_WATCHED, VIEW_SEARCH_ISSUES, VIEW_SEARCH_REPOS,
                  VIEW_ORGS, VIEW_ORG, VIEW_SHARED, VIEW_GISTS, VIEW_PEOPLE,
                  VIEW_USER_REPOS)
# The repoless views fetched from GitHub (Favorites is read from disk).
FEED_VIEWS = (VIEW_NOTIFICATIONS, VIEW_MY_WORK, VIEW_ACTIVITY, VIEW_STARRED,
              VIEW_WATCHED, VIEW_SEARCH_ISSUES, VIEW_SEARCH_REPOS, VIEW_ORGS, VIEW_ORG,
              VIEW_SHARED, VIEW_GISTS, VIEW_PEOPLE, VIEW_USER_REPOS)
# Views listing issues and pull requests (Items), shown with the issue
# details. Only Issues & PRs is of one repo; the issue actions (close,
# reopen, comment) belong to it alone.
ITEM_VIEWS = (VIEW_ISSUES, VIEW_MY_WORK, VIEW_SEARCH_ISSUES)
SEARCH_VIEWS = (VIEW_SEARCH_ISSUES, VIEW_SEARCH_REPOS)
# Lists across repositories where G opens the selected row's repository here.
GO_TO_REPO_VIEWS = (VIEW_ACTIVITY, VIEW_NOTIFICATIONS, VIEW_MY_WORK, VIEW_SEARCH_ISSUES,
                    VIEW_SEARCH_REPOS)

# Categories mode (#130): a view per kind of thing, each listing that kind
# from the repositories chosen with Choose Repositories. Issues and pull
# requests are Items and behave as in My Work; the rest are across.Row.
ACROSS_VIEW_OF = {kind: f"across_{kind}" for kind in across.KINDS}
ACROSS_KIND_OF = {view: kind for kind, view in ACROSS_VIEW_OF.items()}
ACROSS_VIEWS = tuple(ACROSS_VIEW_OF.values())
VIEW_ACROSS_ISSUES = ACROSS_VIEW_OF["issues"]
ACROSS_ROW_VIEWS = tuple(v for v in ACROSS_VIEWS if v != VIEW_ACROSS_ISSUES)
ACROSS_ENTRY_PREFIX = "__across__:"
CHOOSE_REPOS_ENTRY = "__choose_repos__"
ACROSS_PAGE = 30  # what each repository is asked for, per View More
REPOLESS_VIEWS = REPOLESS_VIEWS + ACROSS_VIEWS
FEED_VIEWS = FEED_VIEWS + ACROSS_VIEWS
ITEM_VIEWS = ITEM_VIEWS + (VIEW_ACROSS_ISSUES,)
GO_TO_REPO_VIEWS = GO_TO_REPO_VIEWS + ACROSS_VIEWS
# A repository's views, as its context menu's Go To lists them (#51).
REPO_GO_TO = [
    (VIEW_ISSUES, "Issues & PRs"),
    (VIEW_BRANCHES, "Branches"),
    (VIEW_COMMITS, "Commits"),
    (VIEW_TAGS, "Tags"),
    (VIEW_RELEASES, "Releases"),
    (VIEW_WORKFLOWS, "Workflows"),
    (VIEW_WORKFLOW, "Workflow Runs"),
    (VIEW_LABELS, "Labels"),
    (VIEW_PAGES, "GitHub Pages"),
    (VIEW_CODE, "Files"),
    (VIEW_SECURITY, "Security Alerts"),
    (VIEW_DISCUSSIONS, "Discussions"),
    (VIEW_MILESTONES, "Milestones"),
    (VIEW_INSIGHTS, "Insights"),
]
ID_GO_TO_VIEW = {view: wx.NewIdRef() for view, _ in REPO_GO_TO}


def go_to_submenu() -> tuple:
    """The Go To submenu of a repository's context menu: each of its views."""
    return ("sub", "Go To", [("item", ID_GO_TO_VIEW[view], label) for view, label in REPO_GO_TO])


# The view a GitHub address of each kind opens in here, for Open Address
# and Activity alike; and the kinds whose own row is then selected.
ADDRESS_VIEWS = {
    "item": VIEW_ISSUES,
    "commit": VIEW_COMMITS,
    "branch": VIEW_COMMITS,
    "release": VIEW_RELEASES,
    "run": VIEW_WORKFLOW,
    "discussion": VIEW_DISCUSSIONS,
    "milestone": VIEW_MILESTONES,
    "compare": VIEW_BRANCHES,  # what Backspace from the comparison comes back to
}
PENDING_KINDS = ("item", "commit", "release", "run", "discussion", "milestone")
# Views that load everything at once, where View More has nothing to add.
# Alt+N selects a whole comment so it is read; NVDA reads a selection only up
# to 512 characters and says "N characters selected" beyond that, so a longer
# stop selects just its first line.
SELECTION_READ_MAX = 500


# A text box on Windows and macOS counts in UTF-16 units, so an emoji is two
# there and one in Python: every one before a place moved it one along.
_UTF16_POSITIONS = sys.platform in ("win32", "darwin")


def _empty_list_message(view: str, kind: str, commit_branch: str = "") -> str:
    """What is said when a list of ``kind`` comes back empty."""
    if view == VIEW_COMMITS:
        if commit_branch == ALL_BRANCHES:
            return "No commits on any branch."
        if commit_branch:
            return f"No commits on {_commit_branch_label(commit_branch)}."
        return "No commits on the default branch."
    if view == VIEW_PAGES:
        return "Nothing published yet."
    return f"No {kind}."


def _ctrl_pos(text: str, index: int) -> int:
    """The text box's position for Python index ``index`` into ``text``."""
    if not _UTF16_POSITIONS:
        return index
    return len(text[:index].encode("utf-16-le")) // 2


def moved_caret(old: str, new: str, caret: int) -> int:
    """Where a caret at ``caret`` in ``old`` belongs in ``new``, when one
    stretch of text changed: before the change it stays put; after it, it
    moves with the text."""
    same = 0
    for a, b in zip(old, new):
        if a != b:
            break
        same += 1
    if caret <= same:
        return caret
    return max(same, min(len(new), caret + len(new) - len(old)))


def _text_index(text: str, pos: int) -> int:
    """The Python index into ``text`` for the text box's position ``pos``."""
    if not _UTF16_POSITIONS:
        return pos
    units = 0
    for i, ch in enumerate(text):
        if units >= pos:
            return i
        units += 2 if ord(ch) > 0xFFFF else 1
    return len(text)
# What opening an address goes into, as Enter on its row would: things you
# read. A release, a run, a tag, a label or a workflow lands on its row, where
# its details are; going in would list its files, start a run and so on.
GO_IN_KINDS = ("item", "commit", "discussion", "discussion_title")
NO_MORE_VIEWS = (VIEW_FAVORITES, VIEW_MY_WORK, VIEW_ORGS, VIEW_JOBS, VIEW_ARTIFACTS,
                 VIEW_PAGES, VIEW_PAGEFILES, VIEW_FILES, VIEW_CODE, VIEW_INSIGHTS, VIEW_COMPARE)
# Insights lists up to this many contributors, most commits first (GitHub gives 500).
INSIGHT_CONTRIBUTORS = 500
# Views listing repositories; Enter on one opens it here.
REPO_LIST_VIEWS = (VIEW_STARRED, VIEW_WATCHED, VIEW_ORG, VIEW_SHARED, VIEW_USER_REPOS)

# clientData of the pseudo-entries at the top of the repository list.
FAVORITES_ENTRY = "__favorites__"
NOTIFICATIONS_ENTRY = "__notifications__"
MY_WORK_ENTRY = "__my_work__"
# A saved search in the repo list: this prefix and its name.
SEARCH_ENTRY_PREFIX = "__search__:"
ACTIVITY_ENTRY = "__activity__"
STARRED_ENTRY = "__starred__"
WATCHED_ENTRY = "__watched__"
MY_ORGS_ENTRY = "__my_orgs__"
GISTS_ENTRY = "__gists__"
FOLLOWING_ENTRY = "__following__"
FOLLOWERS_ENTRY = "__followers__"
# Shown only when someone has shared a repository with you.
SHARED_ENTRY = "__shared__"
SHARED_LABEL = "Shared With Me"

# The category entries after ★ Favorites, in order, with their labels.
CATEGORY_ENTRIES = [
    # The four from 0.8.5 keep their places, so the keystrokes people have
    # learned from the top of the list still reach them; newer ones follow.
    (ACTIVITY_ENTRY, "Activity"),
    (STARRED_ENTRY, "Starred Repositories"),
    (WATCHED_ENTRY, "Watched Repositories"),
    (NOTIFICATIONS_ENTRY, "Notifications"),
    (MY_WORK_ENTRY, "My Work"),
    (MY_ORGS_ENTRY, "My Organizations"),
    (GISTS_ENTRY, "Gists"),
    (FOLLOWING_ENTRY, "People I Follow"),
    (FOLLOWERS_ENTRY, "My Followers"),
]
# Which repo-list entry stands for which view, both ways.
VIEW_ENTRIES = {
    VIEW_FAVORITES: FAVORITES_ENTRY,
    VIEW_NOTIFICATIONS: NOTIFICATIONS_ENTRY,
    VIEW_MY_WORK: MY_WORK_ENTRY,
    VIEW_ACTIVITY: ACTIVITY_ENTRY,
    VIEW_STARRED: STARRED_ENTRY,
    VIEW_WATCHED: WATCHED_ENTRY,
    VIEW_SHARED: SHARED_ENTRY,
    VIEW_ORGS: MY_ORGS_ENTRY,
    VIEW_GISTS: GISTS_ENTRY,
}
ENTRY_VIEWS = {entry: view for view, entry in VIEW_ENTRIES.items()}
# Two entries open People, each on its own list (_people); _view_entry says
# which one stands for what is showing.
PEOPLE_ENTRIES = {FOLLOWING_ENTRY: "following", FOLLOWERS_ENTRY: "followers"}
ENTRY_VIEWS.update({entry: VIEW_PEOPLE for entry in PEOPLE_ENTRIES})
# The categories whose entry carries a count, like ★ Favorites (6), and how
# to ask GitHub for it. Activity has none: it is a feed, not a set of things.
COUNTED_ENTRIES = {
    NOTIFICATIONS_ENTRY: count_unread_notifications,
    STARRED_ENTRY: count_starred_repos,
    WATCHED_ENTRY: count_watched_repos,
    GISTS_ENTRY: count_gists,
    FOLLOWING_ENTRY: count_following,
    FOLLOWERS_ENTRY: count_followers,
}

# The Actions menu item for F. Context menus name what it will do instead.
FAVORITE_LABEL = "Add or Remove Favorite (F)"

USER_GUIDE_URL = "https://theideaplace.github.io/GHManage/"
# The guide's site has a page per section (scripts/build_user_guide.py,
# page_slug); this one is the Searching GitHub section's.
SEARCH_HELP_URL = USER_GUIDE_URL + "searching-github.html"

# C on a row of these compares it with what the row is most often compared
# with; each name is the entry on the Actions menu.
COMPARE_WITH_LABELS = {
    VIEW_BRANCHES: "Compare With Default Branch (C)",
    VIEW_COMMITS: "Compare With Latest on Branch (C)",
    VIEW_TAGS: "Compare With Previous Tag (C)",
    VIEW_RELEASES: "Compare With Previous Release (C)",
}
# Views a comparison can come back to as they were; from any other, Branches.
COMPARE_BACK_KINDS = {
    VIEW_BRANCHES: "branches",
    VIEW_COMMITS: "commits",
    VIEW_TAGS: "tags",
    VIEW_RELEASES: "releases",
}

# Drill-down views: pressing Backspace in the key view returns to its parent.
# These are the views you reach by activating an item in another view
# (a branch's commits, a run's artifacts), so Backspace is a natural "up".
PARENT_VIEW = {
    VIEW_COMMITS: VIEW_BRANCHES,
    VIEW_ARTIFACTS: VIEW_WORKFLOW,
    VIEW_JOBS: VIEW_WORKFLOW,
    VIEW_ASSETS: VIEW_RELEASES,
    VIEW_PAGEFILES: VIEW_PAGES,
    VIEW_ORG: VIEW_ORGS,
}

# What Enter does in each view. Enter goes in, inside GHManage: to a deeper
# list, into the details panel ("Read"), or an action here (run, download);
# never the browser, which is Ctrl+O's. One name for it everywhere: the
# Actions menu's first item ("Show Commits (Enter)"), so the context menu's
# too, and the status bar's "Enter=show commits" (enter_hint).
OPEN_LABELS = {
    VIEW_ISSUES: "Read",
    VIEW_BRANCHES: "Show Commits",
    VIEW_COMMITS: "Changed Files",
    VIEW_TAGS: "Files at This Tag",
    VIEW_RELEASES: "List Files",
    VIEW_WORKFLOWS: "Run on a Branch…",
    VIEW_WORKFLOW: "List Artifacts",
    VIEW_ARTIFACTS: "Download…",
    VIEW_JOBS: "Read Log",
    VIEW_ASSETS: "Download…",
    VIEW_FILES: "Read the Changes",
    VIEW_CODE: "Open Folder or File",
    VIEW_HISTORY: "Changed Files",
    VIEW_COMPARE: "Changed Files",
    VIEW_LABELS: "List Issues and PRs with This Label",
    VIEW_FAVORITES: "Open Here",
    VIEW_PAGES: "Browse Published Pages",
    VIEW_PAGEFILES: "Read",
    VIEW_ACTIVITY: "Open Here",
    VIEW_STARRED: "Open Here",
    VIEW_WATCHED: "Open Here",
    VIEW_NOTIFICATIONS: "Open Here",
    VIEW_MY_WORK: "Open Here",
    VIEW_SEARCH_ISSUES: "Open Here",
    VIEW_SEARCH_REPOS: "Open Here",
    VIEW_ORGS: "List Its Repositories",
    VIEW_ORG: "Open Here",
    VIEW_SHARED: "Open Here",
    VIEW_SECURITY: "Read",
    VIEW_DISCUSSIONS: "Read",
    VIEW_MILESTONES: "List Its Issues and PRs",
    VIEW_INSIGHTS: "Read",
    VIEW_GISTS: "Read",
    VIEW_PEOPLE: "List Repositories",
    VIEW_USER_REPOS: "Open Here",
    # Categories mode (#130): the item, in its own repository.
    **{view: "Open in Its Repository" for view in ACROSS_VIEWS},
}
# Where Enter reads: focus moves into the details panel, at the top, and
# Backspace there comes back to the row. Enter in the panel itself does
# nothing more in these; in the other views it does what it does in the list,
# so the item's keys work wherever it is read.
READ_VIEWS = (VIEW_ISSUES, VIEW_DISCUSSIONS, VIEW_SECURITY, VIEW_INSIGHTS, VIEW_GISTS,
              VIEW_PAGEFILES, VIEW_FILES)
# Ctrl+O opens the selected thing on GitHub (Actions ▸ Open on GitHub). These
# views open something else, named on the menu; None: there is no page.
CTRL_O_LABEL = "Open on GitHub"
CTRL_O_LABELS = {
    VIEW_PAGES: "Open Its Commit on GitHub",
    VIEW_PAGEFILES: "Open on the Web",
    VIEW_ASSETS: "Open Its Release on GitHub",
    VIEW_ARTIFACTS: None,
}
# Said when Enter is pressed on something GHManage has no view for.
NO_VIEW_SAID = "GHManage has no view for that; Ctrl+O opens it on GitHub."


def enter_label(view: str) -> str:
    """The name of what Enter does in ``view``, as the menus give it."""
    return OPEN_LABELS.get(view, "Open Here")


def enter_hint(view: str) -> str:
    """Enter's status bar hint: "Enter=show commits"."""
    return "Enter=" + commands.hint_words(enter_label(view))


def ctrl_o_label(view: str) -> str | None:
    """What Ctrl+O is called in ``view``, or None where it has nothing to open."""
    return CTRL_O_LABELS.get(view, CTRL_O_LABEL)


def ctrl_o_hint(view: str) -> str:
    """Ctrl+O's status bar hint, or "" where it has nothing to open."""
    label = ctrl_o_label(view)
    return "Ctrl+O=" + commands.hint_words(label) if label else ""


def keys_hint(*parts: str) -> str:
    """Status bar key hints, two spaces apart, the empty ones left out."""
    return "  ".join(p.strip() for p in parts if p and p.strip())


def address_view(target: "GitHubTarget | None") -> str | None:
    """The view a GitHub address opens in here (Enter in Favorites,
    Notifications and Activity), or None where GHManage has none for it."""
    if target is None or not target.repo:
        return None
    if target.kind == "repo":
        return VIEW_ISSUES
    if target.kind == "view":
        return target.ref
    return ADDRESS_VIEWS.get(target.kind)


def on_the_web(url: str) -> str:
    """"on GitHub", or "on the web" for an address somewhere else (a
    published page)."""
    host = (urlsplit(url).hostname or "").lower()
    return "on GitHub" if host == "github.com" or host.endswith(".github.com") else "on the web"


def no_view_said(url: str = "") -> str:
    """Said for Enter on something GHManage has no view for."""
    if url and on_the_web(url) == "on the web":
        return "GHManage has no view for that; Ctrl+O opens it on the web."
    return NO_VIEW_SAID


def fork_said(number: int, repo: str, parent: str) -> str:
    """Said for Enter on an issue or pull request in a fork, which can't open
    here: the fork's Issues view shows its upstream's."""
    return (f"#{number} is in {repo}, a fork; GHManage shows that repository's issues "
            f"from {parent}. Ctrl+O opens it on GitHub.")


# Favorites found in their list by name (the favorite's title), where their
# address doesn't say which view: (view, pending kind).
FAVORITE_BY_NAME = {
    "tag": (VIEW_TAGS, "tag"),
    "label": (VIEW_LABELS, "label"),
    "workflow": (VIEW_WORKFLOWS, "workflow"),
}
# Notifications whose subject has a list here but no address of its own.
NOTIFICATION_VIEWS = {
    "RepositoryVulnerabilityAlert": VIEW_SECURITY,
    "RepositoryDependabotAlertsThread": VIEW_SECURITY,
}


# The columns each view can show (gh_columns). Views listing the same kind
# of thing share a set: every list of repositories has the same columns.
VIEW_COLUMNS = {
    VIEW_ISSUES: ISSUE_SET,
    VIEW_BRANCHES: BRANCH_SET,
    VIEW_COMMITS: COMMIT_SET,
    VIEW_TAGS: TAG_SET,
    VIEW_RELEASES: RELEASE_SET,
    VIEW_WORKFLOWS: WORKFLOW_SET,
    VIEW_WORKFLOW: WORKFLOW_RUN_SET,
    VIEW_ARTIFACTS: ARTIFACT_SET,
    VIEW_JOBS: JOB_SET,
    VIEW_ASSETS: ASSET_SET,
    VIEW_FILES: CHANGED_FILE_SET,
    VIEW_CODE: REPO_FILE_SET,
    VIEW_HISTORY: COMMIT_SET,
    VIEW_COMPARE: COMMIT_SET,
    VIEW_LABELS: LABEL_SET,
    VIEW_FAVORITES: FAVORITES_SET,
    VIEW_PAGES: PAGES_SET,
    VIEW_PAGEFILES: PAGEFILE_SET,
    VIEW_ACTIVITY: ACTIVITY_SET,
    VIEW_STARRED: REPO_SET,
    VIEW_WATCHED: REPO_SET,
    VIEW_NOTIFICATIONS: NOTIFICATION_SET,
    VIEW_MY_WORK: MY_WORK_SET,
    VIEW_SEARCH_ISSUES: SEARCH_ITEM_SET,
    VIEW_SEARCH_REPOS: REPO_SET,
    VIEW_ORGS: ORG_SET,
    VIEW_ORG: REPO_SET,
    VIEW_SHARED: REPO_SET,
    VIEW_SECURITY: SECURITY_SET,
    VIEW_DISCUSSIONS: DISCUSSION_SET,
    VIEW_MILESTONES: MILESTONE_SET,
    VIEW_INSIGHTS: INSIGHT_SET,
    VIEW_GISTS: GIST_SET,
    VIEW_PEOPLE: PEOPLE_SET,
    VIEW_USER_REPOS: REPO_SET,
    **{view: ACROSS_SETS[kind] for kind, view in ACROSS_VIEW_OF.items()},
}


def _view_columns(view_mode: str) -> ColumnSet:
    """The columns a view can show."""
    return VIEW_COLUMNS.get(view_mode, ISSUE_SET)


def _row_values(item, columns: list[str]) -> dict[str, str]:
    """Each column's value for an item, by column id."""
    if isinstance(item, FavoriteEntry):
        return {"type": item.item_type, "repo": item.repo,
                "title": item.title, "subtitle": item.subtitle}
    return item.to_row(columns)


def is_repo_entry(data) -> bool:
    """Whether a repo-list entry's client data names a repository, rather
    than Favorites, a category or a saved search."""
    if isinstance(data, str) and (data == CHOOSE_REPOS_ENTRY
                                  or data.startswith(ACROSS_ENTRY_PREFIX)):
        return False
    return (
        isinstance(data, str) and bool(data) and data != FAVORITES_ENTRY
        and data not in ENTRY_VIEWS and not data.startswith(SEARCH_ENTRY_PREFIX)
    )


def _name(ctrl: wx.Window, label: str) -> None:
    """Name a control for screen readers. Use this, not SetName alone.

    On Windows this is SetName and nothing else. On a Mac SetName reaches
    nothing native, so VoiceOver read text boxes, lists and choices without
    their labels; speech.set_label puts the name on the native view (#69).
    """
    ctrl.SetName(label)
    speech.set_label(ctrl, label)


# ── The item list ───────────────────────────────────────────────────────
#
# On Windows wx.ListCtrl is a native list view and screen readers read it
# properly, so nothing here changes for Windows.
#
# On macOS wx.ListCtrl is *not* native. wxWidgets falls back to its generic
# custom-drawn implementation, whose backing view is a plain wxNSView that
# paints its own rows:
#
#     wx.ListBox          -> NSScrollView          (native, VoiceOver reads it)
#     wx.TextCtrl         -> wxNSTextScrollView    (native, VoiceOver reads it)
#     wx.ListCtrl         -> wxNSView              (custom-drawn, invisible)
#     wx.DataViewListCtrl -> NSScrollView          (native, VoiceOver reads it)
#
# Nothing is exposed to the accessibility layer, so VoiceOver finds no table,
# no rows and no cells — the control reads as though it is not there at all,
# which is exactly how it was reported. This is not a labelling or a focus
# problem and cannot be fixed by naming the control or changing tab order; the
# widget has to be a real NSTableView. wx.dataview.DataViewListCtrl is one.
#
# So on macOS the list is a DataViewListCtrl wearing enough of wx.ListCtrl's
# interface that the ~800 lines of calling code do not care which one they got.
IS_MAC = sys.platform == "darwin"

if IS_MAC:
    import wx.dataview

    class ItemList(wx.dataview.DataViewListCtrl):
        """A native macOS table with the slice of wx.ListCtrl's API this app uses.

        Only what ghviewer actually calls is implemented. Rows are appended in
        order by _populate_filtered_list (InsertItem for column 0, then SetItem
        for the rest), which is why InsertItem can simply append a blank row and
        let SetItem fill it in.
        """

        def __init__(self, parent, name="", **kwargs):
            super().__init__(parent, style=wx.dataview.DV_ROW_LINES | wx.BORDER_SUNKEN)
            _name(self, name)
            self._ncols = 0

        # ── columns ──────────────────────────────────────────────────────
        def InsertColumn(self, col, heading, width=-1):
            self.AppendTextColumn(heading, width=width if width > 0 else -1)
            self._ncols = self.GetColumnCount()

        def DeleteAllColumns(self):
            self.ClearColumns()
            self._ncols = 0

        # ── rows ─────────────────────────────────────────────────────────
        def InsertItem(self, row, text):
            # Callers always append in order, so `row` is the row about to be
            # created. Guard anyway: a mismatch here would silently misalign
            # every column against its item.
            if row != self.GetItemCount():
                raise RuntimeError(
                    f"ItemList.InsertItem expects sequential appends "
                    f"(got row {row}, have {self.GetItemCount()})"
                )
            self.AppendItem([text] + [""] * max(0, self._ncols - 1))
            return row

        def SetItem(self, row, col, text):
            self.SetTextValue(text, row, col)

        # ── selection ────────────────────────────────────────────────────
        def GetFirstSelected(self):
            row = self.GetSelectedRow()
            # DataViewCtrl reports wx.NOT_FOUND as an unsigned sentinel in some
            # builds; normalise anything out of range to "nothing selected".
            if row is None or row < 0 or row >= self.GetItemCount():
                return -1
            return row

        def Select(self, idx, on=True):
            if 0 <= idx < self.GetItemCount():
                if on:
                    self.SelectRow(idx)
                else:
                    self.UnselectRow(idx)

        def Focus(self, idx):
            if 0 <= idx < self.GetItemCount():
                self.EnsureVisible(self.RowToItem(idx))

        def EnsureVisible(self, row, column=None):
            # wx.ListCtrl takes a row number; DataViewCtrl wants an item and
            # raises TypeError on an int — which it did on every list load.
            if isinstance(row, int):
                if not 0 <= row < self.GetItemCount():
                    return
                row = self.RowToItem(row)
            if column is None:
                super().EnsureVisible(row)
            else:
                super().EnsureVisible(row, column)

else:
    class ItemList(wx.ListCtrl):
        """The Windows list: plain wx.ListCtrl, unchanged."""

        def __init__(self, parent, name="", **kwargs):
            super().__init__(
                parent,
                name=name,
                style=wx.LC_REPORT | wx.LC_SINGLE_SEL | wx.BORDER_SUNKEN,
                **kwargs,
            )


# ── Status bar ──────────────────────────────────────────────────────────


class _StatusText(wx.TextCtrl):
    """A piece of status bar text that keyboard focus can land on.

    A native status bar field cannot take focus, so each one is covered by a
    borderless read-only edit showing the same text. A screen reader reads an
    edit's value when it gets focus, and the native field underneath keeps its
    text too, so the screen reader's own read-the-status-bar command still works.
    """

    def __init__(self, parent: wx.Window, name: str) -> None:
        super().__init__(parent, name=name, style=wx.TE_READONLY | wx.BORDER_NONE)
        self.SetBackgroundColour(parent.GetBackgroundColour())

    def AcceptsFocusFromKeyboard(self) -> bool:
        # F6 and the arrow keys reach the status bar; Tab does not. Tab moves
        # between the repo list, item list and details panel, as it always has.
        return False


class _StatusButton(wx.Button):
    """A status bar item that does something when pressed."""

    def __init__(self, parent: wx.Window, name: str) -> None:
        super().__init__(parent, name=name, style=wx.BU_EXACTFIT)

    def AcceptsFocusFromKeyboard(self) -> bool:
        return False  # as _StatusText: F6 and arrows, not Tab


class NavStatusBar(wx.StatusBar):
    """The frame's status bar, split into items you can arrow between.

    F6 lands on the first item; Left and Right move from item to item, wrapping
    at either end. An item with no text is removed from the bar, so the arrows
    only ever stop on something worth reading. The message item is the
    exception — it always stays, so the bar is never empty to land on.
    """

    ITEMS = ("message", "keys", "filter", "mode", "update")
    _WIDTHS = {"message": -3, "keys": -3, "filter": -1, "mode": -1, "update": -2}

    def __init__(self, parent: wx.Window, on_update: "Callable[[], None]") -> None:
        super().__init__(parent, name="status_bar")
        self._texts: dict[str, str] = dict.fromkeys(self.ITEMS, "")
        self._controls: dict[str, wx.Window] = {}
        for key in self.ITEMS:
            if key == "update":
                ctrl = _StatusButton(self, name=key)
                ctrl.Bind(wx.EVT_BUTTON, lambda event: on_update())
            else:
                ctrl = _StatusText(self, name=key)
            ctrl.Hide()
            self._controls[key] = ctrl
        self.Bind(wx.EVT_SIZE, self._on_size)
        self.Bind(wx.EVT_CHAR_HOOK, self._on_char_hook)
        self._layout()

    def set_item(self, key: str, text: str) -> None:
        """Set one item's text. Empty text takes the item off the bar."""
        if self._texts[key] == text:
            return
        appearing_or_going = bool(self._texts[key]) != bool(text)
        self._texts[key] = text
        if appearing_or_going and key != "message":
            self._layout()
            return
        index = self._visible().index(key)
        self.SetStatusText(text, index)
        self._set_control_text(key, text)

    def focus_first(self) -> None:
        self._controls[self._visible()[0]].SetFocus()

    def _visible(self) -> list[str]:
        return [k for k in self.ITEMS if k == "message" or self._texts[k]]

    def _focused_item(self) -> str | None:
        focus = wx.Window.FindFocus()
        for key, ctrl in self._controls.items():
            if focus is ctrl:
                return key
        return None

    def _set_control_text(self, key: str, text: str) -> None:
        ctrl = self._controls[key]
        if isinstance(ctrl, wx.Button):
            ctrl.SetLabel(text.replace("&", "&&"))
        else:
            ctrl.ChangeValue(text)

    def _layout(self) -> None:
        visible = self._visible()
        focused = self._focused_item()
        self.SetFieldsCount(len(visible), [self._WIDTHS[k] for k in visible])
        for index, key in enumerate(visible):
            self.SetStatusText(self._texts[key], index)
            self._set_control_text(key, self._texts[key])
        for key, ctrl in self._controls.items():
            ctrl.Show(key in visible)
        self._place_controls()
        # Don't strand focus on an item that has just left the bar.
        if focused and focused not in visible:
            self.focus_first()

    def _place_controls(self) -> None:
        for index, key in enumerate(self._visible()):
            self._controls[key].SetRect(self.GetFieldRect(index).Deflate(1, 1))

    def _on_size(self, event: wx.SizeEvent) -> None:
        self._place_controls()
        event.Skip()

    def _on_char_hook(self, event: wx.KeyEvent) -> None:
        key = event.GetKeyCode()
        current = self._focused_item()
        if (
            current is None
            or event.HasAnyModifiers()
            or key not in (wx.WXK_LEFT, wx.WXK_RIGHT)
        ):
            event.Skip()
            return
        visible = self._visible()
        step = 1 if key == wx.WXK_RIGHT else -1
        target = visible[(visible.index(current) + step) % len(visible)]
        self._controls[target].SetFocus()


# ── Run Workflow: inputs dialog ─────────────────────────────────────────


class WorkflowInputsDialog(wx.Dialog):
    """Collects ``workflow_dispatch`` input values before a manual run.

    Built at runtime from the schema parsed out of the workflow file, the same
    way GitHub's own "Run workflow" form is. Control per declared type:

        choice / environment → wx.Choice
        boolean              → wx.CheckBox
        number / string      → wx.TextCtrl

    Accessibility: because the form is generated rather than hand-written,
    labelling has to be done deliberately. Every control gets a wx.StaticText
    placed immediately before it in the sizer *and* a matching SetName, so the
    accessible name is right whether the screen reader takes it from the
    associated label or from the control itself. A checkbox carries its own
    label, so it gets the name only — a separate StaticText would make it read
    twice. Controls are added in declaration order, which is the tab order.
    """

    def __init__(
        self,
        parent: wx.Window,
        workflow_name: str,
        branch: str,
        inputs: list["WorkflowInput"],
    ) -> None:
        super().__init__(
            parent,
            title=f"Run {workflow_name}",
            style=wx.DEFAULT_DIALOG_STYLE | wx.RESIZE_BORDER,
        )
        self._inputs = inputs
        self._controls: dict[str, wx.Window] = {}

        outer = wx.BoxSizer(wx.VERTICAL)
        heading = wx.StaticText(self, label=f"Run '{workflow_name}' on {branch}")
        outer.Add(heading, 0, wx.ALL, 10)

        grid = wx.BoxSizer(wx.VERTICAL)
        for spec in inputs:
            label = spec.label
            if spec.required:
                label += " (required)"

            if spec.type == "boolean":
                ctrl = wx.CheckBox(self, label=label)
                ctrl.SetValue(spec.default.strip().lower() == "true")
                _name(ctrl, label)
                grid.Add(ctrl, 0, wx.LEFT | wx.RIGHT | wx.TOP, 10)
            else:
                text = wx.StaticText(self, label=label)
                grid.Add(text, 0, wx.LEFT | wx.RIGHT | wx.TOP, 10)
                if spec.options:
                    ctrl = wx.Choice(self, choices=spec.options)
                    # Preselect the declared default, else the first option —
                    # never leave a Choice unset, which reads as blank.
                    idx = spec.options.index(spec.default) if spec.default in spec.options else 0
                    ctrl.SetSelection(idx)
                else:
                    ctrl = wx.TextCtrl(self, value=spec.default)
                _name(ctrl, label)
                grid.Add(ctrl, 0, wx.EXPAND | wx.LEFT | wx.RIGHT, 10)

            self._controls[spec.name] = ctrl

        outer.Add(grid, 1, wx.EXPAND)
        buttons = self.CreateStdDialogButtonSizer(wx.OK | wx.CANCEL)
        outer.Add(buttons, 0, wx.ALIGN_RIGHT | wx.ALL, 10)

        self.SetSizerAndFit(outer)
        self.SetMinSize((420, -1))
        self.Bind(wx.EVT_BUTTON, self._on_ok, id=wx.ID_OK)
        if inputs:
            self._controls[inputs[0].name].SetFocus()

    def _on_ok(self, event: wx.CommandEvent) -> None:
        """Block OK on an empty required field, naming the field at fault."""
        for spec in self._inputs:
            if not spec.required:
                continue
            ctrl = self._controls[spec.name]
            if isinstance(ctrl, wx.TextCtrl) and not ctrl.GetValue().strip():
                wx.MessageBox(
                    f"{spec.label} is required.",
                    "Run Workflow",
                    wx.OK | wx.ICON_INFORMATION,
                    self,
                )
                ctrl.SetFocus()
                return
        event.Skip()

    def values(self) -> dict[str, str]:
        """The collected inputs, as the strings the dispatch payload wants."""
        out: dict[str, str] = {}
        for spec in self._inputs:
            ctrl = self._controls[spec.name]
            if isinstance(ctrl, wx.CheckBox):
                out[spec.name] = "true" if ctrl.GetValue() else "false"
            elif isinstance(ctrl, wx.Choice):
                out[spec.name] = ctrl.GetStringSelection()
            else:
                out[spec.name] = ctrl.GetValue().strip()
        return out


# ── New label dialog ────────────────────────────────────────────────────


class NewLabelDialog(wx.Dialog):
    """Collects the name, description, and colour for a new label.

    Same labelling discipline as WorkflowInputsDialog: every field gets a
    StaticText immediately before it *and* a matching SetName, so the
    accessible name is right whichever the screen reader picks up. Tab order
    is declaration order: name, description, colour.

    Colour is optional — GitHub picks one when it is left blank, which is the
    fastest path and the reason the field comes last.
    """

    def __init__(self, parent: wx.Window, repo: str) -> None:
        super().__init__(
            parent,
            title="New Label",
            style=wx.DEFAULT_DIALOG_STYLE | wx.RESIZE_BORDER,
        )
        outer = wx.BoxSizer(wx.VERTICAL)
        outer.Add(
            wx.StaticText(self, label=f"Create a label in {repo}"),
            0, wx.ALL, 10,
        )

        fields = wx.BoxSizer(wx.VERTICAL)

        def add_field(label: str) -> wx.TextCtrl:
            text = wx.StaticText(self, label=label)
            fields.Add(text, 0, wx.LEFT | wx.RIGHT | wx.TOP, 10)
            ctrl = wx.TextCtrl(self)
            _name(ctrl, label)
            fields.Add(ctrl, 0, wx.EXPAND | wx.LEFT | wx.RIGHT, 10)
            return ctrl

        self.name_ctrl = add_field("Name (required)")
        self.desc_ctrl = add_field("Description")
        self.color_ctrl = add_field(
            "Colour, 6-digit hex such as d73a4a (optional — GitHub picks one if blank)",
        )

        outer.Add(fields, 1, wx.EXPAND)
        outer.Add(
            self.CreateStdDialogButtonSizer(wx.OK | wx.CANCEL),
            0, wx.ALIGN_RIGHT | wx.ALL, 10,
        )
        self.SetSizerAndFit(outer)
        self.SetMinSize((460, -1))
        self.Bind(wx.EVT_BUTTON, self._on_ok, id=wx.ID_OK)
        self.name_ctrl.SetFocus()

    def _on_ok(self, event: wx.CommandEvent) -> None:
        """Validate before closing so `gh` never fails on something we can see."""
        if not self.name_ctrl.GetValue().strip():
            wx.MessageBox(
                "A label needs a name.", "New Label",
                wx.OK | wx.ICON_INFORMATION, self,
            )
            self.name_ctrl.SetFocus()
            return
        color = self.color_ctrl.GetValue().strip().lstrip("#")
        if color and (len(color) != 6 or any(c not in "0123456789abcdefABCDEF" for c in color)):
            wx.MessageBox(
                f"'{color}' is not a colour. Give 6 hex digits, such as d73a4a, "
                "or leave the field blank to let GitHub choose.",
                "New Label",
                wx.OK | wx.ICON_INFORMATION,
                self,
            )
            self.color_ctrl.SetFocus()
            return
        event.Skip()

    def values(self) -> tuple[str, str, str]:
        """(name, colour, description) — colour without its leading #."""
        return (
            self.name_ctrl.GetValue().strip(),
            self.color_ctrl.GetValue().strip().lstrip("#"),
            self.desc_ctrl.GetValue().strip(),
        )


# ── Search dialog ───────────────────────────────────────────────────────


def _reading_box(parent: wx.Window, label: str, text: str, max_width: int = 640) -> wx.BoxSizer:
    """Help text you hear only if you go to it: a labelled, read-only box.

    A StaticText in a dialog that labels nothing is "dialog text", which
    screen readers read along with the focused control when the dialog
    opens. In a box it is read only when you Tab to it. Call this after
    the dialog's buttons are made, so the box is last in tab order, and
    Insert the sizer where it should appear on screen. The label stays
    the box's label because it is made just before it.

    It is as wide as its longest line, up to max_width, and tall enough
    for the text wrapped to that width. Enter presses the dialog's default
    button, as it does in the dialog's other fields; a multi-line box
    would otherwise keep it.
    """
    sizer = wx.BoxSizer(wx.VERTICAL)
    sizer.Add(wx.StaticText(parent, label=label))
    box = wx.TextCtrl(parent, value=text,
                      style=wx.TE_MULTILINE | wx.TE_READONLY | wx.TE_WORDWRAP)
    _name(box, label.replace("&", ""))
    margin = 24  # the edit's borders and inner padding, with room to spare
    widths = [box.GetTextExtent(line).width for line in text.split("\n")]
    width = min(max(widths) + margin, max_width)
    lines = sum(-(-w // (width - margin)) or 1 for w in widths)  # each wraps to ceil(w / room)
    box.SetMinSize((width, box.GetCharHeight() * lines + margin))

    def on_key(event: wx.KeyEvent) -> None:
        button = wx.GetTopLevelParent(box).GetDefaultItem()
        if (event.GetKeyCode() in (wx.WXK_RETURN, wx.WXK_NUMPAD_ENTER)
                and not event.HasAnyModifiers() and isinstance(button, wx.Button)
                and button.IsEnabled()):
            press = wx.CommandEvent(wx.wxEVT_BUTTON, button.GetId())
            press.SetEventObject(button)
            button.GetEventHandler().ProcessEvent(press)
            return
        event.Skip()

    box.Bind(wx.EVT_KEY_DOWN, on_key)
    sizer.Add(box, 0, wx.EXPAND)
    return sizer


class SearchDialog(wx.Dialog):
    """What to search GitHub for, and how.

    The query is GitHub's own search syntax, passed through untouched, so
    every qualifier github.com accepts works here. Labelled as the other
    dialogs: a StaticText before each control and a matching SetName.
    """

    KINDS = [(KIND_ISSUES, "Issues and pull requests"), (KIND_REPOS, "Repositories")]

    EXAMPLES = (
        "Words and GitHub's qualifiers, for example:\n"
        "is:open is:issue label:bug repo:nvaccess/nvda\n"
        "author:@me review-requested:@me updated:>2026-01-01\n"
        "screen reader language:python stars:>50 (repositories)"
    )

    def __init__(self, parent: wx.Window, kind: str = KIND_ISSUES, query: str = "",
                 select: bool = True) -> None:
        super().__init__(parent, title="Search GitHub",
                         style=wx.DEFAULT_DIALOG_STYLE | wx.RESIZE_BORDER)
        outer = wx.BoxSizer(wx.VERTICAL)

        label = "Search &for"
        outer.Add(wx.StaticText(self, label=label), 0, wx.LEFT | wx.RIGHT | wx.TOP, 10)
        self.kind_ctrl = wx.Choice(self, choices=[name for _, name in self.KINDS])
        _name(self.kind_ctrl, label.replace("&", ""))
        keys = [k for k, _ in self.KINDS]
        self.kind_ctrl.SetSelection(keys.index(kind) if kind in keys else 0)
        outer.Add(self.kind_ctrl, 0, wx.EXPAND | wx.LEFT | wx.RIGHT, 10)

        # A short label, and no hint text: both are said every time you
        # land on the field. Examples are in the Examples box (Alt+X) and
        # under Insert Qualifier (Alt+Q).
        label = "&Search"
        outer.Add(wx.StaticText(self, label=label), 0, wx.LEFT | wx.RIGHT | wx.TOP, 10)
        self.query_ctrl = wx.TextCtrl(self, value=query)
        _name(self.query_ctrl, label.replace("&", ""))
        outer.Add(self.query_ctrl, 0, wx.EXPAND | wx.LEFT | wx.RIGHT, 10)

        # Alt+Q, from its label. F1 is help, as everywhere: the guide's
        # section on searching (see _on_char_hook).
        self.qualifiers_btn = wx.Button(self, label="Insert &Qualifier…")
        outer.Add(self.qualifiers_btn, 0, wx.LEFT | wx.RIGHT | wx.TOP, 10)
        outer.Add(self.CreateStdDialogButtonSizer(wx.OK | wx.CANCEL), 0, wx.ALIGN_RIGHT | wx.ALL, 10)
        # Under the Search box on screen, but last in tab order: as plain
        # text it was read with the Search box when the dialog opened (#60).
        examples = _reading_box(self, "E&xamples", self.EXAMPLES)
        outer.Insert(4, examples, 0, wx.EXPAND | wx.LEFT | wx.RIGHT | wx.TOP, 10)
        outer.SetMinSize((520, -1))  # on the dialog, Fit would replace it
        self.SetSizerAndFit(outer)
        self.Bind(wx.EVT_BUTTON, self._on_ok, id=wx.ID_OK)
        self.qualifiers_btn.Bind(wx.EVT_BUTTON, lambda e: self._show_qualifiers())
        self.Bind(wx.EVT_CHAR_HOOK, self._on_char_hook)
        wx.CallAfter(self.query_ctrl.SetFocus)
        # The last search, selected so typing replaces it; or a start such as
        # "repo:owner/name ", with the cursor after it to go on typing.
        wx.CallAfter(self.query_ctrl.SelectAll if select else self.query_ctrl.SetInsertionPointEnd)

    def _on_ok(self, event: wx.CommandEvent) -> None:
        if self.query_ctrl.GetValue().strip():
            event.Skip()
            return
        wx.MessageBox("Type something to search for.", "Search GitHub",
                      wx.OK | wx.ICON_INFORMATION, self)
        self.query_ctrl.SetFocus()

    def values(self) -> tuple[str, str]:
        return self.KINDS[self.kind_ctrl.GetSelection()][0], self.query_ctrl.GetValue().strip()

    def _on_char_hook(self, event: wx.KeyEvent) -> None:
        """F1 is help: the guide's section on searching."""
        if event.GetKeyCode() == wx.WXK_F1 and not event.HasAnyModifiers():
            if not webbrowser.open(SEARCH_HELP_URL):
                wx.MessageBox(f"Couldn't open a browser. Help on searching is at {SEARCH_HELP_URL}",
                              "Search GitHub", wx.OK | wx.ICON_INFORMATION, self)
            return
        event.Skip()

    def _show_qualifiers(self) -> None:
        """The qualifiers for what is being searched; the one chosen goes into
        the query where the cursor was."""
        kind = self.KINDS[self.kind_ctrl.GetSelection()][0]
        at = self.query_ctrl.GetInsertionPoint()
        dlg = SearchQualifiersDialog(self, kind)
        try:
            chosen = dlg.chosen if dlg.ShowModal() == wx.ID_OK else None
        finally:
            dlg.Destroy()
        if chosen is not None:
            text, at = search_help.insert_qualifier(self.query_ctrl.GetValue(), at, chosen)
            self.query_ctrl.SetValue(text)
            self.query_ctrl.SetInsertionPoint(at)
        self.query_ctrl.SetFocus()


class SearchQualifiersDialog(wx.Dialog):
    """Search ▸ Insert Qualifier (Alt+Q): GitHub's qualifiers for what is being
    searched, as a table of qualifier, meaning and example, with a filter.
    Enter puts the selected one into the query."""

    def __init__(self, parent: wx.Window, kind: str) -> None:
        what = "repositories" if kind == KIND_REPOS else "issues and pull requests"
        super().__init__(parent, title=f"Search Qualifiers for {what}",
                         style=wx.DEFAULT_DIALOG_STYLE | wx.RESIZE_BORDER)
        self.kind = kind
        self.chosen: search_help.Qualifier | None = None
        self.qualifiers = search_help.qualifiers_for(kind)
        self._shown: list = []
        outer = wx.BoxSizer(wx.VERTICAL)

        label = "&Filter"
        outer.Add(wx.StaticText(self, label=label), 0, wx.LEFT | wx.RIGHT | wx.TOP, 10)
        self.filter_ctrl = wx.TextCtrl(self)
        _name(self.filter_ctrl, label.replace("&", ""))
        outer.Add(self.filter_ctrl, 0, wx.EXPAND | wx.LEFT | wx.RIGHT, 10)

        label = "&Qualifiers"
        outer.Add(wx.StaticText(self, label=label), 0, wx.LEFT | wx.RIGHT | wx.TOP, 10)
        self.list = wx.ListCtrl(self, style=wx.LC_REPORT | wx.LC_SINGLE_SEL, size=(640, 300))
        _name(self.list, label.replace("&", ""))
        for i, (heading, width) in enumerate((("Qualifier", 170), ("Meaning", 300), ("Example", 220))):
            self.list.InsertColumn(i, heading, width=width)
        outer.Add(self.list, 1, wx.EXPAND | wx.LEFT | wx.RIGHT, 10)

        buttons = wx.BoxSizer(wx.HORIZONTAL)
        insert = wx.Button(self, wx.ID_OK, "&Insert into Search")
        insert.SetDefault()
        docs = wx.Button(self, label="Open GitHub Search &Documentation")
        close = wx.Button(self, wx.ID_CANCEL, "Close")
        for b in (insert, docs, close):
            buttons.Add(b, 0, wx.LEFT, 6)
        outer.Add(buttons, 0, wx.ALIGN_RIGHT | wx.ALL, 10)
        # Under the list on screen, last in tab order, for the same reason
        # as the Search dialog's examples (#60).
        notes = _reading_box(self, "&Notes", search_help.GENERAL_NOTE)
        outer.Insert(outer.GetItemCount() - 1, notes, 0, wx.EXPAND | wx.LEFT | wx.RIGHT | wx.TOP, 10)
        self.SetSizerAndFit(outer)

        self.filter_ctrl.Bind(wx.EVT_TEXT, lambda e: self._fill())
        self.list.Bind(wx.EVT_LIST_ITEM_ACTIVATED, lambda e: self._choose())
        self.Bind(wx.EVT_BUTTON, lambda e: self._choose(), id=wx.ID_OK)
        docs.Bind(wx.EVT_BUTTON, lambda e: webbrowser.open(search_help.DOCS[kind]))
        self._fill()
        wx.CallAfter(self.list.SetFocus)

    def _fill(self) -> None:
        self._shown = search_help.matching(self.qualifiers, self.filter_ctrl.GetValue())
        self.list.DeleteAllItems()
        for i, o in enumerate(self._shown):
            self.list.InsertItem(i, o.op)
            self.list.SetItem(i, 1, o.meaning)
            self.list.SetItem(i, 2, o.example)
        if self._shown:
            self.list.Select(0)
            self.list.Focus(0)

    def _choose(self) -> None:
        if not self.IsModal():
            return  # Enter on the list and the default button both ask
        row = self.list.GetFirstSelected()
        if row < 0 or row >= len(self._shown):
            wx.Bell()
            return
        self.chosen = self._shown[row]
        self.EndModal(wx.ID_OK)


class _DescribedAccessible(getattr(wx, "Accessible", object)):
    """Gives a control an accessible description that can change, for the
    screen reader to read when told it has (see CommandListDialog._notify).
    Everything else is left to the control's own accessibility."""

    def __init__(self, window: wx.Window) -> None:
        super().__init__(window)
        self.description = ""

    def GetDescription(self, childId):
        if childId == 0 and self.description:
            return (wx.ACC_OK, self.description)
        return (wx.ACC_NOT_IMPLEMENTED, "")


class CommandListDialog(wx.Dialog):
    """A filterable table of commands: Help ▸ Keyboard Shortcuts (#3), and
    the command palette (#27), where Enter runs the chosen command.

    The palette starts in the filter so you can type straight away, and Down
    moves into the list; the shortcuts table starts in the list, to read.
    """

    def __init__(self, parent: wx.Window, title: str, rows: list,
                 headings: tuple, cells, palette: bool = False) -> None:
        super().__init__(parent, title=title,
                         style=wx.DEFAULT_DIALOG_STYLE | wx.RESIZE_BORDER)
        self.rows = rows
        self.cells = cells  # Command -> the row's cells, in heading order
        self.palette = palette
        self.chosen: commands.Command | None = None
        self._shown: list = []
        outer = wx.BoxSizer(wx.VERTICAL)

        label = "&Find a command" if palette else "&Filter"
        outer.Add(wx.StaticText(self, label=label), 0, wx.LEFT | wx.RIGHT | wx.TOP, 10)
        self.filter_ctrl = wx.TextCtrl(self, style=wx.TE_PROCESS_ENTER)
        _name(self.filter_ctrl, label.replace("&", ""))
        outer.Add(self.filter_ctrl, 0, wx.EXPAND | wx.LEFT | wx.RIGHT, 10)
        # What the filter has found: on screen under it, and as the filter's
        # accessible description, which the screen reader reads when you
        # land on it and again after each pause in typing.
        self.summary = wx.StaticText(self, label="")
        outer.Add(self.summary, 0, wx.LEFT | wx.RIGHT | wx.TOP, 10)
        self._described = None
        # Windows only; VoiceOver waits for #54. A Mac's wx has wx.Accessible
        # too, but making one raises NotImplementedError, which stopped this
        # dialog opening there.
        if wx.Platform == "__WXMSW__":
            self._described = _DescribedAccessible(self.filter_ctrl)
            self.filter_ctrl.SetAccessible(self._described)
        self._notify_timer: wx.CallLater | None = None

        self._what = "Commands" if palette else "Shortcuts"
        self.list_label = wx.StaticText(self, label=f"&{self._what}")
        outer.Add(self.list_label, 0, wx.LEFT | wx.RIGHT | wx.TOP, 10)
        self.list = wx.ListCtrl(self, style=wx.LC_REPORT | wx.LC_SINGLE_SEL, size=(720, 380))
        for i, (heading, width) in enumerate(headings):
            self.list.InsertColumn(i, heading, width=width)
        outer.Add(self.list, 1, wx.EXPAND | wx.LEFT | wx.RIGHT, 10)

        buttons = wx.BoxSizer(wx.HORIZONTAL)
        if palette:
            run = wx.Button(self, wx.ID_OK, "&Run")
            run.SetDefault()
            buttons.Add(run, 0, wx.LEFT, 6)
        close = wx.Button(self, wx.ID_CANCEL, "Close")
        buttons.Add(close, 0, wx.LEFT, 6)
        outer.Add(buttons, 0, wx.ALIGN_RIGHT | wx.ALL, 10)
        self.SetSizerAndFit(outer)

        self.filter_ctrl.Bind(wx.EVT_TEXT, lambda e: self._on_text())
        self.filter_ctrl.Bind(wx.EVT_KEY_DOWN, self._on_filter_key)
        self.list.Bind(wx.EVT_KEY_DOWN, self._on_list_key)
        if palette:
            # The first match, whichever row the list is on: that is what
            # the summary says Enter runs.
            self.filter_ctrl.Bind(wx.EVT_TEXT_ENTER, lambda e: self._choose(first=True))
            self.list.Bind(wx.EVT_LIST_ITEM_ACTIVATED, lambda e: self._choose())
            self.Bind(wx.EVT_BUTTON, lambda e: self._choose(), id=wx.ID_OK)
        self._fill()
        wx.CallAfter((self.filter_ctrl if palette else self.list).SetFocus)

    def _on_text(self) -> None:
        self._fill()
        # Said once typing pauses, not on every key, so it doesn't talk
        # over the letters being echoed.
        if self._notify_timer is not None:
            self._notify_timer.Stop()
        self._notify_timer = wx.CallLater(self.NOTIFY_DELAY_MS, self._notify)

    NOTIFY_DELAY_MS = 350

    def _summary_text(self) -> str:
        """Nothing until something is typed: on opening, the dialog would
        otherwise read it twice, and "Enter runs" would name whatever
        happens to be first."""
        if not self.filter_ctrl.GetValue().strip():
            return ""
        return commands.summary(self._shown, self.palette)

    def _notify(self) -> None:
        """Typing has paused: show what the filter found, and tell the screen
        reader the filter's description has changed. NVDA reads a change to
        the focused control's description. It is only sent while the filter
        has focus, where it is about what you typed."""
        if not self.filter_ctrl:
            return  # typed, then Enter before the pause: the dialog is gone
        found = self._summary_text()
        # Here rather than on every key: a changing label can be read out.
        self.summary.SetLabel(found)
        if self._described is None:
            return
        self._described.description = found
        if wx.Window.FindFocus() is not self.filter_ctrl:
            return
        wx.Accessible.NotifyEvent(wx.ACC_EVENT_OBJECT_DESCRIPTIONCHANGE,
                                  self.filter_ctrl, wx.OBJID_CLIENT, wx.ACC_SELF)

    def _on_filter_key(self, event: wx.KeyEvent) -> None:
        """Down from the filter goes into the list, onto its first row."""
        if event.GetKeyCode() == wx.WXK_DOWN:
            if self._shown:
                self.list.SetFocus()
            else:
                wx.Bell()  # nothing matches; otherwise silent
            return
        event.Skip()

    def _on_list_key(self, event: wx.KeyEvent) -> None:
        """Up from the first row goes back to the filter."""
        if event.GetKeyCode() == wx.WXK_UP and self.list.GetFirstSelected() <= 0:
            self.filter_ctrl.SetFocus()
            return
        event.Skip()

    def _fill(self) -> None:
        self._shown = commands.matching(self.rows, self.filter_ctrl.GetValue())
        # How many match, in the list's name too: typing in the filter is
        # otherwise silent, and with none matching Down does nothing.
        n = len(self._shown)
        label = f"{self._what}, {n} matching" if n else f"{self._what}, none matching"
        self.list_label.SetLabel("&" + label)
        _name(self.list, label)
        self.list.DeleteAllItems()
        for i, c in enumerate(self._shown):
            for col, cell in enumerate(self.cells(c)):
                if col == 0:
                    self.list.InsertItem(i, cell)
                else:
                    self.list.SetItem(i, col, cell)
        if self._shown:
            self.list.Select(0)
            self.list.Focus(0)

    def _choose(self, first: bool = False) -> None:
        if not self.IsModal():
            return  # Enter on the list and the default button both ask
        row = 0 if first else self.list.GetFirstSelected()
        if row < 0 or row >= len(self._shown):
            wx.Bell()
            return
        self.chosen = self._shown[row]
        self.EndModal(wx.ID_OK)


class HiddenReposDialog(wx.Dialog):
    """File ▸ Hidden Repositories: the repositories removed from the list.
    Enter or Show Again puts the selected one back and stays open for the
    next; it closes itself when none are left."""

    def __init__(self, parent: wx.Window, names: list[str], show_again) -> None:
        super().__init__(parent, title="Hidden Repositories",
                         style=wx.DEFAULT_DIALOG_STYLE | wx.RESIZE_BORDER)
        self.show_again = show_again  # name -> None
        self._busy = False
        outer = wx.BoxSizer(wx.VERTICAL)
        label = "&Hidden repositories"
        outer.Add(wx.StaticText(self, label=label), 0, wx.LEFT | wx.RIGHT | wx.TOP, 10)
        self.list = wx.ListBox(self, choices=names, style=wx.LB_SINGLE, size=(420, 260))
        _name(self.list, label.replace("&", ""))
        self.list.SetSelection(0)
        outer.Add(self.list, 1, wx.EXPAND | wx.LEFT | wx.RIGHT, 10)
        buttons = wx.BoxSizer(wx.HORIZONTAL)
        show = wx.Button(self, label="&Show Again")
        show.SetDefault()
        close = wx.Button(self, wx.ID_CANCEL, "Close")
        for b in (show, close):
            buttons.Add(b, 0, wx.LEFT, 6)
        outer.Add(buttons, 0, wx.ALIGN_RIGHT | wx.ALL, 10)
        self.SetSizerAndFit(outer)
        show.Bind(wx.EVT_BUTTON, lambda e: self._show())
        self.list.Bind(wx.EVT_LISTBOX_DCLICK, lambda e: self._show())
        wx.CallAfter(self.list.SetFocus)

    def _show(self) -> None:
        # Enter can arrive as both the default button and the list's
        # double-click on some platforms; one keypress, one repository.
        if self._busy:
            return
        self._busy = True
        wx.CallAfter(setattr, self, "_busy", False)
        row = self.list.GetSelection()
        if row == wx.NOT_FOUND:
            wx.Bell()
            return
        self.show_again(self.list.GetString(row))
        self.list.Delete(row)
        if not self.list.GetCount():
            self.EndModal(wx.ID_OK)
            return
        self.list.SetSelection(min(row, self.list.GetCount() - 1))
        self.list.SetFocus()


class ColumnsDialog(wx.Dialog):
    """View ▸ Columns: which columns each kind of list shows, the
    order a screen reader reads them in, and whether their names are read
    too. Modelled on The Chat Place's Session List Columns and QuickMail's
    Message List Fields: the columns not shown, the ones shown in reading
    order, Add, Remove, Move Up, Move Down, Move to Top, Move to Bottom and
    Reset to Default, and a preview of a row. OK keeps every change; Cancel
    or Escape leaves them all.

    Keys as well as the buttons: Enter in Available adds, Delete (or
    Backspace, a Mac's Delete) in Shown removes, and Alt+Up, Alt+Down,
    Alt+Home and Alt+End in Shown move (Option on a Mac). Focus stays on
    the column that moved. Each action is said through ``say`` in
    ``LayoutEditor``'s words ("Author moved above Message") and shown under
    the lists; when there is nothing to do it beeps and says why. The rules
    are ``columns.LayoutEditor``'s."""

    def __init__(self, parent: wx.Window, column_sets: list[ColumnSet], current_id: str,
                 layouts: dict[str, list[str]], speak_labels: bool,
                 sample: dict[str, str] | None,
                 say: Callable[[str], bool] | None = None) -> None:
        """``layouts``: each set's columns as they are now. ``sample``: the
        values of a row in the current list, for the preview, or None.
        ``say``: tells the user what an action did; True if it was spoken."""
        super().__init__(parent, title="Columns",
                         style=wx.DEFAULT_DIALOG_STYLE | wx.RESIZE_BORDER)
        self._sets = column_sets
        self._layouts = layouts
        self._editors: dict[str, LayoutEditor] = {}
        self._current_id = current_id
        self._sample = sample
        self._say = say or (lambda text: False)
        outer = wx.BoxSizer(wx.VERTICAL)

        label = "&List to change"
        outer.Add(wx.StaticText(self, label=label), 0, wx.LEFT | wx.RIGHT | wx.TOP, 10)
        self.set_ctrl = wx.Choice(self, choices=[cs.name for cs in column_sets])
        _name(self.set_ctrl, label.replace("&", ""))
        ids = [cs.id for cs in column_sets]
        self.set_ctrl.SetSelection(ids.index(current_id) if current_id in ids else 0)
        outer.Add(self.set_ctrl, 0, wx.LEFT | wx.RIGHT, 10)

        lists = wx.BoxSizer(wx.HORIZONTAL)
        self.available = self._list_box(lists, "A&vailable columns")
        self.shown = self._list_box(lists, "&Shown columns, in the order they're read")
        outer.Add(lists, 1, wx.EXPAND | wx.LEFT | wx.RIGHT, 4)

        # What the last action did, on screen under the lists, as well as
        # said: it is the only place a refusal's reason shows when it isn't
        # spoken. Empty when the dialog opens, so nothing extra is read then.
        self.result = wx.StaticText(self, label="")
        outer.Add(self.result, 0, wx.EXPAND | wx.LEFT | wx.RIGHT | wx.BOTTOM, 10)

        # One line, next to what it describes: a screen reader reads a
        # one-line box whole on reaching it, a multi-line one a line at a time.
        label = "&Preview"
        outer.Add(wx.StaticText(self, label=label), 0, wx.LEFT | wx.RIGHT, 10)
        self.preview = wx.TextCtrl(self, style=wx.TE_READONLY, size=(560, -1))
        _name(self.preview, label.replace("&", ""))
        outer.Add(self.preview, 0, wx.EXPAND | wx.LEFT | wx.RIGHT | wx.BOTTOM, 10)

        row = wx.WrapSizer(wx.HORIZONTAL)
        actions = [
            ("&Add", self.add), ("&Remove", self.remove),
            ("Move &Up", lambda: self.move(-1)), ("Move &Down", lambda: self.move(1)),
            ("Move to &Top", lambda: self.move_to_end(top=True)),
            ("Move to &Bottom", lambda: self.move_to_end(top=False)),
            ("R&eset to Default", self.reset),
        ]
        # Always enabled, so the Tab order never changes; each beeps when
        # there is nothing it can do.
        for text, action in actions:
            button = wx.Button(self, label=text)
            button.Bind(wx.EVT_BUTTON, lambda e, act=action: act())
            row.Add(button, 0, wx.RIGHT | wx.BOTTOM, 6)
        outer.Add(row, 0, wx.LEFT | wx.RIGHT, 10)

        self.labels_ctrl = wx.CheckBox(self, label="Speak column &names (Full mode)")
        self.labels_ctrl.SetValue(speak_labels)
        outer.Add(self.labels_ctrl, 0, wx.LEFT | wx.RIGHT | wx.TOP, 10)

        buttons = wx.StdDialogButtonSizer()
        ok = wx.Button(self, wx.ID_OK, "OK")
        ok.SetDefault()
        buttons.AddButton(ok)
        buttons.AddButton(wx.Button(self, wx.ID_CANCEL, "Cancel"))
        buttons.Realize()
        outer.Add(buttons, 0, wx.EXPAND | wx.ALL, 10)
        self.SetSizerAndFit(outer)
        self.SetEscapeId(wx.ID_CANCEL)

        self.set_ctrl.Bind(wx.EVT_CHOICE, lambda e: self._fill(0, 0))
        self.labels_ctrl.Bind(wx.EVT_CHECKBOX, lambda e: self._show_preview())
        self.available.Bind(wx.EVT_LISTBOX_DCLICK, lambda e: self.add())
        self.shown.Bind(wx.EVT_LISTBOX_DCLICK, lambda e: self.remove())
        self.Bind(wx.EVT_CHAR_HOOK, self._on_char_hook)
        self._fill(0, 0)
        self.CentreOnParent()
        wx.CallAfter(self.shown.SetFocus)

    def _list_box(self, sizer: wx.BoxSizer, label: str) -> wx.ListBox:
        column = wx.BoxSizer(wx.VERTICAL)
        column.Add(wx.StaticText(self, label=label), 0, wx.BOTTOM, 4)
        box = wx.ListBox(self, style=wx.LB_SINGLE, size=(260, 240))
        _name(box, label.replace("&", ""))
        column.Add(box, 1, wx.EXPAND)
        sizer.Add(column, 1, wx.EXPAND | wx.ALL, 6)
        return box

    # ── State ────────────────────────────────────────────────────────

    @property
    def _set(self) -> ColumnSet:
        return self._sets[max(self.set_ctrl.GetSelection(), 0)]

    @property
    def _editor(self) -> LayoutEditor:
        cs = self._set
        if cs.id not in self._editors:
            self._editors[cs.id] = LayoutEditor(cs, self._layouts.get(cs.id))
        return self._editors[cs.id]

    def layouts(self) -> dict[str, list[str]]:
        """The lists whose columns changed, and their columns now."""
        return {set_id: list(ed.shown) for set_id, ed in self._editors.items()
                if ed.changed_from(self._layouts.get(set_id))}

    def speak_labels(self) -> bool:
        return self.labels_ctrl.GetValue()

    def _heading(self, col_id: str) -> str:
        return self._set.column(col_id).heading

    def _fill(self, shown_index: int | None = None, available_index: int | None = None) -> None:
        """Both lists again, each keeping its place or going to the given row."""
        if shown_index is None:
            shown_index = self.shown.GetSelection()
        if available_index is None:
            available_index = self.available.GetSelection()
        ed = self._editor
        self.shown.Set([self._heading(c) for c in ed.shown])
        self.shown.SetSelection(min(max(shown_index, 0), len(ed.shown) - 1))
        rest = ed.available()
        # An empty list reads as nothing at all to a screen reader.
        self.available.Set([self._heading(c) for c in rest] or ["Every column is shown"])
        self.available.SetSelection(min(max(available_index, 0), max(len(rest), 1) - 1))
        self._show_preview()
        # Refilled, the focused row is often the same row number as before,
        # which NVDA takes for no change; say its name has changed. Windows
        # only: on a Mac wx.Accessible exists but raises NotImplementedError.
        focus = wx.Window.FindFocus()
        if focus in (self.shown, self.available) and wx.Platform == "__WXMSW__":
            wx.Accessible.NotifyEvent(wx.ACC_EVENT_OBJECT_NAMECHANGE, focus,
                                      wx.OBJID_CLIENT, focus.GetSelection() + 1)

    def _show_preview(self) -> None:
        ed = self._editor
        text = ""
        if self._sample is not None and self._set.id == self._current_id:
            text = row_text(self._sample, self._set.defs(ed.shown), self.speak_labels())
            if not text:
                text = "This row has nothing in the columns shown."
        if not text:
            text = "Read in this order: " + ", ".join(self._heading(c) for c in ed.shown) + "."
        self.preview.ChangeValue(text)

    # ── Actions ──────────────────────────────────────────────────────

    def add(self) -> None:
        """Show the selected available column, at the end of the row; stay in
        Available for the next, or go to Shown when that was the last."""
        index = self.available.GetSelection()
        if not self._editor.add(index):
            self._refused()
            return
        self._fill(len(self._editor.shown) - 1, index)
        (self.available if self._editor.available() else self.shown).SetFocus()
        self._report()

    def remove(self) -> None:
        index = self.shown.GetSelection()
        self.shown.SetFocus()
        if not self._editor.remove(index):
            self._refused()
            return
        self._fill(index)
        self._report()

    def move(self, step: int) -> None:
        index = self.shown.GetSelection()
        self._move_to(index, index + step)

    def move_to_end(self, top: bool) -> None:
        self._move_to(self.shown.GetSelection(), 0 if top else len(self._editor.shown) - 1)

    def _move_to(self, index: int, target: int) -> None:
        self.shown.SetFocus()
        if not self._editor.move(index, target):
            self._refused()
            return
        # The one row taken out and put back: on Windows SetString deletes
        # and reinserts each row it touches, and the screen reader would hear
        # the column pushed aside before the one that moved.
        heading = self.shown.GetString(index)
        self.shown.Delete(index)
        self.shown.Insert(heading, target)
        self.shown.SetSelection(target)
        self._show_preview()
        self._report()

    def reset(self) -> None:
        self._editor.reset()
        self._fill(0, 0)
        self.shown.SetFocus()
        self._report()

    def _report(self) -> None:
        """What the last action did: shown under the lists, and said."""
        self.result.SetLabel(self._editor.said)
        self._say(self._editor.said)

    def _refused(self) -> None:
        """Nothing to do: a beep, and why."""
        wx.Bell()
        self._report()

    def _on_char_hook(self, event: wx.KeyEvent) -> None:
        key = event.GetKeyCode()
        focus = wx.Window.FindFocus()
        plain = not (event.ControlDown() or event.ShiftDown() or event.AltDown())
        if focus is self.available and plain and key in (wx.WXK_RETURN, wx.WXK_NUMPAD_ENTER):
            self.add()  # Enter in Available adds, rather than pressing OK
            return
        if focus is self.shown:
            if plain and key in (wx.WXK_DELETE, wx.WXK_NUMPAD_DELETE, wx.WXK_BACK):
                self.remove()
                return
            if event.AltDown() and not (event.ControlDown() or event.ShiftDown()):
                moves = {wx.WXK_UP: lambda: self.move(-1), wx.WXK_DOWN: lambda: self.move(1),
                         wx.WXK_HOME: lambda: self.move_to_end(True),
                         wx.WXK_END: lambda: self.move_to_end(False)}
                if key in moves:
                    moves[key]()
                    return
        event.Skip()


# ── Delete Repository dialog ────────────────────────────────────────────


class DeleteRepoDialog(wx.Dialog):
    """Confirm deleting a repository by typing its name, as github.com does.

    The warning is the dialog's text, read with its title when it opens.
    Delete stays unavailable until the box holds the repository's name;
    Cancel is the default, so Enter never deletes on its own: in the box,
    Enter goes to Delete once the name is right, and does nothing before.
    Tab passes over Delete while it is unavailable, so the moment it becomes
    available is said.
    """

    def __init__(self, parent: wx.Window, repo: str, archived: bool = False) -> None:
        super().__init__(parent, title="Delete Repository from GitHub")
        self.repo = repo
        outer = wx.BoxSizer(wx.VERTICAL)
        warning = (
            f"Delete {repo} from GitHub? This cannot be undone.\n\n"
            "Everything in it goes: its code, issues, pull requests, releases, wiki "
            "and Actions history. Its stars go too, and forks are no longer linked to it."
        )
        if not archived:
            warning += ("\n\nTo keep it but stop changes to it, cancel and choose "
                        "Archive Repository instead, which can be undone.")
        text = wx.StaticText(self, label=warning)
        text.Wrap(460)
        outer.Add(text, 0, wx.ALL, 10)

        label = f"&Type {repo} to confirm"
        outer.Add(wx.StaticText(self, label=label), 0, wx.LEFT | wx.RIGHT, 10)
        self.name_ctrl = wx.TextCtrl(self, style=wx.TE_PROCESS_ENTER)
        _name(self.name_ctrl, label.replace("&", ""))
        outer.Add(self.name_ctrl, 0, wx.EXPAND | wx.LEFT | wx.RIGHT, 10)

        buttons = wx.BoxSizer(wx.HORIZONTAL)
        self.delete_btn = wx.Button(self, wx.ID_OK, "&Delete")
        cancel = wx.Button(self, wx.ID_CANCEL, "Cancel")
        cancel.SetDefault()
        buttons.Add(self.delete_btn, 0, wx.RIGHT, 6)
        buttons.Add(cancel)
        outer.Add(buttons, 0, wx.ALIGN_RIGHT | wx.ALL, 10)
        self.SetSizerAndFit(outer)
        self.SetEscapeId(wx.ID_CANCEL)
        self.delete_btn.Disable()

        self.name_ctrl.Bind(wx.EVT_TEXT, lambda e: self._update())
        self.name_ctrl.Bind(wx.EVT_TEXT_ENTER, lambda e: self._on_enter())
        self.CentreOnParent()
        wx.CallAfter(self.name_ctrl.SetFocus)

    def matches(self) -> bool:
        return self.name_ctrl.GetValue().strip().lower() == self.repo.lower()

    def _update(self) -> None:
        was = self.delete_btn.IsEnabled()
        now = self.matches()
        self.delete_btn.Enable(now)
        # Tab passes over an unavailable button, so nothing else says
        # when Delete becomes available.
        if now and not was:
            announce.announce("The name matches. Delete is available.", announce.HINT)

    def _on_enter(self) -> None:
        if self.matches():
            self.delete_btn.SetFocus()
        else:
            wx.Bell()
            announce.announce(f"That doesn't match {self.repo} yet.", announce.RESULT)


# ── Pull request dialogs ────────────────────────────────────────────────


class ReviewDialog(wx.Dialog):
    """Approve, request changes, or comment, with an optional message.

    Labelled as the other dialogs. Ctrl+Enter submits from the message, as
    in New Issue, and Enter in it starts a new line.
    """

    KINDS = [("approve", "Approve"), ("request-changes", "Request changes"),
             ("comment", "Comment")]

    def __init__(self, parent: wx.Window, pr_label: str) -> None:
        super().__init__(parent, title="Review Pull Request",
                         style=wx.DEFAULT_DIALOG_STYLE | wx.RESIZE_BORDER, size=(560, 420))
        outer = wx.BoxSizer(wx.VERTICAL)
        outer.Add(wx.StaticText(self, label=f"Review {pr_label}"), 0, wx.ALL, 10)
        self.kind_ctrl = wx.RadioBox(self, label="Your review",
                                     choices=[name for _, name in self.KINDS],
                                     majorDimension=1, style=wx.RA_SPECIFY_COLS)
        outer.Add(self.kind_ctrl, 0, wx.EXPAND | wx.LEFT | wx.RIGHT, 10)
        label = "&Message (Markdown; needed to request changes or comment)"
        outer.Add(wx.StaticText(self, label=label), 0, wx.LEFT | wx.RIGHT | wx.TOP, 10)
        self.body_ctrl = wx.TextCtrl(self, style=wx.TE_MULTILINE)
        _name(self.body_ctrl, label.replace("&", ""))
        outer.Add(self.body_ctrl, 1, wx.EXPAND | wx.LEFT | wx.RIGHT, 10)
        outer.Add(self.CreateStdDialogButtonSizer(wx.OK | wx.CANCEL), 0, wx.ALIGN_RIGHT | wx.ALL, 10)
        ok = self.FindWindow(wx.ID_OK)
        if ok:
            ok.SetLabel("&Submit Review")
        self.SetSizer(outer)
        submit = wx.NewIdRef()
        self.Bind(wx.EVT_MENU, self._on_submit, id=submit)
        self.SetAcceleratorTable(wx.AcceleratorTable([
            (wx.ACCEL_CTRL, wx.WXK_RETURN, submit), (wx.ACCEL_CTRL, wx.WXK_NUMPAD_ENTER, submit),
        ]))
        self.Bind(wx.EVT_BUTTON, self._on_ok, id=wx.ID_OK)
        wx.CallAfter(self.kind_ctrl.SetFocus)

    def _valid(self) -> bool:
        kind, body = self.values()
        if kind != "approve" and not body:
            wx.MessageBox("Requesting changes or commenting needs a message.",
                          "Review Pull Request", wx.OK | wx.ICON_INFORMATION, self)
            self.body_ctrl.SetFocus()
            return False
        return True

    def _on_submit(self, event) -> None:
        if self._valid():
            self.EndModal(wx.ID_OK)

    def _on_ok(self, event) -> None:
        if self._valid():
            event.Skip()

    def values(self) -> tuple[str, str]:
        return self.KINDS[self.kind_ctrl.GetSelection()][0], self.body_ctrl.GetValue().strip()


class MergeDialog(wx.Dialog):
    """How to merge a pull request, offering only what the repository allows."""

    def __init__(self, parent: wx.Window, pr_label: str, methods: list[str]) -> None:
        super().__init__(parent, title="Merge Pull Request", style=wx.DEFAULT_DIALOG_STYLE)
        self._methods = methods
        names = dict(MERGE_METHODS)
        outer = wx.BoxSizer(wx.VERTICAL)
        outer.Add(wx.StaticText(self, label=f"Merge {pr_label}"), 0, wx.ALL, 10)
        self.method_ctrl = wx.RadioBox(self, label="Merge method", choices=[names[m] for m in methods],
                                       majorDimension=1, style=wx.RA_SPECIFY_COLS)
        outer.Add(self.method_ctrl, 0, wx.EXPAND | wx.LEFT | wx.RIGHT, 10)
        self.delete_ctrl = wx.CheckBox(self, label="&Delete the branch afterwards")
        outer.Add(self.delete_ctrl, 0, wx.ALL, 10)
        outer.Add(self.CreateStdDialogButtonSizer(wx.OK | wx.CANCEL), 0, wx.ALIGN_RIGHT | wx.ALL, 10)
        ok = self.FindWindow(wx.ID_OK)
        if ok:
            ok.SetLabel("&Merge")
        self.SetSizerAndFit(outer)
        self.SetMinSize((420, -1))
        wx.CallAfter(self.method_ctrl.SetFocus)

    def values(self) -> tuple[str, bool]:
        return self._methods[self.method_ctrl.GetSelection()], self.delete_ctrl.GetValue()


def format_checks(pr_label: str, checks: list) -> str:
    """A pull request's checks as text: a count, then each, failures first."""
    words = {"fail": "failed", "cancel": "cancelled", "pending": "running",
             "pass": "passed", "skipping": "skipped"}
    counts: dict[str, int] = {}
    for c in checks:
        counts[c.bucket] = counts.get(c.bucket, 0) + 1
    order = ["fail", "cancel", "pending", "pass", "skipping"]
    summary = ", ".join(f"{counts[b]} {words[b]}" for b in order if b in counts)
    lines = [f"Checks for {pr_label}", summary or "No checks have run.", ""]
    for c in checks:
        where = f"{c.workflow} / {c.name}" if c.workflow else c.name
        lines.append(f"{words.get(c.bucket, c.state.lower())}: {where}")
        if c.description:
            lines.append(f"    {c.description}")
        if c.link:
            lines.append(f"    {c.link}")
    return "\n".join(lines)


# ── New issue dialog ────────────────────────────────────────────────────


class ViewUserDialog(wx.Dialog):
    """View User (Ctrl+U): whose profile to open. An editable list, offering
    the people the selected item names ("alice — author"), the first chosen;
    or type any user name."""

    def __init__(self, parent: wx.Window, suggestions: list[tuple[str, str]]) -> None:
        super().__init__(parent, title="View User")
        outer = wx.BoxSizer(wx.VERTICAL)
        label = "&User name"
        outer.Add(wx.StaticText(self, label=label), 0, wx.LEFT | wx.RIGHT | wx.TOP, 10)
        choices = [f"{login} — {role}" if role else login for login, role in suggestions]
        self.user_ctrl = wx.ComboBox(self, value=choices[0] if choices else "",
                                     choices=choices, style=wx.CB_DROPDOWN)
        _name(self.user_ctrl, label.replace("&", ""))
        self.user_ctrl.SetMinSize((320, -1))
        outer.Add(self.user_ctrl, 0, wx.EXPAND | wx.ALL, 10)
        buttons = self.CreateStdDialogButtonSizer(wx.OK | wx.CANCEL)
        ok = self.FindWindow(wx.ID_OK)
        if ok:
            ok.SetLabel("&View")
            ok.SetDefault()
        outer.Add(buttons, 0, wx.ALIGN_RIGHT | wx.ALL, 10)
        self.SetSizerAndFit(outer)
        self.user_ctrl.SetFocus()
        self.user_ctrl.SelectAll()

    def login(self) -> str:
        """The user name chosen or typed, without its role or an @."""
        return login_from_choice(self.user_ctrl.GetValue())


def login_from_choice(text: str) -> str:
    """"alice — author" or "@alice" as "alice"."""
    return text.split(" — ", 1)[0].strip().lstrip("@").strip()


@contextlib.contextmanager
def _quiet_listbox(ctrl):
    """Hide an unfocused Windows wx.ListBox while mutating it so Win32's
    LB_SETCURSEL does not emit a spurious EVENT_OBJECT_FOCUS/SELECTION
    before a modal dialog closes or while focus is elsewhere (#134)."""
    hide = (wx.Platform == "__WXMSW__"
            and isinstance(ctrl, wx.ListBox)
            and ctrl.IsShown()
            and wx.Window.FindFocus() is not ctrl)
    if not hide:
        yield
        return
    parent = ctrl.GetParent()
    if parent is not None:
        parent.Freeze()
    try:
        ctrl.Hide()
        try:
            yield
        finally:
            ctrl.Show()
    finally:
        if parent is not None:
            parent.Thaw()


class ChecklistRows(wx.ListView):
    """A checklist's rows on Windows, with the calls of the list box it stands
    in for. Virtual, so a row is redrawn from ``_rows`` and no text changes
    for a screen reader to see: JAWS read a selected row twice however its
    text was rewritten (list box, frozen, or a list view's SetItemText)."""

    def __init__(self, parent: wx.Window, rows: list[str], size: tuple[int, int]) -> None:
        super().__init__(parent, size=size, style=wx.LC_REPORT | wx.LC_VIRTUAL
                         | wx.LC_SINGLE_SEL | wx.LC_NO_HEADER)
        self.InsertColumn(0, "", width=size[0])
        self._rows: list[str] = []
        self.Bind(wx.EVT_SIZE, self._on_size)
        self.Set(rows)

    def _on_size(self, event: wx.SizeEvent) -> None:
        self.fit_column()
        event.Skip()

    def OnGetItemText(self, item: int, column: int) -> str:
        return self._rows[item] if 0 <= item < len(self._rows) else ""

    def Set(self, rows: list[str]) -> None:
        self._rows = list(rows)
        self.SetItemCount(len(self._rows))
        self.Refresh()

    def GetSelection(self) -> int:
        """The selected row, or the focused one: unlike a list box, clicking
        below the rows leaves nothing selected."""
        row = self.GetFirstSelected()
        return row if row != wx.NOT_FOUND else self.GetFocusedItem()

    def fit_column(self) -> None:
        self.SetColumnWidth(0, self.GetClientSize().width)

    def SetSelection(self, row: int) -> None:
        # One change: selecting and then focusing it was read twice.
        both = wx.LIST_STATE_SELECTED | wx.LIST_STATE_FOCUSED
        self.SetItemState(row, both, both)
        self.EnsureVisible(row)

    def SetString(self, row: int, text: str) -> None:
        self._rows[row] = text
        self.RefreshItem(row)


class ChecklistDialog(wx.Dialog):
    """Set Labels, Set Assignees and Set Projects (#122): a list where each
    row says whether it is checked ("bug, checked"), Space to change one,
    and OK to save. The rules are ``checklist.Checklist``'s.

    The state is in the row's text rather than a CheckListBox's box: JAWS
    says a native box's state on Space but not on arrowing to the row. Space
    changes the row without the screen reader seeing it (``ChecklistRows``;
    VoiceOver isn't told of a list box's change either), so what it did is
    said once, through ``say``; the summary under the list shows what is
    checked. ``say_later`` is for words that have to wait until the row has
    been read."""

    def __init__(self, parent: wx.Window, title: str, prompt: str, model: Checklist,
                 say: Callable[[str], bool] | None = None, new_label: str = "",
                 new_prompt: str = "", note: str = "", same_as=None,
                 say_later: Callable[[str], object] | None = None,
                 before_close: Callable[[], object] | None = None) -> None:
        """``new_label`` ("&New Label…") adds a button that asks for a name
        (``new_prompt``) and adds it checked, to be created on save; without
        it, nothing can be added. With nothing listed, focus starts on it,
        and ``note`` (why there is nothing) is shown under the prompt and
        said as the box opens. ``same_as(typed)`` names the rows a typed
        name already means, when they read differently from it.
        ``before_close`` runs on saving, while the box is still open: a list
        behind it changed then is read once as focus returns, not again as
        it changes."""
        super().__init__(parent, title=title, style=wx.DEFAULT_DIALOG_STYLE | wx.RESIZE_BORDER)
        self.model = model
        self._say = say or (lambda text: False)
        self._say_later = say_later or self._say
        self._before_close = before_close
        self._new_prompt = new_prompt
        self._same_as = same_as or (lambda typed: [])
        outer = wx.BoxSizer(wx.VERTICAL)
        label = "&" + prompt.replace("&", "&&")
        text = wx.StaticText(self, label=label)
        text.Wrap(420)
        outer.Add(text, 0, wx.LEFT | wx.RIGHT | wx.TOP, 10)
        if wx.Platform == "__WXMSW__":
            self.list = ChecklistRows(self, model.rows(), (420, 280))
            self.list.Bind(wx.EVT_LIST_ITEM_ACTIVATED, lambda e: self.toggle())
        else:
            self.list = wx.ListBox(self, choices=model.rows(), style=wx.LB_SINGLE,
                                   size=(420, 280))
            self.list.Bind(wx.EVT_LISTBOX_DCLICK, lambda e: self.toggle())
        _name(self.list, prompt)
        self.note = None
        if note:
            # Made after the list, though shown above it: Windows names a list
            # from the text made just before it, which has to be the prompt.
            self.note = wx.StaticText(self, label=note.replace("&", "&&"))
            self.note.Wrap(420)
            outer.Add(self.note, 0, wx.LEFT | wx.RIGHT | wx.TOP, 10)
        if len(model):
            self.list.SetSelection(0)
        outer.Add(self.list, 1, wx.EXPAND | wx.ALL, 10)
        self.summary = wx.StaticText(self, label=model.summary())
        outer.Add(self.summary, 0, wx.EXPAND | wx.LEFT | wx.RIGHT, 10)
        self.new_button = None
        if new_label:
            self.new_button = wx.Button(self, label=new_label)
            self.new_button.Bind(wx.EVT_BUTTON, lambda e: self.add_new())
            outer.Add(self.new_button, 0, wx.LEFT | wx.RIGHT | wx.TOP, 10)
        buttons = wx.StdDialogButtonSizer()
        ok = wx.Button(self, wx.ID_OK, "&Save")
        ok.SetDefault()
        ok.Bind(wx.EVT_BUTTON, lambda e: self._finish())
        buttons.AddButton(ok)
        buttons.AddButton(wx.Button(self, wx.ID_CANCEL, "Cancel"))
        buttons.Realize()
        outer.Add(buttons, 0, wx.EXPAND | wx.ALL, 10)
        self.SetSizerAndFit(outer)
        if isinstance(self.list, ChecklistRows):
            self.list.fit_column()  # no size event comes if the fit changes nothing
        self.SetEscapeId(wx.ID_CANCEL)
        self.list.Bind(wx.EVT_CHAR_HOOK, self._on_list_key)
        self.CentreOnParent()
        # An empty list reads as nothing at all; start where something can be done.
        first = self.list if len(model) or self.new_button is None else self.new_button
        wx.CallAfter(first.SetFocus)
        if note:
            # Focus lands on the button, and a screen reader may read only
            # that; the reason the list is empty is said behind it.
            wx.CallLater(400, announce.announce, note, announce.STATUS, False, True)

    def add_new(self) -> None:
        was_on_list = wx.Window.FindFocus() is self.list
        dlg = wx.TextEntryDialog(self, self._new_prompt, self.GetTitle())
        result: list[tuple[int, str, list[str], str]] = []

        def apply(name: str) -> None:
            same = self._same_as(name)
            if len(same) > 1:
                result.append((len(self.model), "", same, name))
                return
            rows_before = len(self.model)
            row, said = self.model.add(same[0] if same else name)
            if len(self.model) == rows_before:
                self.list.SetString(row, self.model.row(row))
            else:
                self.list.Set(self.model.rows())
            self.list.SetSelection(row)
            self.summary.SetLabel(self.model.summary())
            if self.note is not None:
                self.note.SetLabel("")  # no longer true
            result.append((rows_before, said, same, name))

        def on_ok(event: wx.CommandEvent) -> None:
            # Update and select the row while the name box is still open: once
            # it closes, focus returns straight to that row in one event,
            # instead of returning to the old row and then moving (#134).
            name = dlg.GetValue()
            if not result and name.strip():
                apply(name)
            event.Skip()

        if hasattr(dlg, "Bind"):
            dlg.Bind(wx.EVT_BUTTON, on_ok, id=wx.ID_OK)
        try:
            if dlg.ShowModal() != wx.ID_OK or not dlg.GetValue().strip():
                return
            if not result:
                apply(dlg.GetValue())
        finally:
            dlg.Destroy()
        rows_before, said, same, name = result[0]
        if len(same) > 1:
            self._say_later(f"There are {len(same)} called {name.strip()}; "
                            "check the one you want.")
            if wx.Platform != "__WXMSW__" or not was_on_list:
                self.list.SetFocus()
            return
        # The row is read as it's selected or focused ("triage, checked, new"),
        # so that isn't said too. "Already listed" isn't in the row, so it is
        # said once the row has been read. VoiceOver isn't told of a selection
        # made here, so on a Mac it's said if focus won't move to read it.
        if len(self.model) == rows_before:
            self._say_later(said)
        elif wx.Platform != "__WXMSW__" and was_on_list:
            self._say(said)
        if wx.Platform != "__WXMSW__" or not was_on_list:
            self.list.SetFocus()

    def _on_list_key(self, event: wx.KeyEvent) -> None:
        key = event.GetKeyCode()
        if key == wx.WXK_SPACE and not event.HasAnyModifiers():
            self.toggle()
            return
        if (wx.Platform == "__WXMSW__" and key in (wx.WXK_RETURN, wx.WXK_NUMPAD_ENTER)
                and not event.HasAnyModifiers()):
            self._finish()  # a list view keeps Enter from the Save button
            return
        event.Skip()

    def _finish(self) -> None:
        if self._before_close is not None:
            self._before_close()
        self.EndModal(wx.ID_OK)

    def toggle(self) -> None:
        row = self.list.GetSelection()
        if row == wx.NOT_FOUND:
            wx.Bell()
            return
        said = self.model.toggle(row)
        self.list.SetString(row, self.model.row(row))  # keeps the row selected
        self.summary.SetLabel(self.model.summary())
        self._say(said)  # the only reading: the change itself isn't read


# The Permission Needed box's buttons (#129). On a Mac, Escape only works on
# a button called Cancel (NSAlert), so the third one keeps that name there.
PERMISSION_COPY, PERMISSION_ALL = "&Copy Command", "&All Permissions…"
PERMISSION_CLOSE = "Cancel" if sys.platform == "darwin" else "Close"


def copy_text(text: str) -> bool:
    """Put ``text`` on the clipboard, left there after GHManage quits."""
    clip = wx.TheClipboard
    if not clip.Open():
        return False
    try:
        if not clip.SetData(wx.TextDataObject(text)):
            return False
        clip.Flush()
        return True
    finally:
        clip.Close()


def terminal_command(args: list[str]) -> str:
    """The Windows command line that runs ``args`` in a console that stays
    open: ``cmd /s /k "<command>"``, the whole command quoted once, so a
    path with spaces or an & in it (a "R&D" profile folder) survives cmd's
    own parsing."""
    special = set(' &|<>^()%!,;="')
    parts = [f'"{a}"' if i == 0 or special & set(a) else a for i, a in enumerate(args)]
    return 'cmd.exe /s /k "' + " ".join(parts) + '"'


def run_in_terminal(args: list[str]) -> bool:
    """Open a terminal window running ``args`` (gh auth refresh, which
    shows a one-time code and waits). True if one opened."""
    try:
        if sys.platform == "win32":
            subprocess.Popen(terminal_command(args),
                             creationflags=getattr(subprocess, "CREATE_NEW_CONSOLE", 0))
            return True
        if sys.platform == "darwin":
            # A .command file opened with Terminal, not Apple events: a signed
            # app without the Apple-events entitlement can't script Terminal.
            import shlex
            fd, path = tempfile.mkstemp(prefix="ghmanage-", suffix=".command")
            with os.fdopen(fd, "w", encoding="utf-8") as f:
                f.write("#!/bin/sh\n" + " ".join(shlex.quote(a) for a in args) + "\n")
            os.chmod(path, 0o700)
            return subprocess.run(["open", "-a", "Terminal", path], timeout=20).returncode == 0
    except (OSError, subprocess.SubprocessError):
        return False
    return False


class PermissionsDialog(wx.Dialog):
    """Help ▸ GitHub Permissions (#129): every permission GHManage can use
    beyond gh's sign-in, what each is for and whether gh has it, and one
    command for the missing ones: copied, or run in a terminal. Deleting
    repositories is left out unless checked; it isn't one to grant by the
    way. The text is a read-only box, read a line at a time.

    ``recheck`` runs off the UI thread (it asks GitHub); the box stays
    usable meanwhile and says the result when it is in."""

    def __init__(self, parent: wx.Window, state, say: Callable[[str], bool] | None = None,
                 recheck: Callable[[], object] | None = None) -> None:
        super().__init__(parent, title="GitHub Permissions",
                         style=wx.DEFAULT_DIALOG_STYLE | wx.RESIZE_BORDER)
        self._state = state
        self._say = say or (lambda text: False)
        self._recheck = recheck
        self._checking = False
        outer = wx.BoxSizer(wx.VERTICAL)
        label = "&Permissions GHManage can use"
        outer.Add(wx.StaticText(self, label=label), 0, wx.LEFT | wx.RIGHT | wx.TOP, 10)
        self.text = wx.TextCtrl(self, style=wx.TE_MULTILINE | wx.TE_READONLY, size=(560, 220))
        _name(self.text, label.replace("&", ""))
        outer.Add(self.text, 1, wx.EXPAND | wx.ALL, 10)
        self.optional = wx.CheckBox(self, label="Include permission to &delete repositories")
        outer.Add(self.optional, 0, wx.LEFT | wx.RIGHT, 10)
        label = "Co&mmand to add the missing permissions"
        outer.Add(wx.StaticText(self, label=label), 0, wx.LEFT | wx.RIGHT | wx.TOP, 10)
        self.command = wx.TextCtrl(self, style=wx.TE_READONLY)
        _name(self.command, label.replace("&", ""))
        outer.Add(self.command, 0, wx.EXPAND | wx.LEFT | wx.RIGHT, 10)
        row = wx.BoxSizer(wx.HORIZONTAL)
        self.buttons = {}
        # Always enabled, so the Tab order never changes; each says why when
        # there is nothing it can do.
        for key, text, action in (("copy", "&Copy Command", self.copy),
                                  ("run", "&Run in a Terminal", self.run),
                                  ("check", "Check &Again", self.check_again)):
            button = wx.Button(self, label=text)
            button.Bind(wx.EVT_BUTTON, lambda e, act=action: act())
            row.Add(button, 0, wx.RIGHT, 6)
            self.buttons[key] = button
        row.Add(wx.Button(self, wx.ID_CANCEL, "Close"), 0)
        outer.Add(row, 0, wx.ALL, 10)
        self.SetSizerAndFit(outer)
        self.SetEscapeId(wx.ID_CANCEL)
        self.optional.Bind(wx.EVT_CHECKBOX, lambda e: self._fill())
        self._fill()
        self.CentreOnParent()
        wx.CallAfter(self.text.SetFocus)

    def _command(self) -> str:
        return permissions.refresh_command(self._state, self.optional.GetValue())

    def _cant(self) -> str:
        """Why there is no command, said by Copy and Run."""
        if self._state.error:
            return "gh can't be asked; the box says why."
        if self._state.token_var:
            return (f"gh uses the token in {self._state.token_var}; its permissions are "
                    "changed on GitHub, not with a command.")
        return "gh has every permission GHManage uses; there is nothing to add."

    def _fill(self) -> None:
        self.text.ChangeValue(permissions.summary(self._state, self.optional.GetValue()))
        self.text.SetInsertionPoint(0)
        self.command.ChangeValue(self._command() or "None needed.")

    def copy(self) -> None:
        cmd = self._command()
        if not cmd:
            self._say(self._cant())
            return
        self._say("Command copied." if copy_text(cmd) else "Couldn't copy to the clipboard.")

    def run(self) -> None:
        if not self._command():
            self._say(self._cant())
            return
        scopes = [p.scope for p in permissions.missing(self._state.scopes,
                                                       self.optional.GetValue())]
        args = [gh_data._find_gh(), "auth", "refresh", "-h", "github.com", "-s", ",".join(scopes)]
        if run_in_terminal(args):
            self._say("A terminal is open running the command. There, press Enter, sign in "
                      "on GitHub with the code it shows, then come back and choose Check Again.")
        else:
            self._say("Couldn't open a terminal. Copy the command and run it yourself.")

    def check_again(self) -> None:
        if self._recheck is None or self._checking:
            return
        self._checking = True
        self._say("Checking…")

        def worker() -> None:
            state = self._recheck()
            wx.CallAfter(self._checked, state)

        threading.Thread(target=worker, daemon=True).start()

    def _checked(self, state) -> None:
        self._checking = False
        if not self:  # closed meanwhile
            return
        self._state = state
        self._fill()
        need = permissions.missing(state.scopes, self.optional.GetValue())
        if state.error:
            said = f"Couldn't ask GitHub: {state.error}"
        elif state.scopes is None or not need:
            said = "gh has every permission GHManage uses." if not need else \
                "GitHub doesn't say which permissions gh has."
        else:
            said = f"Still missing: {', '.join(p.scope for p in need)}."
        # Focus stays on Check Again: moving it would read the box over this.
        self._say(said)


class NewIssueDialog(wx.Dialog):
    """Title and body for a new issue.

    Same labelling discipline as the other dialogs: a StaticText before each
    field and a matching SetName. The body is plain multi-line text, written
    in Markdown as on github.com. In it Enter starts a new line, so Ctrl+Enter
    (Cmd+Enter on a Mac) creates the issue from anywhere in the dialog; Tab
    still moves between the fields. Enter in the title moves to the body.
    """

    DIALOG_TITLE = "New Issue"
    NEEDS_TITLE = "An issue needs a title."
    # Not "&Create": the stock Cancel button already has Alt+C.
    OK_LABEL = "C&reate Issue"

    def _intro(self, repo: str) -> str:
        return f"Create an issue in {repo}"

    def _add_extra_fields(self, outer: wx.Sizer) -> None:
        """Between the description and the buttons, for a dialog that has more."""

    def __init__(self, parent: wx.Window, repo: str, title: str = "", body: str = "") -> None:
        super().__init__(
            parent,
            title=self.DIALOG_TITLE,
            style=wx.DEFAULT_DIALOG_STYLE | wx.RESIZE_BORDER,
            size=(620, 480),
        )
        outer = wx.BoxSizer(wx.VERTICAL)
        outer.Add(wx.StaticText(self, label=self._intro(repo)), 0, wx.ALL, 10)

        # The & marks Alt+T and Alt+D on Windows; the accessible name is the
        # label without it.
        label = "&Title (required)"
        outer.Add(wx.StaticText(self, label=label), 0, wx.LEFT | wx.RIGHT, 10)
        # Enter in the title goes on to the description, as a person filling
        # in the form expects, rather than filing an issue with no body.
        self.title_ctrl = wx.TextCtrl(self, value=title, style=wx.TE_PROCESS_ENTER)
        _name(self.title_ctrl, label.replace("&", ""))
        self.title_ctrl.Bind(wx.EVT_TEXT_ENTER, lambda e: self.body_ctrl.SetFocus())
        outer.Add(self.title_ctrl, 0, wx.EXPAND | wx.LEFT | wx.RIGHT | wx.BOTTOM, 10)

        label = "&Description (Markdown, optional)"
        outer.Add(wx.StaticText(self, label=label), 0, wx.LEFT | wx.RIGHT, 10)
        self.body_ctrl = wx.TextCtrl(self, value=body, style=wx.TE_MULTILINE)
        _name(self.body_ctrl, label.replace("&", ""))
        outer.Add(self.body_ctrl, 1, wx.EXPAND | wx.LEFT | wx.RIGHT, 10)
        self._add_extra_fields(outer)

        buttons = self.CreateStdDialogButtonSizer(wx.OK | wx.CANCEL)
        ok = self.FindWindow(wx.ID_OK)
        if ok:
            ok.SetLabel(self.OK_LABEL)
        outer.Add(buttons, 0, wx.ALIGN_RIGHT | wx.ALL, 10)
        self.SetSizer(outer)
        self.SetMinSize((420, 320))

        submit = wx.NewIdRef()
        self.Bind(wx.EVT_MENU, self._on_submit, id=submit)
        self.SetAcceleratorTable(wx.AcceleratorTable([
            (wx.ACCEL_CTRL, wx.WXK_RETURN, submit),
            (wx.ACCEL_CTRL, wx.WXK_NUMPAD_ENTER, submit),
        ]))
        self.Bind(wx.EVT_BUTTON, self._on_ok, id=wx.ID_OK)
        # After the dialog is up: focus set during construction can be lost
        # to the dialog's own default-button handling on some platforms.
        wx.CallAfter(self.title_ctrl.SetFocus)
        wx.CallAfter(self.title_ctrl.SetInsertionPointEnd)

    def _on_submit(self, event: wx.CommandEvent) -> None:
        if self._valid():
            self.EndModal(wx.ID_OK)

    def _on_ok(self, event: wx.CommandEvent) -> None:
        if self._valid():
            event.Skip()

    def _valid(self) -> bool:
        if self.title_ctrl.GetValue().strip():
            return True
        wx.MessageBox(self.NEEDS_TITLE, self.DIALOG_TITLE,
                      wx.OK | wx.ICON_INFORMATION, self)
        self.title_ctrl.SetFocus()
        return False

    def values(self) -> tuple[str, str]:
        """(title, body). The body is kept as typed, apart from trailing space."""
        return self.title_ctrl.GetValue().strip(), self.body_ctrl.GetValue().rstrip()


class NewPullRequestDialog(NewIssueDialog):
    """Title, body and whether it is a draft, for a pull request from a
    comparison. The same form as New Issue, Ctrl+Enter included."""

    DIALOG_TITLE = "New Pull Request"
    NEEDS_TITLE = "A pull request needs a title."
    OK_LABEL = "C&reate Pull Request"

    def __init__(self, parent: wx.Window, repo: str, base: str, head: str,
                 title: str = "", body: str = "", draft: bool = False) -> None:
        self._refs = (base, head)
        self._draft_at_start = draft
        super().__init__(parent, repo, title, body)

    def _intro(self, repo: str) -> str:
        base, head = self._refs
        return f"Create a pull request in {repo}, from {head} into {base}"

    def _add_extra_fields(self, outer: wx.Sizer) -> None:
        self.draft_ctrl = wx.CheckBox(self, label="Create as a dr&aft")
        self.draft_ctrl.SetValue(self._draft_at_start)
        outer.Add(self.draft_ctrl, 0, wx.LEFT | wx.RIGHT | wx.TOP, 10)

    def pull_values(self) -> tuple[str, str, bool]:
        """(title, body, draft)."""
        title, body = self.values()
        return title, body, self.draft_ctrl.GetValue()


class EditItemDialog(NewIssueDialog):
    """Edit Title and Description (#122): the New Issue form, filled in with
    the issue's or pull request's title and description."""

    NEEDS_TITLE = "A title is required."
    OK_LABEL = "&Save"

    def __init__(self, parent: wx.Window, repo: str, item: Item, title: str,
                 body: str) -> None:
        self._item = item
        self.DIALOG_TITLE = f"Edit #{item.number}"
        super().__init__(parent, repo, title, body)

    def _intro(self, repo: str) -> str:
        kind = "pull request" if self._item.is_pr else "issue"
        return f"Edit {kind} #{self._item.number} in {repo}"


class CompareDialog(wx.Dialog):
    """Which two things to compare. Each field lists the branches and tags and
    can be typed in, for a commit's SHA or another owner's OWNER:BRANCH. Enter
    compares, from either field; a mistake keeps the dialog open as it is."""

    def __init__(self, parent: wx.Window, repo: str, refs: list[str],
                 base: str, head: str) -> None:
        super().__init__(parent, title="Compare Branches",
                         style=wx.DEFAULT_DIALOG_STYLE | wx.RESIZE_BORDER)
        outer = wx.BoxSizer(wx.VERTICAL)
        outer.Add(wx.StaticText(
            self, label=f"Compare two branches, tags or commits in {repo}"), 0, wx.ALL, 10)
        self.base_ctrl = self._field(outer, "&Base, to compare from", refs, base)
        self.head_ctrl = self._field(outer, "&Head, to compare to", refs, head)
        swap = wx.Button(self, label="S&wap Base and Head")
        swap.Bind(wx.EVT_BUTTON, self._on_swap)
        outer.Add(swap, 0, wx.ALL, 10)

        buttons = self.CreateStdDialogButtonSizer(wx.OK | wx.CANCEL)
        ok = self.FindWindow(wx.ID_OK)
        if ok:
            ok.SetLabel("Com&pare")
        outer.Add(buttons, 0, wx.ALIGN_RIGHT | wx.ALL, 10)
        self.SetSizerAndFit(outer)
        self.SetMinSize((max(self.GetSize().width, 520), self.GetSize().height))
        self.Bind(wx.EVT_BUTTON, self._on_ok, id=wx.ID_OK)
        # The one that needs filling in, or else the first, ready for Enter.
        start = self.base_ctrl if not base or head else self.head_ctrl
        wx.CallAfter(start.SetFocus)
        # Selected, so typing replaces what is there rather than adding to it.
        wx.CallAfter(start.SelectAll)

    def _field(self, outer: wx.Sizer, label: str, refs: list[str], value: str) -> wx.ComboBox:
        outer.Add(wx.StaticText(self, label=label), 0, wx.LEFT | wx.RIGHT, 10)
        ctrl = wx.ComboBox(self, value=value, choices=refs, style=wx.CB_DROPDOWN)
        _name(ctrl, label.replace("&", ""))
        outer.Add(ctrl, 0, wx.EXPAND | wx.LEFT | wx.RIGHT | wx.BOTTOM, 10)
        return ctrl

    def _on_swap(self, event: wx.CommandEvent) -> None:
        base, head = self.values()
        self.base_ctrl.SetValue(head)
        self.head_ctrl.SetValue(base)
        announce.announce(f"Base is now {head or 'empty'}, head is {base or 'empty'}.",
                          announce.STATUS)

    def _on_ok(self, event: wx.CommandEvent) -> None:
        base, head = self.values()
        problem, field = compare_choice_problem(base, head), self.base_ctrl
        if problem:
            if base and (not head or base == head):
                field = self.head_ctrl
            wx.MessageBox(problem, "Compare Branches", wx.OK | wx.ICON_INFORMATION, self)
            field.SetFocus()
            field.SelectAll()
            return
        event.Skip()

    def values(self) -> tuple[str, str]:
        """(base, head)."""
        return self.base_ctrl.GetValue().strip(), self.head_ctrl.GetValue().strip()


# ── Report a Bug ────────────────────────────────────────────────────────


class BugReportDialog(wx.Dialog):
    """Help ▸ Report a Bug…: a bug or a suggestion, with a preview of exactly
    what is sent (bugreport.Report.preview).

    Send files it through the relay in the background. Filed, focus moves to
    Open Issue and the number is said after it. Not filed (no relay key in
    this build, or no answer), the report goes on the clipboard, the form says
    so, and focus moves to a button for GitHub's new issue page; the browser
    opens only when that is pressed, so the message isn't lost behind it.

    Send stays enabled while sending and presses are ignored: disabling the
    focused button would leave focus nowhere. Cancel says "Still sending…"
    then. Escape or Cancel asks before throwing away anything typed.
    """

    def __init__(self, parent: wx.Window, system_text: str,
                 attachments: list | None = None, title: str = "",
                 relay: tuple[str, str] | None = None,
                 send: Callable = bugreport.send) -> None:
        super().__init__(parent, title="Report a Bug",
                         style=wx.DEFAULT_DIALOG_STYLE | wx.RESIZE_BORDER,
                         size=(660, 760))
        self._system_text = system_text
        self._attachments = list(attachments or [])
        self._relay = relay if relay is not None else bugreport.relay_config()
        self._send = send
        self.sending = False
        self.sent = False
        self.issue_url = ""
        self._initial_title = title

        outer = wx.BoxSizer(wx.VERTICAL)

        def labelled(label: str, ctrl_factory) -> tuple[wx.StaticText, wx.Window]:
            text = wx.StaticText(self, label=label)
            outer.Add(text, 0, wx.LEFT | wx.RIGHT | wx.TOP, 10)
            ctrl = ctrl_factory()
            _name(ctrl, label.replace("&", ""))
            return text, ctrl

        _, self.kind_ctrl = labelled(
            "&Kind", lambda: wx.Choice(self, choices=[bugreport.KIND_NAMES[k] for k in bugreport.KINDS]))
        self.kind_ctrl.SetSelection(0)
        outer.Add(self.kind_ctrl, 0, wx.LEFT | wx.RIGHT, 10)

        _, self.title_ctrl = labelled(
            "&Title (required)", lambda: wx.TextCtrl(self, value=title, style=wx.TE_PROCESS_ENTER))
        self.title_ctrl.SetMaxLength(bugreport.LONGEST_TITLE)
        outer.Add(self.title_ctrl, 0, wx.EXPAND | wx.LEFT | wx.RIGHT, 10)

        self.field_labels: list[wx.StaticText] = []
        self.field_ctrls: list[wx.TextCtrl] = []
        for label, _ in bugreport.FIELDS[bugreport.BUG]:
            text, ctrl = labelled(label, lambda: wx.TextCtrl(self, style=wx.TE_MULTILINE, size=(-1, 70)))
            ctrl.SetMaxLength(bugreport.LONGEST_ANSWER)
            outer.Add(ctrl, 1, wx.EXPAND | wx.LEFT | wx.RIGHT, 10)
            self.field_labels.append(text)
            self.field_ctrls.append(ctrl)
        # Enter in the title goes on to the next box, as in New Issue.
        self.title_ctrl.Bind(wx.EVT_TEXT_ENTER, lambda e: self.field_ctrls[0].SetFocus())

        _, self.contact_ctrl = labelled(
            "Co&ntact, optional and public: an email address or GitHub name",
            lambda: wx.TextCtrl(self))
        self.contact_ctrl.SetMaxLength(bugreport.LONGEST_CONTACT)
        outer.Add(self.contact_ctrl, 0, wx.EXPAND | wx.LEFT | wx.RIGHT, 10)

        self.system_check = wx.CheckBox(self, label="Include s&ystem information")
        self.system_check.SetValue(True)
        outer.Add(self.system_check, 0, wx.LEFT | wx.RIGHT | wx.TOP, 10)

        self.attach_check = None
        if self._attachments:
            label = bugreport.Report(attachments=self._attachments).attachments_label
            self.attach_check = wx.CheckBox(self, label="&" + label)
            self.attach_check.SetValue(True)
            outer.Add(self.attach_check, 0, wx.LEFT | wx.RIGHT | wx.TOP, 10)

        # A focusable read-only box, never a live region: nothing is said
        # while typing, and all of it can be read before sending.
        _, self.preview_ctrl = labelled(
            "Pre&view: exactly what will be sent, publicly",
            lambda: wx.TextCtrl(self, style=wx.TE_MULTILINE | wx.TE_READONLY, size=(-1, 140)))
        outer.Add(self.preview_ctrl, 2, wx.EXPAND | wx.LEFT | wx.RIGHT, 10)

        self.message = wx.StaticText(self, label="")
        outer.Add(self.message, 0, wx.EXPAND | wx.LEFT | wx.RIGHT | wx.TOP, 10)

        buttons = wx.BoxSizer(wx.HORIZONTAL)
        self.send_button = wx.Button(self, label="&Send")
        self.open_issue_button = wx.Button(self, label="&Open Issue")
        self.page_button = wx.Button(self, label="Open &GitHub's New Issue Page")
        self.cancel_button = wx.Button(self, wx.ID_CANCEL, label="Cancel")
        for b in (self.send_button, self.open_issue_button, self.page_button, self.cancel_button):
            buttons.Add(b, 0, wx.LEFT, 8)
        self.open_issue_button.Hide()
        self.page_button.Hide()
        outer.Add(buttons, 0, wx.ALIGN_RIGHT | wx.ALL, 10)
        self.SetSizer(outer)
        self.SetMinSize((480, 600))

        for ctrl in (self.title_ctrl, self.contact_ctrl, *self.field_ctrls):
            ctrl.Bind(wx.EVT_TEXT, lambda e: self._refresh_preview())
        self.kind_ctrl.Bind(wx.EVT_CHOICE, lambda e: self._on_kind())
        for check in (self.system_check, self.attach_check):
            if check:
                check.Bind(wx.EVT_CHECKBOX, lambda e: self._refresh_preview())
        self.send_button.Bind(wx.EVT_BUTTON, lambda e: self.on_send())
        self.open_issue_button.Bind(wx.EVT_BUTTON, lambda e: self._open(self.issue_url))
        self.page_button.Bind(wx.EVT_BUTTON, lambda e: self.on_open_page())
        self.Bind(wx.EVT_BUTTON, lambda e: self.on_cancel(), id=wx.ID_CANCEL)
        self.Bind(wx.EVT_CLOSE, self._on_close)

        send_id = wx.NewIdRef()
        self.Bind(wx.EVT_MENU, lambda e: self.on_send(), id=send_id)
        self.SetAcceleratorTable(wx.AcceleratorTable([
            (wx.ACCEL_CTRL, wx.WXK_RETURN, send_id),
            (wx.ACCEL_CTRL, wx.WXK_NUMPAD_ENTER, send_id),
        ]))

        self._refresh_preview()
        # A title given (a crash report) starts in What happened.
        first = self.field_ctrls[0] if title else self.kind_ctrl
        wx.CallAfter(first.SetFocus)

    # ── The report ───────────────────────────────────────────────────────

    @property
    def kind(self) -> str:
        return bugreport.KINDS[max(self.kind_ctrl.GetSelection(), 0)]

    def report(self) -> "bugreport.Report":
        count = len(bugreport.FIELDS[self.kind])
        answers = [c.GetValue() for c in self.field_ctrls[:count]]
        return bugreport.Report(
            kind=self.kind,
            title=self.title_ctrl.GetValue(),
            answers=answers + [""] * (3 - count),
            contact=self.contact_ctrl.GetValue(),
            include_system=self.system_check.GetValue(),
            system_text=self._system_text,
            attachments=self._attachments,
            include_attachments=bool(self.attach_check and self.attach_check.GetValue()),
        )

    def _refresh_preview(self) -> None:
        # ChangeValue, not SetValue: no text event, and nothing said.
        self.preview_ctrl.ChangeValue(self.report().preview)

    def _on_kind(self) -> None:
        fields = bugreport.FIELDS[self.kind]
        for i, (text, ctrl) in enumerate(zip(self.field_labels, self.field_ctrls)):
            shown = i < len(fields)
            text.Show(shown)
            ctrl.Show(shown)
            if shown:
                text.SetLabel(fields[i][0])
                _name(ctrl, fields[i][0].replace("&", ""))
        self.Layout()
        self._refresh_preview()

    def typed(self) -> bool:
        """Whether anything has been typed that closing would throw away."""
        return (self.title_ctrl.GetValue().strip() != self._initial_title.strip()
                or any(c.GetValue().strip() for c in self.field_ctrls)
                or bool(self.contact_ctrl.GetValue().strip()))

    def _say(self, text: str, focus: wx.Window | None = None, shown: str = "") -> None:
        """Show ``text`` in the form, with ``shown`` after it, and say
        ``text``; after ``focus`` has moved there and its name been read,
        when it moves."""
        self.message.SetLabel(f"{text} {shown}" if shown else text)
        self.message.Wrap(max(self.GetClientSize().width - 20, 200))
        self.Layout()
        if focus is None:
            announce.announce(text, announce.RESULT)
            return
        focus.SetFocus()
        wx.CallLater(150, announce.announce, text, announce.RESULT, queued=True)

    # ── Sending ──────────────────────────────────────────────────────────

    def on_send(self) -> None:
        if self.sending or self.sent:
            return
        report = self.report()
        missing = report.missing()
        if missing == "title":
            self._say("Title is required.", self.title_ctrl)
            return
        if missing == "first":
            name = bugreport.FIELDS[self.kind][0][1]
            self._say(f"{name} is required.", self.field_ctrls[0])
            return
        self.sending = True
        self.cancel_button.SetLabel("Still sending…")
        self.message.SetLabel("Sending…")
        announce.announce("Sending the report…", announce.STATUS)
        url, key = self._relay

        def worker() -> None:
            # Whatever happens, the form hears back, or it would be stuck
            # saying "Still sending…" with no way to close it.
            try:
                result = self._send(report, url, key)
            except Exception:
                result = bugreport.Result()
            wx.CallAfter(self._sent, report, result)

        threading.Thread(target=worker, daemon=True).start()

    def _sent(self, report: "bugreport.Report", result: "bugreport.Result") -> None:
        if not self:  # the window has gone
            return
        self.sending = False
        if result.filed:
            self.sent = True
            self.issue_url = result.issue_url
            self.cancel_button.SetLabel("Close")
            self.open_issue_button.Show()
            self.Layout()
            self._say(f"Report sent as issue #{result.number}.", self.open_issue_button,
                      shown=result.issue_url)
            # After focus has left them: either would file it twice.
            self.send_button.Hide()
            self.page_button.Hide()
            self.Layout()
            return
        self.cancel_button.SetLabel("Cancel")
        copied = self._copy(report.clipboard_text)
        if result.no_key:
            text = "This copy of GHManage can't send reports itself."
        else:
            text = "Couldn't send."
        text += (" The report is on the clipboard." if copied
                 else " The report couldn't be put on the clipboard either.")
        self.page_button.Show()
        self.Layout()
        self._say(text, self.page_button)

    def on_open_page(self) -> None:
        report = self.report()
        self._copy(report.clipboard_text)
        self._open(report.issue_page_url())

    @staticmethod
    def _copy(text: str) -> bool:
        if not wx.TheClipboard.Open():
            return False
        try:
            if not wx.TheClipboard.SetData(wx.TextDataObject(text)):
                return False
            # Left on the clipboard after GHManage quits, as _set_clipboard.
            wx.TheClipboard.Flush()
            return True
        finally:
            wx.TheClipboard.Close()

    def _open(self, url: str) -> None:
        if url and not webbrowser.open(url):
            self._say(f"Couldn't open a browser. The address is {url}")

    # ── Closing ──────────────────────────────────────────────────────────

    def on_cancel(self) -> bool:
        """Close, unless sending, or the person keeps what they typed. True
        when it closed."""
        if self.sending:
            announce.announce("Still sending.", announce.RESULT)
            return False
        if not self.sent and self.typed():
            ask = wx.MessageDialog(self, "Discard this report?", "Report a Bug",
                                   wx.YES_NO | wx.NO_DEFAULT | wx.ICON_QUESTION)
            ask.SetYesNoLabels("&Discard", "&Keep Editing")
            try:
                if ask.ShowModal() != wx.ID_YES:
                    return False
            finally:
                ask.Destroy()
        self.EndModal(wx.ID_CLOSE if self.sent else wx.ID_CANCEL)
        return True

    def _on_close(self, event: wx.CloseEvent) -> None:
        if not self.on_cancel() and event.CanVeto():
            event.Veto()


# ── Main frame ──────────────────────────────────────────────────────────


class GhViewerFrame(wx.Frame):
    """Main application window."""

    def __init__(
        self,
        repo: str | None = None,
        update_service: "updater.UpdateService | None" = None,
    ) -> None:
        super().__init__(
            None,
            title="ghviewer — GitHub Issues & PRs",
            size=(1000, 700),
        )
        self.updater = update_service
        self._pending_update: tuple[str, str] | None = None  # (version, notes url)
        self.repo: str | None = None
        self.items: list[Item] = []
        self._all_repos: list[dict] = []
        self._pinned_repos: list[str] = load_pinned()
        # View > Navigate By (#130): the left-hand list shows repositories, or
        # the categories of Categories mode.
        self._nav_mode = settings.load_nav_mode()
        self._across_result = None  # the last Categories mode load, for Backspace
        # Repositories from your account you removed from the list (#2).
        self._hidden_repos: list[str] = load_hidden()
        self._repos_known: bool = False
        self._repos_failed: bool = False
        self.favorites: list[FavoriteEntry] = load_favorites()

        # View settings
        # The columns and the list mode are as last chosen (settings.py).
        self.columns: list[str] = settings.load_columns(ISSUE_SET)
        self.sort_order: str = SORT_ORDERS[0]
        self.list_mode: str = settings.load_list_mode()  # "quick" or "full"
        announce.announcer.configure(*settings.load_announcements())
        self.state_filter: str = "open"  # "open", "closed", "all"
        self.tab_filter: str = "both"  # "issues", "prs", "both"
        self.page_size: int = 100      # how many items to fetch per page
        self.current_limit: int = 100  # current fetch limit (grows via View More)
        self.view_mode: str = VIEW_ISSUES  # current view: issues, branches, commits, etc.
        self.git_items: list = []   # holds Branch/Commit/Tag/Release/WorkflowRun objects
        # branch for commits view ("" = default branch, ALL_BRANCHES = every one)
        self.commit_branch: str = ""
        self._branches_unread: int = 0  # all-branches commits: branches that failed to load
        self.artifacts_run: WorkflowRun | None = None  # run whose artifacts are shown
        self.jobs_run: WorkflowRun | None = None  # run whose jobs are shown
        # Changed Files: the pull request (Item) or Commit whose files are
        # shown, and the list it was opened from, for Backspace.
        self._files_of: Item | Commit | None = None
        self._files_back: dict | None = None
        # A comparison is in _files_of and goes back by _files_back, in Changed
        # Files and in VIEW_COMPARE alike; this says which of its lists shows.
        self._compare_list = compareview.FILES
        self._compare_summary_due = False
        self._compare_last_base: dict[str, str] = {}
        self._pull_drafts: dict[tuple, tuple] = {}
        self._pull_busy = False
        self._diff_style: str = settings.load_diff_style()
        self._diff_busy = False
        # Files: see _reset_code. History: the file whose commits are shown
        # (ref, path, where-phrase) and the Files view to go back to.
        self._reset_code()
        self._history_of: tuple[str, str, str] | None = None
        self._history_back: dict | None = None
        # Fetched text, blame and per-commit changes, kept for the session:
        # blobs and commits never change, so neither does what they say.
        self._blob_cache: dict[str, str] = {}
        self._patch_cache: dict[tuple[str, str], ChangedFile | None] = {}
        self._detail_gen = 0  # bumped whenever the details panel moves on
        self._whole_file_busy = False
        self._line_comment_busy = False
        self._item_edit_busy = False  # Set Milestone, Labels…: from the key until it is said
        self._files_head = ""  # the PR's commit Changed Files' lines are of
        self._file_view: diffview.FileView | None = None  # the changed file shown
        self.assets_release: Release | None = None  # release whose assets are shown
        # Pages config for the current repo. Shared by both Pages views — the
        # published-file list is derived from it — so it survives the move
        # between them and is cleared on the way out to anything else.
        self.pages_site: PagesSite | None = None
        self.filter_text: str = ""  # quick filter text (Ctrl+F, empty = no filter)
        # Every list fetch carries a token. Results whose token is no longer the
        # current one are dropped, because by then they belong to a view or a
        # repo the user has already left. See `_begin_fetch`.
        self._fetch_token: int = 0
        # Label the Issues view is restricted to ("" = no restriction). Set by
        # pressing Enter on a label; unlike the quick filter this is applied by
        # `gh`, so it reaches issues past the current page.
        self.label_filter: str = ""
        # View > Filter's people and milestone (#122).
        self.item_filter = ItemFilter()
        # Issues & PRs restricted to a milestone (Enter in Milestones).
        self.milestone_filter: Milestone | None = None
        # Whether GitHub has older activity than the Activity view has loaded;
        # None while a load is under way and the answer isn't known yet.
        self._activity_more: bool | None = False
        # Notifications: whether read ones are listed too, and whether GitHub
        # has more than are loaded (None while a load is under way).
        self._include_read: bool = False
        self._notif_more: bool | None = False
        # What the list on screen was loaded with, and when: Backspace back to
        # it reloads if Include Read changed meanwhile, and Mark All Read marks
        # only what had arrived by then.
        self._notif_loaded_include: bool = False
        self._notif_loaded_at: str = ""
        # Row to put the cursor on when the feed load about to start lands
        # (View More lands you on the first new row, not back at the top).
        # Handed to that one load in _load_items and reset there, so a load
        # that is superseded or fails can't leave it for a later one.
        self._pending_focus_row = 0  # a row, or for Notifications the ids already shown
        # The list you were in when you opened a repository from it — G on an
        # activity event, Enter on a starred or watched repo — so Backspace
        # brings you back to the same item without fetching the list again:
        # (view, items, more, item, limit).
        self._return_to: tuple | None = None
        # The view a repository opened from a list landed in: Backspace there
        # goes back to the list (Issues & PRs, or a release or commit from
        # Activity).
        self._return_view: str = VIEW_ISSUES
        # Something to select once the view now loading arrives — set when a
        # GitHub address names one thing in a list (an issue, a release, a
        # run): (fetch token, view, kind, ref). Bound to the load it was set
        # for, so it can only ever land on that load; see _take_pending_row.
        self._pending_target: tuple[int, str, str, str] | None = None
        # Unsent new-issue text per repo, (title, body): kept when the dialog
        # is cancelled or creating fails, so nothing typed is lost.
        self._issue_drafts: dict[str, tuple[str, str]] = {}
        # True from Ctrl+N until the issue exists or the form is abandoned, so
        # a second Ctrl+N can't open the same draft and file it twice.
        self._issue_busy: bool = False
        # Bumped on every account switch. Work started as one account checks
        # it when it lands, so a late reply can't touch the next account's
        # counts or lists.
        self._account_gen: int = 0
        # The search on screen, or last run: (kind, query), and how many
        # GitHub said match.
        self._search: tuple[str, str] | None = None
        self._search_total: int = 0
        self.saved_searches: list[SavedSearch] = load_saved_searches()
        # The items in the list control, in row order. With a quick filter on
        # this is a subset of the view's items, and row N is _shown[N], not
        # items[N] — everything that turns a row into an item goes through it.
        self._shown: list = []
        # Repo list loads, like item loads, carry a token so that a slow one
        # can't overwrite a newer one. See _load_repos.
        self._repo_token: int = 0
        self._repos_loaded_once: bool = False
        # How many repositories each counted category holds, once known.
        self._category_counts: dict[str, int] = {}
        # The organizations you belong to, for My Organizations, and the one
        # whose repositories are showing.
        self._orgs: list = []
        self._org: str = ""
        # People (#25). The list showing: (kind, login), kind "following",
        # "followers" or "user" (View User's one profile); login "" is you.
        self._people: tuple[str, str] = ("following", "")
        # A person's repositories showing: (kind "repos" or "starred", login).
        self._user_repos: tuple[str, str] = ("repos", "")
        # Activity of one person rather than your feed; "" for your feed.
        self._activity_of: str = ""
        self._activity_org: bool = False  # and it is an organization's
        # Where Backspace goes from People and what was reached from it:
        # snapshots of the views you came through (_people_snapshot).
        self._people_trail: list[dict] = []
        # Follows and unfollows under way, and how many each person has had
        # (a profile read begun before one mustn't undo it).
        self._follow_pending: set[str] = set()
        self._follow_count: dict[str, int] = {}
        # Whether the Shared With Me entry is in the repo list.
        self._show_shared: bool = False

        self._build_ui()
        # Spoken messages are raised from a hidden window of their own (see
        # speech.UiaNotifier); a child of a panel, so no sizer or frame
        # layout ever counts it.
        self._speech_window = wx.Window(self.main_splitter.GetWindow1(), size=(1, 1),
                                        name="speech")
        self._speech_window.Hide()
        self._speech_window.Disable()
        announce.announcer.speaker = speech.speaker_for_platform(self._speech_window.GetHandle())
        self._bind_events()
        self._build_menu()
        self._update_menu_checks()

        if repo:
            self._select_repo(repo)
        # The list on the left loads either way; with --repo it then keeps
        # that repository selected (see _restore_repo_selection).
        self._load_repos()

        self.Show()

        # Check for updates in the background so startup is never blocked.
        # Must come after Show(): a modal raised against an unshown frame
        # returns immediately instead of waiting for the user.
        if self._should_check_at_startup():
            wx.CallLater(2000, self._start_update_check)

    # ── UI construction ─────────────────────────────────────────────────

    def _build_ui(self) -> None:
        # Main splitter: repo list (left) | issues+details (right)
        # The splitters and panels that only lay things out have no name:
        # JAWS read their names on the way into the details text, and on
        # coming back to the window ("main_splitter, right_panel,
        # splitterWindow, details_panel").
        self.main_splitter = wx.SplitterWindow(self, style=wx.SP_LIVE_UPDATE, name="")
        self.main_splitter.SetMinimumPaneSize(200)

        # Left panel: repo list
        repo_panel = wx.Panel(self.main_splitter, name="")
        repo_sizer = wx.BoxSizer(wx.VERTICAL)
        self._repo_list_title = wx.StaticText(repo_panel, label=self._nav_title())
        repo_sizer.Add(self._repo_list_title, flag=wx.LEFT | wx.TOP, border=3)
        self.repo_list = wx.ListBox(
            repo_panel,
            name="repo_list",
            style=wx.LB_SINGLE | wx.BORDER_SUNKEN,
        )
        # Its label for VoiceOver, which wx's name never reaches (#69). The
        # name stays "repo_list"; Windows reads the StaticText above.
        speech.set_label(self.repo_list, self._nav_title())
        repo_sizer.Add(self.repo_list, proportion=1, flag=wx.EXPAND | wx.ALL, border=3)
        repo_panel.SetSizer(repo_sizer)

        # Right panel: issue list (top) + details (bottom)
        right_panel = wx.Panel(self.main_splitter, name="")
        right_sizer = wx.BoxSizer(wx.VERTICAL)

        self.splitter = wx.SplitterWindow(right_panel, style=wx.SP_LIVE_UPDATE, name="")
        self.splitter.SetMinimumPaneSize(120)

        # List panel
        #
        # See ItemList: on macOS this is a native table, on Windows the same
        # wx.ListCtrl as always.
        #
        # The label is not decoration. This list was the one control in the
        # window without a wx.StaticText before it, and its name was
        # "item_list" — an identifier, not something anyone would want read
        # aloud. Under VoiceOver that combination gives the table no accessible
        # name at all, so tabbing onto it announces essentially nothing and it
        # reads as though the list is not there. The repo list and the details
        # box were always reachable precisely because they carry a label; this
        # follows the same convention the generated dialogs above document —
        # a StaticText immediately before the control *and* a matching SetName,
        # so the name is right whether the screen reader takes it from the
        # associated label or from the control itself.
        #
        # Both are refreshed by _update_list_label() when the view changes, so
        # the list is announced as "Issues", "Branches", "Releases" and so on
        # rather than something generic.
        list_panel = wx.Panel(self.splitter, name="")
        list_sizer = wx.BoxSizer(wx.VERTICAL)
        self.list_label = wx.StaticText(list_panel, label="Issues")
        list_sizer.Add(self.list_label, flag=wx.LEFT | wx.TOP, border=3)
        self.list_ctrl = ItemList(list_panel, name="Issues")
        list_sizer.Add(self.list_ctrl, proportion=1, flag=wx.EXPAND | wx.ALL, border=3)
        list_panel.SetSizer(list_sizer)

        # Details panel
        details_panel = wx.Panel(self.splitter, name="")
        details_sizer = wx.BoxSizer(wx.VERTICAL)
        # The label first: on Windows a text box is named by the label just
        # before it, and with it made after, JAWS called the box by its
        # panel's name, "details_panel", and Insert+Tab gave no name at all.
        self.details_label = wx.StaticText(details_panel, label="Details")
        details_sizer.Add(self.details_label, flag=wx.LEFT | wx.TOP, border=3)
        self.details_text = wx.TextCtrl(
            details_panel,
            style=wx.TE_MULTILINE | wx.TE_READONLY | wx.TE_RICH | wx.TE_WORDWRAP | wx.WANTS_CHARS,
        )
        _name(self.details_text, "Details")  # as the repo list's
        self._comment_positions: list[tuple[int, int]] = []  # (line, length) per comment
        self._current_comment: int = -1
        details_sizer.Add(self.details_text, proportion=1, flag=wx.EXPAND | wx.ALL, border=3)
        details_panel.SetSizer(details_sizer)

        self.splitter.SplitHorizontally(list_panel, details_panel, 400)
        self.splitter.SetSashPosition(400)

        right_sizer.Add(self.splitter, proportion=1, flag=wx.EXPAND)
        right_panel.SetSizer(right_sizer)

        self.main_splitter.SplitVertically(repo_panel, right_panel, 300)
        self.main_splitter.SetSashPosition(300)

        # Status bar — part of the F6 loop, see NavStatusBar
        self.status_bar = NavStatusBar(self, on_update=self._on_update_item)
        self.SetStatusBar(self.status_bar)
        # Menu help text would be written to the native field alone, out of
        # step with the focusable item covering it.
        self.SetStatusBarPane(-1)
        self._announce("Ready")
        self._update_mode_status()

        # Layout
        sizer = wx.BoxSizer(wx.VERTICAL)
        sizer.Add(self.main_splitter, proportion=1, flag=wx.EXPAND | wx.ALL, border=5)
        self.SetSizer(sizer)

        # Initial columns
        self._rebuild_columns()

    def _rebuild_columns(self) -> None:
        """Rebuild the ListCtrl columns from self.columns."""
        self.list_ctrl.DeleteAllItems()
        self.list_ctrl.DeleteAllColumns()
        for i, col in enumerate(_view_columns(self.view_mode).defs(self.columns)):
            self.list_ctrl.InsertColumn(i, col.heading, width=col.width)

    # ── Menu ────────────────────────────────────────────────────────────

    def _build_menu(self) -> None:
        menu_bar = wx.MenuBar()

        # File menu — the repository and the list itself
        file_menu = wx.Menu()
        file_menu.Append(ID_OPEN_REPO, "Open Repository or Address…\tCtrl+Shift+O")
        # Delete is the key in the repository list; not an accelerator, which
        # would swallow Delete in every other control.
        file_menu.Append(ID_REMOVE_REPO, "Remove from List (Delete)")
        file_menu.Append(ID_HIDDEN_REPOS, "Hidden Repositories…")
        # On GitHub itself, so no shortcut keys: one slip can't reach them.
        file_menu.Append(ID_ARCHIVE_REPO, "Archive or Unarchive Repository…")
        file_menu.Append(ID_DELETE_REPO, "Delete Repository from GitHub…")
        file_menu.AppendSeparator()
        file_menu.Append(ID_SWITCH_ACCOUNT, "Switch GitHub Account…\tCtrl+Shift+K")
        file_menu.AppendSeparator()
        file_menu.Append(ID_REFRESH, "Refresh (R)\tCtrl+R")
        # Backspace in the list, named for where it goes (_back_label). Not an
        # accelerator, which would take Backspace from every text box.
        self._act_back = file_menu.Append(ID_BACK, "Back (Backspace)")
        file_menu.Append(ID_VIEW_MORE, "View More\tCtrl++")
        file_menu.AppendSeparator()
        file_menu.Append(ID_SEARCH, "Search GitHub…\tCtrl+Shift+F")
        file_menu.Append(ID_GOTO, "Go To Issue…\tCtrl+G")
        file_menu.Append(ID_FILTER, "Quick Filter…\tCtrl+F")
        # Escape in the list; greyed out with no filter on.
        self._act_clear_filter = file_menu.Append(ID_CLEAR_FILTER, "Clear Quick Filter (Escape)")
        file_menu.AppendSeparator()
        # Between comments, or between changes in Changed Files.
        self._act_next_comment = file_menu.Append(ID_NEXT_COMMENT, "Next Comment\tAlt+N")
        self._act_prev_comment = file_menu.Append(ID_PREV_COMMENT, "Previous Comment\tAlt+P")
        file_menu.AppendSeparator()
        file_menu.Append(wx.ID_EXIT, "Quit\tCtrl+Q")
        menu_bar.Append(file_menu, "File")

        # Actions menu — everything that acts on what the list is showing.
        # One home for them, whichever view they belong to. Items are re-labelled
        # and enabled per view in `_update_actions_menu`, so the menu is a
        # reliable answer to "what can I do here?" rather than a list to sift.
        actions_menu = wx.Menu()
        # First, what Enter does here, named for the view ("Show Commits
        # (Enter)", "Read (Enter)"; OPEN_LABELS). Enter is the list's own key,
        # never an accelerator. Being first here, it leads the context menu.
        self._act_enter = actions_menu.Append(ID_CTX_OPEN, "Open Here (Enter)")
        # The way out to GitHub, in every view; renamed where it opens
        # something else (CTRL_O_LABELS) and greyed out where there's no page.
        self._act_open_web = actions_menu.Append(ID_OPEN_BROWSER, "Open on GitHub\tCtrl+O")
        # Copy acts on the item in the list, or on the repository when the
        # repository list has focus. The fourth entry is renamed per view for
        # what it copies there: Copy Number, Copy SHA, Copy Tag…
        copy_menu = wx.Menu()
        self._act_copy_link = copy_menu.Append(ID_COPY_LINK, "Copy Link\tCtrl+Shift+C")
        self._act_copy_markdown = copy_menu.Append(
            ID_COPY_MARKDOWN, "Copy Markdown Link\tCtrl+Shift+L"
        )
        copy_menu.Append(ID_COPY_TITLE, "Copy Title\tCtrl+Shift+T")
        self._act_copy_ident = copy_menu.Append(ID_COPY_IDENT, "Copy Number\tCtrl+Shift+I")
        copy_menu.Append(ID_COPY_DETAILS, "Copy Details\tCtrl+Shift+D")
        # A pull request's or commit's whole diff; in Changed Files, the file's.
        self._act_copy_diff = copy_menu.Append(ID_COPY_DIFF, "Copy Diff\tCtrl+Shift+X")
        # The repository in front of you, from any view: for a terminal or
        # another tool, where an address on its own won't clone.
        copy_menu.AppendSeparator()
        copy_menu.Append(ID_COPY_CLONE_HTTPS, "Copy HTTPS Clone URL")
        copy_menu.Append(ID_COPY_CLONE_SSH, "Copy SSH Clone URL")
        actions_menu.AppendSubMenu(copy_menu, "Copy")
        # F is the key, in the list and in the repository list. It acts on the
        # repository when the repository list has focus, as Copy does.
        actions_menu.Append(ID_FAVORITE, FAVORITE_LABEL)
        actions_menu.AppendSeparator()
        # C, O, M and N are the keys in the issues list, like K, V and D below.
        self._act_close = actions_menu.Append(ID_CLOSE_ITEM, "Close Issue/PR (C)\tCtrl+W")
        self._act_reopen = actions_menu.Append(ID_REOPEN, "Reopen Issue/PR (O)\tCtrl+Shift+W")
        self._act_comment = actions_menu.Append(ID_COMMENT, "Add Comment… (M)\tCtrl+M")
        # I, L, A, P and E are the keys in the issues list (#120, #122).
        self._act_milestone = actions_menu.Append(ID_SET_MILESTONE, "Set Milestone… (I)")
        # Categories mode (#130): ] and [ on the menu, for keyboards where those
        # need AltGr and so don't reach the list as plain keys.
        self._act_across_next = actions_menu.Append(ID_ACROSS_NEXT, "Next Repository (])")
        self._act_across_prev = actions_menu.Append(ID_ACROSS_PREV, "Previous Repository ([)")
        self._act_labels = actions_menu.Append(ID_SET_LABELS, "Set Labels… (L)")
        self._act_assignees = actions_menu.Append(ID_SET_ASSIGNEES, "Set Assignees… (A)")
        self._act_projects = actions_menu.Append(ID_SET_PROJECTS, "Set Projects… (P)")
        self._act_edit_item = actions_menu.Append(
            ID_EDIT_ITEM, "Edit Title and Description… (E)")
        self._act_new_issue = actions_menu.Append(ID_NEW_ISSUE, "New Issue… (N)\tCtrl+N")
        # Pull requests. K, V and D are the keys in the issues list.
        pr_menu = wx.Menu()
        pr_menu.Append(ID_PR_CHECKS, "&Checks (K)")
        pr_menu.Append(ID_PR_REVIEW, "Re&view… (V)")
        pr_menu.Append(ID_PR_MERGE, "&Merge…")
        pr_menu.Append(ID_PR_DRAFT, "Ready for Review or Back to &Draft (D)")
        pr_menu.Append(ID_PR_REVIEWERS, "Request &Reviewers…")
        pr_menu.Append(ID_PR_UPDATE, "&Update Branch…")
        self._act_pr = actions_menu.AppendSubMenu(pr_menu, "&Pull Request")
        self._act_search_repo = actions_menu.Append(
            ID_SEARCH_REPO, "Search This Repository…\tCtrl+Shift+S")
        self._act_readme = actions_menu.Append(ID_READ_README, "Read README\tCtrl+Shift+R")
        # Who starred, watches or forked the repository in front of you (#31).
        self._act_stargazers = actions_menu.Append(ID_REPO_STARGAZERS, "Stargazers")
        self._act_watchers = actions_menu.Append(ID_REPO_WATCHERS, "Watchers")
        self._act_forks = actions_menu.Append(ID_REPO_FORKS, "Forks")
        self._act_watch = actions_menu.Append(ID_WATCH_SETTINGS, "Watch Settings…\tCtrl+Shift+U")
        self._act_save_search = actions_menu.Append(ID_SAVE_SEARCH, "Save Search…\tCtrl+S")
        actions_menu.AppendSeparator()
        # Ctrl+I and Ctrl+D are safe as accelerators; a bare Delete accelerator
        # would not be, since it would swallow the Delete key inside the list.
        # The bare Insert and Delete keys are handled in `on_char_hook`.
        self._act_new = actions_menu.Append(ID_NEW_LABEL, "New Label… (Insert)\tCtrl+I")
        self._act_delete = actions_menu.Append(ID_DELETE_ITEM, "Delete\tCtrl+D")
        actions_menu.AppendSeparator()
        # Workflow runs. J, L, E and X are the keys in the list. Running a
        # workflow and downloading an artifact are Enter's, first on the menu.
        self._act_run_jobs = actions_menu.Append(ID_RUN_JOBS, "Show Jobs (J)")
        self._act_run_failed = actions_menu.Append(ID_RUN_FAILED, "Show What Failed (L)")
        self._act_run_rerun = actions_menu.Append(ID_RUN_RERUN, "Rerun… (E)")
        self._act_run_cancel = actions_menu.Append(ID_RUN_CANCEL, "Cancel Run… (X)")
        self._act_open_site = actions_menu.Append(
            ID_OPEN_PAGES_SITE, "Open Published Site (S)"
        )
        actions_menu.AppendSeparator()
        self._act_select_branch = actions_menu.Append(
            ID_SELECT_BRANCH, "Select Branch…\tCtrl+B"
        )
        self._act_compare = actions_menu.Append(
            ID_COMPARE_BRANCHES, "Compare Branches…\tCtrl+Shift+B"
        )
        self._act_compare_with = actions_menu.Append(
            ID_COMPARE_WITH, COMPARE_WITH_LABELS[VIEW_BRANCHES]
        )
        self._act_compare_next = actions_menu.Append(
            ID_COMPARE_NEXT_LIST, "Next List in Comparison (L)"
        )
        self._act_compare_swap = actions_menu.Append(ID_COMPARE_SWAP, "Swap Base and Head (S)")
        self._act_compare_pull = actions_menu.Append(ID_COMPARE_PULL, "Create Pull Request… (P)")
        self._act_compare_summary = actions_menu.Append(
            ID_COMPARE_SUMMARY, "Say Comparison Summary (I)"
        )
        self._act_compare_web = actions_menu.Append(ID_COMPARE_WEB, "Open Comparison on GitHub")
        # A pull request's or a commit's changes. H is the key in the list.
        self._act_changed_files = actions_menu.Append(
            ID_CHANGED_FILES, "Changed Files (H)\tCtrl+Shift+H"
        )
        self._act_open_diff = actions_menu.Append(ID_OPEN_DIFF,
                                                 "Open Diff in Default App\tCtrl+Shift+E")
        # A repository's files. H, B and W are the keys in the list.
        self._act_file_history = actions_menu.Append(ID_FILE_HISTORY, "File History (H)")
        self._act_blame = actions_menu.Append(ID_BLAME, "Blame (B)")
        self._act_whole_file = actions_menu.Append(ID_WHOLE_FILE, "Open Whole File (W)")
        # A pull request's line, in Changed Files: M in the file's lines.
        self._act_comment_line = actions_menu.Append(ID_COMMENT_LINE, "Comment on This Line… (M)")
        actions_menu.AppendSeparator()
        # G in Activity and Notifications; here so the command can be found.
        self._act_go_to_repo = actions_menu.Append(
            ID_GO_TO_EVENT_REPO, "Go to Event's Repository (G)\tCtrl+Shift+G"
        )
        actions_menu.AppendSeparator()
        # Notifications. M, U and Delete are the keys in the list; the
        # menu has no accelerators for them, as bare letters can't be.
        self._act_mark_read = actions_menu.Append(ID_MARK_READ, "Mark as Read (M)")
        self._act_unsubscribe = actions_menu.Append(
            ID_UNSUBSCRIBE, "Unsubscribe from Thread (U)"
        )
        self._act_mark_all_read = actions_menu.Append(ID_MARK_ALL_READ, "Mark All as Read…")
        actions_menu.AppendSeparator()
        # People (#25). View User works anywhere, on whoever the selected
        # item is by; the rest act on the person selected in People. O, W, S,
        # A, Insert and Delete are the keys there.
        self._act_view_user = actions_menu.Append(ID_VIEW_USER, "View User…\tCtrl+U")
        self._act_person_followers = actions_menu.Append(ID_PERSON_FOLLOWERS, "Followers (O)")
        self._act_person_following = actions_menu.Append(ID_PERSON_FOLLOWING, "Following (W)")
        self._act_person_starred = actions_menu.Append(
            ID_PERSON_STARRED, "Starred Repositories (S)")
        self._act_person_activity = actions_menu.Append(ID_PERSON_ACTIVITY, "Recent Activity (A)")
        self._act_follow = actions_menu.Append(ID_FOLLOW, "Follow (Insert)")
        self._act_unfollow = actions_menu.Append(ID_UNFOLLOW, "Unfollow (Delete)")
        menu_bar.Append(actions_menu, "Actions")
        self._actions_menu = actions_menu

        # View menu
        view_menu = wx.Menu()

        # Navigate By (#130): what the left-hand list shows.
        nav_menu = wx.Menu()
        nav_menu.AppendRadioItem(ID_NAV_REPOS, "Repositories\tCtrl+Shift+1")
        nav_menu.AppendRadioItem(ID_NAV_CATEGORIES, "Categories\tCtrl+Shift+2")
        view_menu.AppendSubMenu(nav_menu, "Navigate By")
        # The categories by name. In Categories mode they take Ctrl+1 to Ctrl+8
        # from the View Mode items (_apply_nav_keys), so a key never does what
        # its menu item doesn't say.
        self._across_menu = wx.Menu()
        for n, (kind, label, *_) in enumerate(across.CATEGORIES):
            self._across_menu.Append(ID_ACROSS_KINDS[n], label)
            self.Bind(wx.EVT_MENU, lambda e, n=n + 1: self._across_shortcut(n),
                      id=ID_ACROSS_KINDS[n])
        view_menu.AppendSubMenu(self._across_menu, "Categories")
        view_menu.Append(ID_CHOOSE_ACROSS, "Choose Repositories…")
        view_menu.AppendCheckItem(ID_LATEST_RELEASE, "Latest Release Only")
        view_menu.AppendSeparator()

        # View Mode submenu — switch between Issues/PRs and Git views.
        # Ctrl+1..Ctrl+0 jump straight to a view; the numbers follow the order
        # of this menu, so the shortcut is readable off the menu itself.
        # Pages goes on the end rather than beside the other repo views, and
        # takes Ctrl+0 as the tenth: inserting it in the middle would renumber
        # every shortcut below it and break the ones already in people's hands.
        show_menu = wx.Menu()
        show_menu.AppendRadioItem(ID_VIEW_ISSUES, "Issues & PRs\tCtrl+1")
        show_menu.AppendRadioItem(ID_VIEW_BRANCHES, "Branches\tCtrl+2")
        show_menu.AppendRadioItem(ID_VIEW_COMMITS, "Commits\tCtrl+3")
        show_menu.AppendRadioItem(ID_VIEW_TAGS, "Tags\tCtrl+4")
        show_menu.AppendRadioItem(ID_VIEW_RELEASES, "Releases\tCtrl+5")
        show_menu.AppendRadioItem(ID_VIEW_WORKFLOWS, "Workflows\tCtrl+6")
        show_menu.AppendRadioItem(ID_VIEW_WORKFLOW, "Workflow Runs\tCtrl+7")
        show_menu.AppendRadioItem(ID_VIEW_LABELS, "Labels\tCtrl+8")
        show_menu.AppendRadioItem(ID_VIEW_FAVORITES, "★ Favorites\tCtrl+9")
        show_menu.AppendRadioItem(ID_VIEW_PAGES, "GitHub Pages\tCtrl+0")
        # A repository's code. No Ctrl+number is left; checked in File History too.
        show_menu.AppendRadioItem(ID_VIEW_CODE, "Files")
        show_menu.AppendRadioItem(ID_VIEW_SECURITY, "Security Alerts")
        show_menu.AppendRadioItem(ID_VIEW_DISCUSSIONS, "Discussions")
        show_menu.AppendRadioItem(ID_VIEW_MILESTONES, "Milestones")
        show_menu.AppendRadioItem(ID_VIEW_INSIGHTS, "Insights")
        show_menu.AppendRadioItem(ID_VIEW_NOTIFICATIONS, "Notifications\tCtrl+Shift+N")
        show_menu.AppendRadioItem(ID_VIEW_MY_WORK, "My Work\tCtrl+Shift+M")
        # Checked while search results are showing; choosing it asks for a
        # search, as File ▸ Search GitHub does.
        show_menu.AppendRadioItem(ID_VIEW_SEARCH_RESULTS, "Search Results…")
        show_menu.AppendRadioItem(ID_VIEW_ACTIVITY, "Activity\tCtrl+Shift+A")
        show_menu.AppendRadioItem(ID_VIEW_STARRED, "Starred Repositories")
        show_menu.AppendRadioItem(ID_VIEW_WATCHED, "Watched Repositories")
        show_menu.AppendRadioItem(ID_VIEW_SHARED, "Shared With Me")
        show_menu.AppendRadioItem(ID_VIEW_GISTS, "Gists")
        show_menu.AppendRadioItem(ID_VIEW_FOLLOWING, "People I Follow")
        show_menu.AppendRadioItem(ID_VIEW_FOLLOWERS, "My Followers")
        # Checked too while one organization's repositories are showing.
        show_menu.AppendRadioItem(ID_VIEW_ORGS, "My Organizations")
        view_menu.AppendSubMenu(show_menu, "View Mode")

        view_menu.AppendSeparator()

        # List mode submenu
        mode_menu = wx.Menu()
        mode_menu.AppendRadioItem(ID_QUICK_MODE, "Quick Mode (compact)")
        mode_menu.AppendRadioItem(ID_FULL_MODE, "Full Mode (field names for screen reader)")
        view_menu.AppendSubMenu(mode_menu, "List Mode")

        view_menu.AppendSeparator()

        # Sort order submenu
        sort_menu = wx.Menu()
        self._sort_menu_items = {}
        for i, order in enumerate(SORT_ORDERS):
            item_id = wx.NewIdRef()
            self._sort_menu_items[item_id] = order
            sort_menu.AppendRadioItem(item_id, order)
            self.Bind(wx.EVT_MENU, self.on_sort_selected, id=item_id)
        # Categories mode (#130): all of one repository's, then the next's.
        sort_menu.AppendSeparator()
        sort_menu.AppendCheckItem(ID_GROUP_BY_REPO, "Group by Repository")
        view_menu.AppendSubMenu(sort_menu, "Sort Order")

        view_menu.AppendSeparator()

        # Columns submenu (rebuilt when view mode changes)
        view_menu.Append(ID_CHOOSE_COLUMNS, "Columns…")

        view_menu.AppendSeparator()

        # State filter submenu
        state_menu = wx.Menu()
        state_menu.AppendRadioItem(ID_STATE_OPEN, "Open")
        state_menu.AppendRadioItem(ID_STATE_CLOSED, "Closed")
        state_menu.AppendRadioItem(ID_STATE_ALL, "All")
        view_menu.AppendSubMenu(state_menu, "State")

        # Filter submenu — which item types to show in Issues & PRs view
        tab_menu = wx.Menu()
        tab_menu.AppendRadioItem(ID_TAB_ISSUES, "Issues Only")
        tab_menu.AppendRadioItem(ID_TAB_PRS, "PRs Only")
        tab_menu.AppendRadioItem(ID_TAB_BOTH, "Issues & PRs")
        # Who it is assigned to or opened by, and what it lacks (#122). They
        # stay on, across repositories, until turned off, as State does; the
        # status bar and the window title name them.
        tab_menu.AppendSeparator()
        tab_menu.AppendCheckItem(ID_FILTER_MINE, "Assigned to Me")
        tab_menu.AppendCheckItem(ID_FILTER_ASSIGNEE, "Assigned To…")
        tab_menu.AppendCheckItem(ID_FILTER_MY_OWN, "Opened by Me")
        tab_menu.AppendCheckItem(ID_FILTER_AUTHOR, "Opened By…")
        tab_menu.AppendCheckItem(ID_FILTER_NO_ASSIGNEE, "No Assignee")
        tab_menu.AppendCheckItem(ID_FILTER_NO_MILESTONE, "No Milestone")
        tab_menu.Append(ID_FILTER_CLEAR, "Clear These Filters")
        view_menu.AppendSubMenu(tab_menu, "Filter")

        # How Changed Files marks each line; the same choices as The Chat Place.
        marks_menu = wx.Menu()
        self._diff_style_items: dict[int, str] = {}
        for style in diffview.STYLES:
            item_id = wx.NewIdRef()
            self._diff_style_items[int(item_id)] = style
            marks_menu.AppendRadioItem(item_id, diffview.LABELS[style])
            self.Bind(wx.EVT_MENU, lambda e, st=style: self._set_diff_style(st), id=item_id)
        view_menu.AppendSubMenu(marks_menu, "Mark Changed Lines With")

        view_menu.AppendSeparator()
        # F6 and Shift+F6 are handled in on_char_hook, so they work from every
        # pane; here so they can be found.
        view_menu.Append(ID_NEXT_PANE, "Next Pane (F6)")
        view_menu.Append(ID_PREV_PANE, "Previous Pane (Shift+F6)")
        view_menu.AppendSeparator()
        self._show_read_item = view_menu.AppendCheckItem(
            ID_SHOW_READ, "Include Read Notifications (I)"
        )
        view_menu.AppendSeparator()
        # What an action did, said as well as shown in the status bar. For
        # now the Columns dialog's actions; more as #54 moves them over.
        view_menu.AppendCheckItem(ID_SPEAK_RESULTS, "Speak Results")

        menu_bar.Append(view_menu, "View")

        # Help menu
        help_menu = wx.Menu()
        help_menu.Append(ID_USER_GUIDE, "User Guide\tF1")
        help_menu.Append(ID_SHORTCUTS, "Keyboard Shortcuts\tCtrl+F1")
        help_menu.Append(ID_COMMAND_PALETTE, "Command Palette…\tCtrl+Shift+P")
        help_menu.AppendSeparator()
        help_menu.Append(ID_PERMISSIONS, "GitHub Permissions…")
        help_menu.Append(ID_REPORT_BUG, "Report a Bug…")
        help_menu.Append(ID_OPEN_LOG_FOLDER, "Open Log Folder")
        help_menu.AppendSeparator()
        help_menu.Append(ID_CHECK_UPDATES, "Check for Updates…")
        # On by default. Off: no check at startup, and nothing downloaded
        # earlier is installed when GHManage starts.
        help_menu.AppendCheckItem(ID_AUTO_UPDATE, "Automatic Updates")
        help_menu.Check(ID_AUTO_UPDATE, settings.load_auto_update())
        help_menu.Append(wx.ID_ABOUT, "About GHManage")
        menu_bar.Append(help_menu, "Help")

        self.SetMenuBar(menu_bar)
        self._apply_nav_keys()  # Ctrl+1 to Ctrl+8 for the mode in use (#130)

        self.Bind(wx.EVT_MENU, self.on_user_guide, id=ID_USER_GUIDE)
        self.Bind(wx.EVT_MENU, self.on_shortcuts, id=ID_SHORTCUTS)
        self.Bind(wx.EVT_MENU, self.on_command_palette, id=ID_COMMAND_PALETTE)
        self.Bind(wx.EVT_MENU, self.on_check_updates, id=ID_CHECK_UPDATES)
        self.Bind(wx.EVT_MENU, lambda e: self._toggle_auto_update(), id=ID_AUTO_UPDATE)
        self.Bind(wx.EVT_MENU, lambda e: self.on_report_bug(), id=ID_REPORT_BUG)
        self.Bind(wx.EVT_MENU, lambda e: self.on_open_log_folder(), id=ID_OPEN_LOG_FOLDER)
        self.Bind(wx.EVT_MENU, self.on_about, id=wx.ID_ABOUT)

        # Bind mode/state/tab menu items
        self.Bind(wx.EVT_MENU, self.on_quick_mode, id=ID_QUICK_MODE)
        self.Bind(wx.EVT_MENU, self.on_full_mode, id=ID_FULL_MODE)
        self.Bind(wx.EVT_MENU, self.on_choose_columns, id=ID_CHOOSE_COLUMNS)
        self.Bind(wx.EVT_MENU, self.on_state_open, id=ID_STATE_OPEN)
        self.Bind(wx.EVT_MENU, self.on_state_closed, id=ID_STATE_CLOSED)
        self.Bind(wx.EVT_MENU, self.on_state_all, id=ID_STATE_ALL)
        self.Bind(wx.EVT_MENU, self.on_tab_issues, id=ID_TAB_ISSUES)
        self.Bind(wx.EVT_MENU, self.on_tab_prs, id=ID_TAB_PRS)
        self.Bind(wx.EVT_MENU, self.on_tab_both, id=ID_TAB_BOTH)
        self.Bind(wx.EVT_MENU, self.on_view_issues, id=ID_VIEW_ISSUES)
        self.Bind(wx.EVT_MENU, self.on_view_branches, id=ID_VIEW_BRANCHES)
        self.Bind(wx.EVT_MENU, self.on_view_commits, id=ID_VIEW_COMMITS)
        self.Bind(wx.EVT_MENU, self.on_view_tags, id=ID_VIEW_TAGS)
        self.Bind(wx.EVT_MENU, self.on_view_releases, id=ID_VIEW_RELEASES)
        self.Bind(wx.EVT_MENU, self.on_view_workflows, id=ID_VIEW_WORKFLOWS)
        self.Bind(wx.EVT_MENU, self.on_view_workflow, id=ID_VIEW_WORKFLOW)
        self.Bind(wx.EVT_MENU, self.on_view_labels, id=ID_VIEW_LABELS)
        self.Bind(wx.EVT_MENU, self.on_view_favorites, id=ID_VIEW_FAVORITES)
        self.Bind(wx.EVT_MENU, self.on_view_pages, id=ID_VIEW_PAGES)
        self.Bind(wx.EVT_MENU, self.on_view_security, id=ID_VIEW_SECURITY)
        self.Bind(wx.EVT_MENU, self.on_view_discussions, id=ID_VIEW_DISCUSSIONS)
        self.Bind(wx.EVT_MENU, self.on_view_milestones, id=ID_VIEW_MILESTONES)
        self.Bind(wx.EVT_MENU, lambda e: self._switch_view(VIEW_INSIGHTS), id=ID_VIEW_INSIGHTS)
        self.Bind(wx.EVT_MENU, self.on_view_activity, id=ID_VIEW_ACTIVITY)
        self.Bind(wx.EVT_MENU, self.on_view_notifications, id=ID_VIEW_NOTIFICATIONS)
        self.Bind(wx.EVT_MENU, lambda e: self._toggle_include_read(), id=ID_SHOW_READ)
        self.Bind(wx.EVT_MENU, lambda e: self._toggle_speak_results(), id=ID_SPEAK_RESULTS)
        self.Bind(wx.EVT_MENU, lambda e: self._mark_notification_read(), id=ID_MARK_READ)
        self.Bind(wx.EVT_MENU, lambda e: self._mark_all_read(), id=ID_MARK_ALL_READ)
        self.Bind(wx.EVT_MENU, lambda e: self._unsubscribe_notification(), id=ID_UNSUBSCRIBE)
        self.Bind(wx.EVT_MENU, self.on_view_starred, id=ID_VIEW_STARRED)
        self.Bind(wx.EVT_MENU, self.on_view_watched, id=ID_VIEW_WATCHED)
        self.Bind(wx.EVT_MENU, self.on_view_shared, id=ID_VIEW_SHARED)
        self.Bind(wx.EVT_MENU, lambda e: self._select_category(VIEW_GISTS), id=ID_VIEW_GISTS)
        self.Bind(wx.EVT_MENU, lambda e: self._open_my_people("following"), id=ID_VIEW_FOLLOWING)
        self.Bind(wx.EVT_MENU, lambda e: self._open_my_people("followers"), id=ID_VIEW_FOLLOWERS)
        self.Bind(wx.EVT_MENU, lambda e: self._view_user_flow(), id=ID_VIEW_USER)
        self.Bind(wx.EVT_MENU, lambda e: self._repo_people("stargazers"), id=ID_REPO_STARGAZERS)
        self.Bind(wx.EVT_MENU, lambda e: self._repo_people("watchers"), id=ID_REPO_WATCHERS)
        self.Bind(wx.EVT_MENU, lambda e: self._repo_people("forks"), id=ID_REPO_FORKS)
        self.Bind(wx.EVT_MENU, lambda e: self._person_people("followers"), id=ID_PERSON_FOLLOWERS)
        self.Bind(wx.EVT_MENU, lambda e: self._person_people("following"), id=ID_PERSON_FOLLOWING)
        self.Bind(wx.EVT_MENU, lambda e: self._person_repos("starred"), id=ID_PERSON_STARRED)
        self.Bind(wx.EVT_MENU, lambda e: self._person_activity(), id=ID_PERSON_ACTIVITY)
        self.Bind(wx.EVT_MENU, lambda e: self._follow_person(True), id=ID_FOLLOW)
        self.Bind(wx.EVT_MENU, lambda e: self._follow_person(False), id=ID_UNFOLLOW)
        self.Bind(wx.EVT_MENU, self.on_view_orgs, id=ID_VIEW_ORGS)
        self.Bind(wx.EVT_MENU, self.on_favorite, id=ID_FAVORITE)
        for view, menu_id in ID_GO_TO_VIEW.items():
            self.Bind(wx.EVT_MENU, lambda e, v=view: self._go_to_repo_view(v), id=menu_id)
        self.Bind(wx.EVT_MENU, self.on_go_to_event_repo, id=ID_GO_TO_EVENT_REPO)
        self.Bind(wx.EVT_MENU, lambda e: self._copy("link"), id=ID_COPY_LINK)
        self.Bind(wx.EVT_MENU, lambda e: self._copy("markdown"), id=ID_COPY_MARKDOWN)
        self.Bind(wx.EVT_MENU, lambda e: self._copy("title"), id=ID_COPY_TITLE)
        self.Bind(wx.EVT_MENU, lambda e: self._copy("ident"), id=ID_COPY_IDENT)
        self.Bind(wx.EVT_MENU, lambda e: self._copy("details"), id=ID_COPY_DETAILS)
        self.Bind(wx.EVT_MENU, lambda e: self._diff_action("copy"), id=ID_COPY_DIFF)
        self.Bind(wx.EVT_MENU, lambda e: self._diff_action("open"), id=ID_OPEN_DIFF)
        self.Bind(wx.EVT_MENU, lambda e: self._show_changed_files(), id=ID_CHANGED_FILES)
        self.Bind(wx.EVT_MENU, lambda e: self._switch_view(VIEW_CODE), id=ID_VIEW_CODE)
        self.Bind(wx.EVT_MENU, lambda e: self._show_file_history(), id=ID_FILE_HISTORY)
        self.Bind(wx.EVT_MENU, lambda e: self._toggle_blame(), id=ID_BLAME)
        self.Bind(wx.EVT_MENU, lambda e: self._open_whole_file(), id=ID_WHOLE_FILE)
        self.Bind(wx.EVT_MENU, lambda e: self._comment_on_line(), id=ID_COMMENT_LINE)
        self.Bind(wx.EVT_MENU, lambda e: self._copy_clone_url("https"), id=ID_COPY_CLONE_HTTPS)
        self.Bind(wx.EVT_MENU, lambda e: self._copy_clone_url("ssh"), id=ID_COPY_CLONE_SSH)

    # ── Updates ─────────────────────────────────────────────────────────

    def _start_update_check(self) -> None:
        """Background check run once at startup."""
        threading.Thread(
            target=self._check_for_updates, args=(True,), daemon=True
        ).start()

    def on_check_updates(self, event) -> None:
        """Help ▸ Check for Updates — reports the result either way."""
        self._announce("Checking for updates…")
        threading.Thread(
            target=self._check_for_updates, args=(False,), daemon=True
        ).start()

    def _check_for_updates(self, silent: bool = True) -> None:
        """Worker thread. `silent` = the startup check, which never interrupts.

        On startup a found update is only announced in the status bar; it
        installs itself the next time GHManage starts. Stealing focus with a
        modal at launch — and restarting out from under the user — is worse
        than waiting. The Help menu check is user-initiated, so it may prompt.
        """
        if not self.updater:
            if not silent:
                wx.CallAfter(self._show_no_update, portable=True)
            return

        info = self.updater.check_for_update()
        if not info:
            if not silent:
                wx.CallAfter(self._show_no_update, portable=False)
            return

        wx.CallAfter(self._show_update_item, info.version, info.whats_new_url)
        if silent:
            wx.CallAfter(
                self._announce,
                f"GHManage {info.version} downloaded — "
                "it will be installed next time you start GHManage.",
            )
        else:
            wx.CallAfter(self._show_update_dialog, info.version, info.whats_new_url)

    def _show_update_item(self, version: str, url: str) -> None:
        """Keep a found update on the status bar, where pressing it offers a restart.

        The startup announcement is overwritten by the next status message; this
        item stays until GHManage restarts.
        """
        self._pending_update = (version, url)
        self.status_bar.set_item("update", f"GHManage {version} ready to install")

    def _on_update_item(self) -> None:
        if self._pending_update:
            self._show_update_dialog(*self._pending_update)

    def _show_no_update(self, portable: bool) -> None:
        if portable:
            msg = (
                f"GHManage {APP_VERSION} is running as a portable copy, "
                "which cannot update itself.\n\n"
                "Install GHManage to receive automatic updates."
            )
        else:
            msg = f"GHManage {APP_VERSION} is up to date."
        wx.MessageBox(msg, "Check for Updates", wx.OK | wx.ICON_INFORMATION, self)

    def _toggle_auto_update(self) -> None:
        """Help ▸ Automatic Updates."""
        on = not settings.load_auto_update()
        settings.save_auto_update(on)
        self.GetMenuBar().Check(ID_AUTO_UPDATE, on)
        # Said whatever Speak Results is, or turning this off would be silent.
        self._tell("Automatic updates on." if on else
                   "Automatic updates off. Updates are installed only when you choose.",
                   force=True)

    def _should_check_at_startup(self) -> bool:
        """Look for an update once GHManage has started: only an installed
        copy that can update itself, with Help ▸ Automatic Updates on."""
        return bool(self.updater) and auto_update_setting()

    def _show_update_dialog(self, version: str, url: str) -> None:
        auto = settings.load_auto_update()
        msg = (
            f"GHManage {version} is available. You are running {APP_VERSION}.\n\n"
            "It is downloading in the background. Choose Restart Now to "
            "install it immediately, or Later to install it the next time "
            "you start GHManage."
        ) if auto else (
            f"GHManage {version} is available. You are running {APP_VERSION}.\n\n"
            "It is downloading in the background. Automatic updates are off, so it "
            "won't be installed by itself when GHManage next starts. Choose Restart "
            "Now to install it now."
        )
        dlg = wx.MessageDialog(
            self, msg, "Update Available", wx.YES_NO | wx.ICON_INFORMATION
        )
        dlg.SetYesNoLabels("&Restart Now", "&Later" if auto else "&Not Now")
        try:
            restart_now = dlg.ShowModal() == wx.ID_YES
        finally:
            dlg.Destroy()

        if not restart_now:
            # Downloaded; bootstrap() installs it on the next launch, unless
            # Automatic Updates is off.
            return

        bugreport.end_run()  # the update ends this run; it didn't crash
        if not self.updater.apply_update_and_restart(sys.argv[1:]):
            bugreport.begin_run()
            retry = ("It will be retried the next time GHManage starts."
                     if auto_update_setting() else
                     "Automatic updates are off, so it won't be retried by itself; "
                     "Check for Updates can try again.")
            wx.MessageBox(
                f"The update could not be applied. {retry}\n\nRelease notes:\n{url}",
                "Update Failed",
                wx.OK | wx.ICON_WARNING,
                self,
            )

    def _menu_commands(self, enabled_only: bool) -> list:
        """Every command on the menu bar as a ``commands.Command``, in menu
        order, with the menu it is on. The Actions menu is brought up to date
        first, so what is enabled is what applies right now."""
        self._update_actions_menu()
        menu_bar = self.GetMenuBar()
        out: list = []

        def walk(menu, where: str) -> None:
            for mi in menu.GetMenuItems():
                if mi.IsSeparator():
                    continue
                if enabled_only and not mi.IsEnabled():
                    continue
                name, keys = commands.split_label(mi.GetItemLabel())
                if sys.platform == "darwin":
                    keys = keys.replace("Ctrl+", "Cmd+")
                sub = mi.GetSubMenu()
                if sub is not None:
                    walk(sub, f"{where}{commands.MENU_SEP}{name}")
                    continue
                checked = mi.IsCheckable() and mi.IsChecked()
                out.append(commands.Command(name, keys, where, mi.GetId(), checked))

        for i in range(menu_bar.GetMenuCount()):
            walk(menu_bar.GetMenu(i), menu_bar.GetMenuLabelText(i))
        return out

    def on_shortcuts(self, event) -> None:
        """Help ▸ Keyboard Shortcuts (Ctrl+F1): every key, filterable (#3)."""
        rows = commands.shortcut_rows(self._menu_commands(enabled_only=False))
        dlg = CommandListDialog(
            self, "Keyboard Shortcuts", rows,
            (("Key", 190), ("Command", 330), ("Where", 200)),
            lambda c: (c.keys, c.name, c.where))
        dlg.ShowModal()
        dlg.Destroy()

    def on_command_palette(self, event) -> None:
        """Help ▸ Command Palette (Ctrl+Shift+P): find any command that
        applies here by name, and run it (#27)."""
        rows = [c for c in self._menu_commands(enabled_only=True)
                if c.id != ID_COMMAND_PALETTE]
        dlg = CommandListDialog(
            self, "Command Palette", rows,
            (("Command", 330), ("Shortcut", 150), ("Menu", 240)),
            lambda c: (c.name + (", checked" if c.checked else ""), c.keys, c.where),
            palette=True)
        # Copy, Favorite, New Issue and others act on the pane with focus.
        before = self._current_focus()
        try:
            chosen = dlg.chosen if dlg.ShowModal() == wx.ID_OK else None
        finally:
            dlg.Destroy()
        if chosen is not None:
            # After the palette has gone, so a command that opens a dialog of
            # its own opens it over the main window, and focus is back where
            # the command expects it.
            wx.CallAfter(self._run_menu_command, chosen.id, before)

    def _run_menu_command(self, command_id: int, focus=None) -> None:
        """Do what choosing the menu item does, from the pane that had focus."""
        if focus:  # a destroyed window is falsy
            focus.SetFocus()
        view = getattr(self, "view_mode", None)
        event = wx.CommandEvent(wx.wxEVT_MENU, command_id)
        self.GetEventHandler().ProcessEvent(event)
        if getattr(self, "view_mode", None) != view:
            # Focus came back to the list before the command switched it, so
            # the screen reader read the old list's name: say the new one, as
            # the list names itself ("Files: src/ on main").
            self._update_list_label()
            announce.announce(self.list_label.GetLabel(), announce.RESULT)

    def on_report_bug(self, title: str = "", attachments: list | None = None) -> None:
        """Help ▸ Report a Bug…: the form, with this session's last error
        offered when there was one. The system information is gathered off
        the UI thread first: gh --version can take a moment."""
        if getattr(self, "_bug_report_opening", False):
            return
        self._bug_report_opening = True
        self._announce("Opening Report a Bug…")
        if attachments is None:
            attachments = bugreport.error_attachment()

        def gather() -> None:
            try:
                system_text = bugreport.collect_system_text(gh_data._find_gh())
            except Exception:
                system_text = ""
            wx.CallAfter(self._show_bug_report, system_text, attachments, title)

        threading.Thread(target=gather, daemon=True).start()

    def _show_bug_report(self, system_text: str, attachments: list, title: str) -> None:
        try:
            dlg = BugReportDialog(self, system_text, attachments, title)
            try:
                dlg.ShowModal()
            finally:
                dlg.Destroy()
        finally:
            self._bug_report_opening = False

    def offer_crash_report(self, attachments: list) -> None:
        """At start, after a run that didn't quit cleanly: offer, once, to
        report it, with the end of that run's log."""
        ask = wx.MessageDialog(self, "GHManage quit unexpectedly last time. Report it?",
                               "Report a Bug", wx.YES_NO | wx.ICON_QUESTION)
        ask.SetYesNoLabels("&Report", "&Not Now")
        try:
            if ask.ShowModal() != wx.ID_YES:
                return
        finally:
            ask.Destroy()
        self.on_report_bug("Quit unexpectedly", attachments)

    def on_open_log_folder(self) -> None:
        """Help ▸ Open Log Folder: where errors and crashes are logged. (The
        update log is beside it on a Mac, and one folder up on Windows.)"""
        folder = bugreport.log_folder()
        try:
            folder.mkdir(parents=True, exist_ok=True)
            if sys.platform == "win32":
                os.startfile(str(folder))  # type: ignore[attr-defined]
                opened = True
            else:
                opened = subprocess.call(["open" if IS_MAC else "xdg-open", str(folder)]) == 0
        except OSError:
            opened = False
        if opened:
            self._announce("Opened the log folder.")
        else:
            self._announce(f"Couldn't open the log folder. It is {folder}")

    def on_user_guide(self, event) -> None:
        """Help ▸ User Guide (F1): the guide on the web, in your browser."""
        if webbrowser.open(USER_GUIDE_URL):
            self._announce("Opened the user guide in your browser.")
        else:
            self._announce(f"Couldn't open a browser. The user guide is at {USER_GUIDE_URL}")

    def on_about(self, event) -> None:
        wx.MessageBox(
            f"GHManage {APP_VERSION}\n\n"
            "A GUI viewer and manager for GitHub issues and pull requests.\n\n"
            f"{updater.REPO_URL}",
            "About GHManage",
            wx.OK | wx.ICON_INFORMATION,
            self,
        )

    def _update_menu_checks(self) -> None:
        """Update checkmarks/radio selections to match current settings."""
        menu_bar = self.GetMenuBar()
        # List mode
        menu_bar.Check(ID_QUICK_MODE, self.list_mode == "quick")
        menu_bar.Check(ID_FULL_MODE, self.list_mode == "full")
        # View mode (Show submenu)
        menu_bar.Check(ID_VIEW_ISSUES, self.view_mode == VIEW_ISSUES)
        menu_bar.Check(ID_VIEW_BRANCHES, self.view_mode == VIEW_BRANCHES)
        menu_bar.Check(ID_VIEW_COMMITS, self.view_mode == VIEW_COMMITS)
        menu_bar.Check(ID_VIEW_TAGS, self.view_mode == VIEW_TAGS)
        menu_bar.Check(ID_VIEW_RELEASES, self.view_mode == VIEW_RELEASES)
        menu_bar.Check(ID_VIEW_WORKFLOWS, self.view_mode == VIEW_WORKFLOWS)
        menu_bar.Check(ID_VIEW_WORKFLOW, self.view_mode == VIEW_WORKFLOW)
        menu_bar.Check(ID_VIEW_LABELS, self.view_mode == VIEW_LABELS)
        menu_bar.Check(ID_VIEW_FAVORITES, self.view_mode == VIEW_FAVORITES)
        menu_bar.Check(ID_VIEW_PAGES, self.view_mode == VIEW_PAGES)
        menu_bar.Check(ID_VIEW_CODE, self.view_mode in (VIEW_CODE, VIEW_HISTORY))
        menu_bar.Check(ID_VIEW_SECURITY, self.view_mode == VIEW_SECURITY)
        menu_bar.Check(ID_VIEW_DISCUSSIONS, self.view_mode == VIEW_DISCUSSIONS)
        menu_bar.Check(ID_VIEW_MILESTONES, self.view_mode == VIEW_MILESTONES)
        menu_bar.Check(ID_VIEW_INSIGHTS, self.view_mode == VIEW_INSIGHTS)
        menu_bar.Check(ID_VIEW_NOTIFICATIONS, self.view_mode == VIEW_NOTIFICATIONS)
        menu_bar.Check(ID_VIEW_MY_WORK, self.view_mode == VIEW_MY_WORK)
        menu_bar.Check(ID_VIEW_SEARCH_RESULTS, self.view_mode in SEARCH_VIEWS)
        menu_bar.Check(ID_VIEW_ACTIVITY, self.view_mode == VIEW_ACTIVITY)
        menu_bar.Check(ID_SHOW_READ, self._include_read)
        menu_bar.Check(ID_SPEAK_RESULTS, announce.announcer.categories[announce.RESULT])
        menu_bar.Check(ID_VIEW_STARRED, self.view_mode == VIEW_STARRED)
        menu_bar.Check(ID_VIEW_WATCHED, self.view_mode == VIEW_WATCHED)
        menu_bar.Check(ID_VIEW_SHARED, self.view_mode == VIEW_SHARED)
        menu_bar.Check(ID_VIEW_GISTS, self.view_mode == VIEW_GISTS)
        menu_bar.Check(ID_VIEW_FOLLOWING, self.view_mode == VIEW_PEOPLE
                       and self._people == ("following", ""))
        menu_bar.Check(ID_VIEW_FOLLOWERS, self.view_mode == VIEW_PEOPLE
                       and self._people == ("followers", ""))
        menu_bar.Check(ID_VIEW_ORGS, self.view_mode in (VIEW_ORGS, VIEW_ORG))
        # Categories mode (#130)
        nav = getattr(self, "_nav_mode", settings.NAV_REPOSITORIES)
        menu_bar.Check(ID_NAV_REPOS, nav == settings.NAV_REPOSITORIES)
        menu_bar.Check(ID_NAV_CATEGORIES, nav == settings.NAV_CATEGORIES)
        menu_bar.Check(ID_LATEST_RELEASE, settings.load_flag("latest_release_only", True))
        menu_bar.Check(ID_GROUP_BY_REPO, settings.load_flag("group_by_repo", False))
        # State filter
        menu_bar.Check(ID_STATE_OPEN, self.state_filter == "open")
        menu_bar.Check(ID_STATE_CLOSED, self.state_filter == "closed")
        menu_bar.Check(ID_STATE_ALL, self.state_filter == "all")
        # Tab filter
        menu_bar.Check(ID_TAB_ISSUES, self.tab_filter == "issues")
        menu_bar.Check(ID_TAB_PRS, self.tab_filter == "prs")
        menu_bar.Check(ID_TAB_BOTH, self.tab_filter == "both")
        f = getattr(self, "item_filter", None) or ItemFilter()
        menu_bar.Check(ID_FILTER_MINE, f.assignee == "@me")
        menu_bar.Check(ID_FILTER_ASSIGNEE, bool(f.assignee) and f.assignee != "@me")
        # Who, when it is someone: the check alone doesn't say.
        other = f.assignee if f.assignee != "@me" else ""
        menu_bar.SetLabel(ID_FILTER_ASSIGNEE, f"Assigned To {other}…" if other else "Assigned To…")
        other = f.author if f.author != "@me" else ""
        menu_bar.SetLabel(ID_FILTER_AUTHOR, f"Opened By {other}…" if other else "Opened By…")
        menu_bar.Check(ID_FILTER_MY_OWN, f.author == "@me")
        menu_bar.Check(ID_FILTER_AUTHOR, bool(f.author) and f.author != "@me")
        menu_bar.Check(ID_FILTER_NO_ASSIGNEE, f.no_assignee)
        menu_bar.Check(ID_FILTER_NO_MILESTONE, f.no_milestone)
        menu_bar.Enable(ID_FILTER_CLEAR, f.active)
        # Sort order
        for item_id, order in self._sort_menu_items.items():
            menu_bar.Check(item_id, order == self.sort_order)
        for item_id, style in self._diff_style_items.items():
            menu_bar.Check(item_id, style == self._diff_style)
        self._update_actions_menu()

    def _update_actions_menu(self) -> None:
        """Label and enable the Actions items for the current view.

        The Delete entry names what it would delete, so the menu never offers a
        bare "Delete" whose object you have to guess, and is disabled where
        nothing can be deleted — which also parks its Ctrl+D accelerator.
        """
        if not hasattr(self, "_act_delete"):
            return  # called before the menu exists
        for entry in (getattr(self, "_act_across_next", None),
                      getattr(self, "_act_across_prev", None)):
            if entry is not None:
                entry.Enable(self.view_mode in ACROSS_VIEWS)
        issues = self.view_mode == VIEW_ISSUES
        self._act_close.Enable(issues)
        self._act_reopen.Enable(issues)
        for entry in (self._act_milestone, self._act_labels, self._act_assignees,
                      self._act_projects, self._act_edit_item):
            entry.Enable(self.view_mode in ITEM_VIEWS)
        self._act_comment.Enable(issues or self.view_mode == VIEW_DISCUSSIONS)

        in_repo = bool(self.repo) and self.view_mode not in REPOLESS_VIEWS
        self._act_new.Enable(in_repo)
        # Always on: they act on the repository in front of you (see
        # _repo_in_front) and say so when there is none.
        self._act_new_issue.Enable(True)
        self._act_search_repo.Enable(True)
        self._act_readme.Enable(True)
        for entry in (self._act_stargazers, self._act_watchers, self._act_forks):
            entry.Enable(True)
        self._act_pr.Enable(issues)
        # Always on: it can act on the repo selected in the repo list from any
        # view, and says "Select a repository first" when there is none.
        self._act_watch.Enable(True)
        self._act_save_search.Enable(self.view_mode in SEARCH_VIEWS)
        self._act_go_to_repo.Enable(self.view_mode in GO_TO_REPO_VIEWS)
        self._act_go_to_repo.SetItemLabel(
            "Go to Notification's Repository (G)\tCtrl+Shift+G"
            if self.view_mode == VIEW_NOTIFICATIONS
            else "Go to Event's Repository (G)\tCtrl+Shift+G"
            if self.view_mode == VIEW_ACTIVITY
            else "Go to Repository (G)\tCtrl+Shift+G"
        )
        notifications = self.view_mode == VIEW_NOTIFICATIONS
        for entry in (self._act_mark_read, self._act_unsubscribe, self._act_mark_all_read):
            entry.Enable(notifications)
        # Always on: with nobody to suggest it asks for a name.
        self._act_view_user.Enable(True)
        person = self._focused_item() if self.view_mode == VIEW_PEOPLE else None
        person = person if isinstance(person, Person) else None
        is_user = person is not None and not person.is_org
        self._act_person_followers.Enable(is_user)
        self._act_person_following.Enable(is_user)
        self._act_person_starred.Enable(is_user)
        self._act_person_activity.Enable(person is not None)
        followable = is_user and not person.is_viewer
        self._act_follow.Enable(followable and not person.you_follow)
        self._act_unfollow.Enable(followable and bool(person.you_follow))

        # Delete is the key in these views as well as Ctrl+D.
        if self.view_mode == VIEW_LABELS:
            self._act_delete.SetItemLabel("Delete Label… (Delete)\tCtrl+D")
            self._act_delete.Enable(True)
        elif self.view_mode == VIEW_WORKFLOW:
            self._act_delete.SetItemLabel("Delete Workflow Run… (Delete)\tCtrl+D")
            self._act_delete.Enable(True)
        elif self.view_mode == VIEW_NOTIFICATIONS:
            self._act_delete.SetItemLabel("Mark as Done (Delete)\tCtrl+D")
            self._act_delete.Enable(True)
        else:
            self._act_delete.SetItemLabel("Delete\tCtrl+D")
            self._act_delete.Enable(False)

        # Enter's action, named for this view; greyed with nothing selected,
        # or on an artifact GitHub no longer has.
        item = self._focused_item()
        self._act_enter.SetItemLabel(f"{enter_label(self.view_mode)} (Enter)")
        self._act_enter.Enable(item is not None
                               and not (isinstance(item, Artifact) and item.expired))
        web = ctrl_o_label(self.view_mode)
        self._act_open_web.SetItemLabel(f"{web or CTRL_O_LABEL}\tCtrl+O")
        # From the repository list it opens the repository, in any view.
        in_repo_list = GhViewerFrame._pane_index(self, self._current_focus()) == 0
        self._act_open_web.Enable(web is not None or in_repo_list)
        back = self._back_label()
        self._act_back.SetItemLabel(
            f"{back.replace('&', '&&')} (Backspace)" if back else "Back (Backspace)")
        self._act_back.Enable(back is not None)
        self._act_clear_filter.Enable(bool(self.filter_text))

        runs = self.view_mode in (VIEW_WORKFLOW, VIEW_JOBS)
        self._act_run_jobs.Enable(self.view_mode == VIEW_WORKFLOW)
        for entry in (self._act_run_failed, self._act_run_rerun, self._act_run_cancel):
            entry.Enable(runs)
        # Only offer the site once we know there is one — the Pages views are
        # reachable on a repo that publishes nothing.
        self._act_open_site.Enable(
            self.view_mode in (VIEW_PAGES, VIEW_PAGEFILES) and self.pages_site is not None
        )
        self._act_select_branch.Enable(self.view_mode in (VIEW_COMMITS, VIEW_CODE))
        self._act_select_branch.SetItemLabel(
            "Select Branch or Tag…\tCtrl+B" if self.view_mode == VIEW_CODE
            else "Select Branch…\tCtrl+B")
        # Always on, so Ctrl+Shift+B is never silent: it says what it needs.
        self._act_compare.Enable(True)
        compare_with = COMPARE_WITH_LABELS.get(self.view_mode)
        self._act_compare_with.Enable(compare_with is not None)
        self._act_compare_with.SetItemLabel(compare_with or COMPARE_WITH_LABELS[VIEW_BRANCHES])
        comparison = GhViewerFrame._comparison(self)
        for entry in (self._act_compare_next, self._act_compare_swap, self._act_compare_pull,
                      self._act_compare_summary, self._act_compare_web):
            entry.Enable(comparison is not None)
        self._act_compare_pull.SetItemLabel(
            f"Open Pull Request #{comparison.pull.number} (P)"
            if comparison is not None and comparison.pull else "Create Pull Request… (P)")
        changes = self.view_mode in (VIEW_ISSUES, VIEW_COMMITS, VIEW_HISTORY, VIEW_COMPARE)
        self._act_changed_files.Enable(changes)
        # Always on, so Ctrl+Shift+X and Ctrl+Shift+E are never silent:
        # _diff_action says what to select when there is nothing to diff.
        self._act_copy_diff.Enable(True)
        self._act_open_diff.Enable(True)
        self._act_file_history.Enable(self.view_mode == VIEW_CODE)
        self._act_blame.Enable(self.view_mode == VIEW_CODE)
        self._act_whole_file.Enable(self.view_mode == VIEW_FILES)
        self._act_comment_line.Enable(
            self.view_mode == VIEW_FILES and isinstance(self._files_of, Item))
        noun = " ".join(w if w == "or" else w.capitalize()
                        for w in GhViewerFrame._nav_noun(self).split())
        self._act_next_comment.SetItemLabel(f"Next {noun}\tAlt+N")
        self._act_prev_comment.SetItemLabel(f"Previous {noun}\tAlt+P")
        # An artifact has no page of its own on github.com to link to.
        linkable = self.view_mode != VIEW_ARTIFACTS
        self._act_copy_link.Enable(linkable)
        self._act_copy_markdown.Enable(linkable)
        noun = self._COPY_IDENT_NOUNS.get(self.view_mode, "Name")
        self._act_copy_ident.SetItemLabel(f"Copy {noun}\tCtrl+Shift+I")

    def _switch_view(self, mode: str, load: bool = True) -> None:
        """Switch to a different view mode (issues, branches, commits, etc.).

        ``load=False`` sets the view up without fetching, for a caller that
        already has its contents (Backspace back to the Activity feed).
        """
        if self.view_mode == mode:
            return
        # Every view but Favorites and Activity is a view *of a repo*. Refuse rather than
        # switch to an empty list, and put the radio check back where it was —
        # the menu item has already toggled itself by the time we get here.
        if mode not in REPOLESS_VIEWS and not self.repo:
            self._update_menu_checks()
            self._announce("Select a repository first.")
            return
        self.view_mode = mode
        # Reset per-view drill-down context and filter when leaving a view
        if mode != VIEW_COMMITS:
            self.commit_branch = ""
        if mode != VIEW_ARTIFACTS:
            self.artifacts_run = None
        if mode != VIEW_JOBS:
            self.jobs_run = None
        if mode != VIEW_ASSETS:
            self.assets_release = None
        if mode not in (VIEW_FILES, VIEW_COMPARE):
            self._files_of = None
            self._files_back = None
        if mode != VIEW_CODE:
            GhViewerFrame._reset_code(self)
        if mode != VIEW_HISTORY:
            self._history_of = None
            self._history_back = None
        if mode != VIEW_ISSUES:
            self.label_filter = ""
            self.milestone_filter = None
            self._say_milestone = False
        if mode not in (VIEW_PAGES, VIEW_PAGEFILES):
            self.pages_site = None
        if mode != getattr(self, "_return_view", VIEW_ISSUES):
            # The way back to the list is from the view it opened in, where G
            # or Enter left you; anywhere else Backspace means something of
            # its own.
            self._return_to = None
        self.filter_text = ""  # clear filter on view switch
        # Update columns for the new view
        self.columns = settings.load_columns(_view_columns(mode))
        self._rebuild_columns()
        self._update_menu_checks()
        self.current_limit = self.page_size
        # Keep the repo list in step with the view however you got there —
        # Ctrl+Shift+A or the View menu as much as the list itself — so Tab
        # back to it lands on the entry for what you are looking at.
        self._restore_repo_selection(None)
        if not load:
            return
        if mode == VIEW_FAVORITES:
            self._load_favorites_view()
        elif self.repo or mode in FEED_VIEWS:
            self._load_items()

    # ── Event binding ───────────────────────────────────────────────────

    def _bind_events(self) -> None:
        self.Bind(wx.EVT_LISTBOX_DCLICK, self.on_repo_activated, self.repo_list)
        self.repo_list.Bind(wx.EVT_CHAR_HOOK, self.on_repo_key_down)
        self.repo_list.Bind(wx.EVT_CONTEXT_MENU, self.on_repo_context_menu)
        # The two widgets emit different event families, so the bindings differ
        # even though the handlers are shared. The handlers below take their
        # row from list_ctrl.GetFirstSelected() rather than off the event, which
        # is what lets one set of handlers serve both.
        if IS_MAC:
            self.Bind(wx.dataview.EVT_DATAVIEW_SELECTION_CHANGED,
                      self.on_item_selected, self.list_ctrl)
            self.Bind(wx.dataview.EVT_DATAVIEW_ITEM_ACTIVATED,
                      self.on_item_activated, self.list_ctrl)
            self.Bind(wx.dataview.EVT_DATAVIEW_ITEM_CONTEXT_MENU,
                      self.on_item_context_menu, self.list_ctrl)
            # DataViewCtrl has no EVT_LIST_KEY_DOWN equivalent. EVT_KEY_DOWN
            # carries the same key codes; on_list_key_down already Skip()s
            # anything it does not claim, so arrow-key navigation still works.
            self.list_ctrl.Bind(wx.EVT_KEY_DOWN, self.on_list_key_down)
        else:
            self.Bind(wx.EVT_LIST_ITEM_SELECTED, self.on_item_selected, self.list_ctrl)
            self.Bind(wx.EVT_LIST_ITEM_ACTIVATED, self.on_item_activated, self.list_ctrl)
            # EVT_CONTEXT_MENU, not EVT_LIST_ITEM_RIGHT_CLICK: the latter is the
            # mouse alone, and the Applications key and Shift+F10 must open the
            # menu too. A right-click on a row raises this as well.
            self.list_ctrl.Bind(wx.EVT_CONTEXT_MENU, self.on_item_context_menu)
            self.Bind(wx.EVT_LIST_KEY_DOWN, self.on_list_key_down, self.list_ctrl)
            self.list_ctrl.Bind(wx.EVT_CHAR, self.on_list_char)
        self.details_text.Bind(wx.EVT_CHAR_HOOK, self.on_details_key_down)
        # Frame-level, so Insert/Delete in the Labels view work wherever focus
        # is — including the details panel, which is where the text describing
        # them is read. EVT_LIST_KEY_DOWN only fires for the list itself, which
        # made that text an instruction you could read but not follow.
        self.Bind(wx.EVT_CHAR_HOOK, self.on_char_hook)
        self.Bind(wx.EVT_MENU, self.on_refresh, id=ID_REFRESH)
        self.Bind(wx.EVT_MENU, self.on_open_repo, id=ID_OPEN_REPO)
        self.Bind(wx.EVT_MENU, self.on_remove_repo, id=ID_REMOVE_REPO)
        self.Bind(wx.EVT_MENU, self.on_hidden_repos, id=ID_HIDDEN_REPOS)
        self.Bind(wx.EVT_MENU, lambda e: self.on_archive_repo(), id=ID_ARCHIVE_REPO)
        self.Bind(wx.EVT_MENU, lambda e: self.on_delete_repo(), id=ID_DELETE_REPO)
        self.Bind(wx.EVT_MENU, self.on_open_browser, id=ID_OPEN_BROWSER)
        self.Bind(wx.EVT_MENU, self.on_close_item, id=ID_CLOSE_ITEM)
        self.Bind(wx.EVT_MENU, self.on_reopen, id=ID_REOPEN)
        self.Bind(wx.EVT_MENU, self.on_comment, id=ID_COMMENT)
        self.Bind(wx.EVT_MENU, lambda e: self._set_milestone_flow(), id=ID_SET_MILESTONE)
        self.Bind(wx.EVT_MENU, lambda e: self._set_nav_mode(settings.NAV_REPOSITORIES),
                  id=ID_NAV_REPOS)
        self.Bind(wx.EVT_MENU, lambda e: self._set_nav_mode(settings.NAV_CATEGORIES),
                  id=ID_NAV_CATEGORIES)
        self.Bind(wx.EVT_MENU, lambda e: self._choose_across_repos(), id=ID_CHOOSE_ACROSS)
        self.Bind(wx.EVT_MENU, lambda e: self._across_jump(1), id=ID_ACROSS_NEXT)
        self.Bind(wx.EVT_MENU, lambda e: self._across_jump(-1), id=ID_ACROSS_PREV)
        self.Bind(wx.EVT_MENU, lambda e: self._toggle_across_flag("latest_release_only"),
                  id=ID_LATEST_RELEASE)
        self.Bind(wx.EVT_MENU, lambda e: self._toggle_across_flag("group_by_repo"),
                  id=ID_GROUP_BY_REPO)
        self.Bind(wx.EVT_MENU, lambda e: self._show_permissions(), id=ID_PERMISSIONS)
        self.Bind(wx.EVT_MENU, lambda e: self._set_labels_flow(), id=ID_SET_LABELS)
        self.Bind(wx.EVT_MENU, lambda e: self._set_assignees_flow(), id=ID_SET_ASSIGNEES)
        self.Bind(wx.EVT_MENU, lambda e: self._set_projects_flow(), id=ID_SET_PROJECTS)
        self.Bind(wx.EVT_MENU, lambda e: self._edit_item_flow(), id=ID_EDIT_ITEM)
        self.Bind(wx.EVT_MENU, lambda e: self._filter_mine(), id=ID_FILTER_MINE)
        self.Bind(wx.EVT_MENU, lambda e: self._filter_ask('assignee'), id=ID_FILTER_ASSIGNEE)
        self.Bind(wx.EVT_MENU, lambda e: self._filter_ask('author'), id=ID_FILTER_AUTHOR)
        self.Bind(wx.EVT_MENU, lambda e: self._filter_my_own(), id=ID_FILTER_MY_OWN)
        self.Bind(wx.EVT_MENU, lambda e: self._filter_toggle('no_milestone'),
                  id=ID_FILTER_NO_MILESTONE)
        self.Bind(wx.EVT_MENU, lambda e: self._filter_toggle('no_assignee'),
                  id=ID_FILTER_NO_ASSIGNEE)
        self.Bind(wx.EVT_MENU, lambda e: self._filter_clear(), id=ID_FILTER_CLEAR)
        self.Bind(wx.EVT_MENU, self.on_new_issue, id=ID_NEW_ISSUE)
        self.Bind(wx.EVT_MENU, lambda e: self._switch_account_flow(), id=ID_SWITCH_ACCOUNT)
        self.Bind(wx.EVT_MENU, lambda e: self._watch_settings_flow(), id=ID_WATCH_SETTINGS)
        self.Bind(wx.EVT_MENU, lambda e: self._search_flow(), id=ID_SEARCH)
        self.Bind(wx.EVT_MENU, lambda e: self.on_item_activated(None), id=ID_CTX_OPEN)
        self.Bind(wx.EVT_MENU, lambda e: self._activate_repo_entry(), id=ID_REPO_OPEN)
        self.Bind(wx.EVT_MENU, lambda e: self._repo_entry_action("browser"), id=ID_REPO_BROWSER)
        self.Bind(wx.EVT_MENU, lambda e: self._search_repo_in_front(), id=ID_SEARCH_REPO)
        self.Bind(wx.EVT_MENU, lambda e: self._read_readme(), id=ID_READ_README)
        self.Bind(wx.EVT_MENU, lambda e: self._search_from_view_menu(), id=ID_VIEW_SEARCH_RESULTS)
        self.Bind(wx.EVT_MENU, lambda e: self._show_run_jobs(), id=ID_RUN_JOBS)
        self.Bind(wx.EVT_MENU, lambda e: self._pr_checks(), id=ID_PR_CHECKS)
        self.Bind(wx.EVT_MENU, lambda e: self._pr_review(), id=ID_PR_REVIEW)
        self.Bind(wx.EVT_MENU, lambda e: self._pr_merge(), id=ID_PR_MERGE)
        self.Bind(wx.EVT_MENU, lambda e: self._pr_toggle_draft(), id=ID_PR_DRAFT)
        self.Bind(wx.EVT_MENU, lambda e: self._pr_request_reviewers(), id=ID_PR_REVIEWERS)
        self.Bind(wx.EVT_MENU, lambda e: self._pr_update_branch(), id=ID_PR_UPDATE)
        self.Bind(wx.EVT_MENU, lambda e: self._show_what_failed(), id=ID_RUN_FAILED)
        self.Bind(wx.EVT_MENU, lambda e: self._rerun_run(), id=ID_RUN_RERUN)
        self.Bind(wx.EVT_MENU, lambda e: self._cancel_run(), id=ID_RUN_CANCEL)
        self.Bind(wx.EVT_MENU, lambda e: self._save_search(), id=ID_SAVE_SEARCH)
        self.Bind(wx.EVT_MENU, lambda e: self._select_category(VIEW_MY_WORK), id=ID_VIEW_MY_WORK)
        self.Bind(wx.EVT_MENU, self.on_goto, id=ID_GOTO)
        self.Bind(wx.EVT_MENU, self.on_filter, id=ID_FILTER)
        self.Bind(wx.EVT_MENU, self.on_new_label, id=ID_NEW_LABEL)
        self.Bind(wx.EVT_MENU, self.on_delete_label, id=ID_DELETE_LABEL)
        self.Bind(wx.EVT_MENU, self.on_delete_item, id=ID_DELETE_ITEM)
        self.Bind(wx.EVT_MENU, lambda e: self._go_back(), id=ID_BACK)
        self.Bind(wx.EVT_MENU, lambda e: self._clear_filter(), id=ID_CLEAR_FILTER)
        self.Bind(wx.EVT_MENU, lambda e: self._cycle_pane(backward=False), id=ID_NEXT_PANE)
        self.Bind(wx.EVT_MENU, lambda e: self._cycle_pane(backward=True), id=ID_PREV_PANE)
        # Labels and enables follow the selection and the focus, so bring them
        # up to date as a menu opens, not only when the view changes.
        self.Bind(wx.EVT_MENU_OPEN, self._on_menu_open)
        self.Bind(wx.EVT_MENU, self.on_open_pages_site, id=ID_OPEN_PAGES_SITE)
        self.Bind(wx.EVT_MENU, self.on_select_branch, id=ID_SELECT_BRANCH)
        self.Bind(wx.EVT_MENU, self.on_compare_branches, id=ID_COMPARE_BRANCHES)
        self.Bind(wx.EVT_MENU, lambda e: self._compare_with(), id=ID_COMPARE_WITH)
        self.Bind(wx.EVT_MENU, lambda e: self._compare_next_list(), id=ID_COMPARE_NEXT_LIST)
        self.Bind(wx.EVT_MENU, lambda e: self._compare_swap(), id=ID_COMPARE_SWAP)
        self.Bind(wx.EVT_MENU, lambda e: self._compare_pull(), id=ID_COMPARE_PULL)
        self.Bind(wx.EVT_MENU, lambda e: self._compare_say_summary(), id=ID_COMPARE_SUMMARY)
        self.Bind(wx.EVT_MENU, lambda e: self._compare_open_web(), id=ID_COMPARE_WEB)
        self.Bind(wx.EVT_MENU, self.on_view_more, id=ID_VIEW_MORE)
        self.Bind(wx.EVT_MENU, self.on_next_comment, id=ID_NEXT_COMMENT)
        self.Bind(wx.EVT_MENU, self.on_prev_comment, id=ID_PREV_COMMENT)
        self.Bind(wx.EVT_MENU, self.on_quit, id=wx.ID_EXIT)
        self.Bind(wx.EVT_CLOSE, self.on_quit)

    # ── Repo loading ───────────────────────────────────────────────────

    def _load_repos(self) -> None:
        # Another account's repositories, or none yet: see on_remove_repo.
        self._repos_known = False
        self._repos_failed = False
        self._repo_token += 1
        token = self._repo_token
        self._announce("Loading your repositories…")
        if getattr(self, "_nav_mode", settings.NAV_REPOSITORIES) == settings.NAV_CATEGORIES:
            # Categories mode (#130) lists categories, not repositories: shown
            # now, not after GitHub has answered (or failed to).
            self._fill_categories()

        def worker() -> None:
            try:
                listing = list_repos(limit=100)
            except GhError as exc:
                wx.CallAfter(self._on_repos_error, str(exc))
                return
            wx.CallAfter(self._on_repos_loaded, listing, token=token)
            # The counts come after the list, one small call each, so the
            # list is never kept waiting for them. A count that can't be had
            # is left off rather than shown wrong.
            counts = {}
            for entry, count in COUNTED_ENTRIES.items():
                try:
                    counts[entry] = count()
                except GhError:
                    continue
            wx.CallAfter(self._on_category_counts, counts, token)

        threading.Thread(target=worker, daemon=True).start()

    def _on_category_counts(self, counts: dict[str, int], token: int | None = None) -> None:
        if token is not None and token != self._repo_token:
            return  # a later load is on its way with newer numbers
        self._category_counts.update(counts)
        self._refresh_category_labels()

    def _category_label(self, entry: str, label: str) -> str:
        """``Starred Repositories (7)`` once the count is known, else the name."""
        n = self._category_counts.get(entry)
        if n is None:
            return label
        # Notifications counts what is waiting, not what there is.
        unit = " unread" if entry == NOTIFICATIONS_ENTRY else ""
        return f"{label} ({n:,}{unit})"

    def _refresh_category_labels(self) -> None:
        """Put the current counts on the category entries, in place.

        SetString rather than a rebuild, as the Favorites count does, so the
        row you are on in the list stays where it is.
        """
        labels = dict(self._category_entries())
        for i in range(self.repo_list.GetCount()):
            entry = self.repo_list.GetClientData(i)
            if entry in labels:
                self._set_repo_list_label(i, self._category_label(entry, labels[entry]))

    def _category_entries(self) -> list:
        """Every entry after ★ Favorites, in order, with its label: the fixed
        categories, then Shared With Me when there is any."""
        entries = list(CATEGORY_ENTRIES)
        if self._show_shared:
            entries.append((SHARED_ENTRY, SHARED_LABEL))
        return entries

    def _set_repo_list_label(self, i: int, label: str) -> None:
        """Change one repo-list entry's text — only if it actually changes.

        On Windows SetString deletes and re-inserts the row, and on the
        selected row that raises a focus event even when the list doesn't
        have focus, which a screen reader may announce. Rewriting a label to
        the text it already has would do that for nothing.
        """
        if self.repo_list.GetString(i) != label:
            with _quiet_listbox(self.repo_list):
                self.repo_list.SetString(i, label)

    def _on_repos_loaded(self, repos, token: int | None = None) -> None:
        """Build the repository list: from a fresh ``RepoListing``, or from the
        repos already cached (a plain list) for a rebuild."""
        # A load superseded by a later one must not land on top of it. No
        # token means a rebuild from what is already cached, which is always
        # current.
        if token is not None and token != self._repo_token:
            return
        if isinstance(repos, RepoListing):
            # Your own repositories are known now, so removing one can tell
            # whether it is yours (see on_remove_repo).
            self._repos_known = True
            listing, repos = repos, repos.repos
            self._orgs = listing.orgs
            # None is "more than a page", so there is something to show.
            self._show_shared = listing.shared != 0
            counts = {MY_ORGS_ENTRY: len(listing.orgs),
                      SHARED_ENTRY: listing.shared or None}
            for entry, n in counts.items():
                # Unknown now means unknown: not the number from last time.
                if n is None:
                    self._category_counts.pop(entry, None)
                else:
                    self._category_counts[entry] = n
        self._all_repos = repos
        if getattr(self, "_nav_mode", settings.NAV_REPOSITORIES) == settings.NAV_CATEGORIES:
            # Nothing in it depends on the repositories: refilled only if it
            # isn't showing yet, so arrowing isn't interrupted by a rebuild.
            if not (self.repo_list.GetCount()
                    and self.repo_list.GetClientData(0) == CHOOSE_REPOS_ENTRY):
                self._fill_categories()
            return
        # Remember what was selected so the rebuild puts you back on it,
        # rather than at the top of the list while you are arrowing through.
        old = self.repo_list.GetSelection()
        previous = self.repo_list.GetClientData(old) if old != wx.NOT_FOUND else None
        shown = set()
        n_hidden = 0
        with _quiet_listbox(self.repo_list):
            self.repo_list.Clear()
            # The views that aren't of one repository come first, Favorites
            # leading as it always has.
            n_fav = len(self.favorites)
            fav_label = f"★ Favorites ({n_fav})" if n_fav else "★ Favorites"
            self.repo_list.Append(fav_label, clientData=FAVORITES_ENTRY)
            for entry, label in self._category_entries():
                self.repo_list.Append(self._category_label(entry, label), clientData=entry)
            # Saved searches next: Enter runs one.
            for saved in getattr(self, "saved_searches", []):
                self.repo_list.Append(f"🔍 {saved.name}",
                                      clientData=SEARCH_ENTRY_PREFIX + saved.name)
            # Pinned (added-by-URL) repos next, marked with a pin
            # Lower case: GitHub names aren't case-sensitive, and a pin typed as
            # Owner/Repo is the same repository as owner/repo from your account.
            for name in self._pinned_repos:
                if name.lower() in shown:
                    continue
                shown.add(name.lower())
                # If it's also in the gh list, reuse its description
                desc = ""
                for r in repos:
                    if r.get("nameWithOwner", "").lower() == name.lower():
                        desc = r.get("description") or ""
                        break
                label = f"📌 {name} — {desc}" if desc else f"📌 {name}"
                self.repo_list.Append(label, clientData=name)
            # Then the user's own repos. Organizations' are under My
            # Organizations, so a big one can't bury these. Not the ones you
            # removed: GitHub still lists them, so they are left out here.
            hidden = {h.lower() for h in self._hidden_repos}
            for repo in repos:
                name = repo.get("nameWithOwner", "")
                if name.lower() in shown:
                    continue
                if name.lower() in hidden:
                    n_hidden += 1
                    continue
                shown.add(name.lower())
                desc = repo.get("description") or ""
                label = f"{name} — {desc}" if desc else name
                self.repo_list.Append(label, clientData=name)
            self._restore_repo_selection(previous)
        hidden_note = f" ({n_hidden} hidden)" if n_hidden else ""
        self._announce(
            f"Loaded {len(shown)} repositories{hidden_note}. "
            "Select one to view issues and PRs."
        )
        # Take focus only when the list first appears, or when it already has
        # it. A rebuild (after Open Repository, say) must not pull you out of
        # what you are reading — and not when nothing in the app has focus
        # either, which is also what it sees while it is in the background.
        if not self._repos_loaded_once or self._current_focus() is self.repo_list:
            self.repo_list.SetFocus()
        self._repos_loaded_once = True

    def _current_focus(self):
        return wx.Window.FindFocus()

    def _current_entry(self):
        """The repo-list entry for what the right-hand side shows, or None."""
        entry = self._view_entry(self.view_mode)
        if entry:
            return entry
        trail = getattr(self, "_people_trail", None)
        if trail and GhViewerFrame._in_people(self):
            # Someone's followers, repositories or activity: the entry, or the
            # repository, you started from.
            root = trail[0]
            if root["view"] == VIEW_PEOPLE and not root["people"][1]:
                return next((e for e, k in PEOPLE_ENTRIES.items()
                             if k == root["people"][0]), None)
            return GhViewerFrame._view_entry(SimpleNamespace(**{
                "_people": root["people"], "_activity_of": root["activity_of"],
                "_user_repos": root["user_repos"]}), root["view"]) or root["repo"]
        if self.view_mode in SEARCH_VIEWS:
            search = getattr(self, "_search", None)
            for saved in getattr(self, "saved_searches", []):
                if search == (saved.kind, saved.query):
                    return SEARCH_ENTRY_PREFIX + saved.name
            return None
        return self.repo

    def _restore_repo_selection(self, previous) -> None:
        """Select the right row after a rebuild of the repo list.

        Whatever was selected before, if it is still there; otherwise the
        entry for what the right-hand side is showing. If that has gone (a
        pinned repo just removed), select nothing rather than something that
        disagrees with the rest of the window.
        """
        wanted = [previous, self._current_entry()]
        for target in wanted:
            if target is None:
                continue
            for i in range(self.repo_list.GetCount()):
                if self.repo_list.GetClientData(i) == target:
                    self.repo_list.SetSelection(i)
                    return
        if previous is None and not self.repo and self.repo_list.GetCount():
            # First load: start at the top. Not on an empty list — before the
            # repos arrive, or after they failed to — where wx asserts.
            self.repo_list.SetSelection(0)
        else:
            self.repo_list.SetSelection(wx.NOT_FOUND)

    def _on_repos_error(self, msg: str) -> None:
        self._repos_failed = True
        self._announce(f"Error loading repos: {msg}")

    def on_repo_activated(self, event: wx.CommandEvent) -> None:
        """Double-click on repo list — load that repo's items."""
        self._activate_repo_entry()

    def on_repo_key_down(self, event: wx.KeyEvent) -> None:
        """Enter opens the selected entry; F favorites the selected repository."""
        if event.GetKeyCode() == wx.WXK_RETURN:
            self._activate_repo_entry()
            return  # swallow the key
        if event.GetKeyCode() == ord("F") and not self._modifiers_down(event):
            self._favorite_selected_repo()
            return
        if event.GetKeyCode() == wx.WXK_DELETE and not self._modifiers_down(event):
            self.on_remove_repo(None)
            return
        event.Skip()

    def _selected_repo_entry(self) -> RepoEntry | None:
        """The repository selected in the repository list, if it is one."""
        idx = self.repo_list.GetSelection()
        name = self.repo_list.GetClientData(idx) if idx != wx.NOT_FOUND else None
        if not is_repo_entry(name):
            return None
        desc = next((r.get("description") or "" for r in self._all_repos
                     if r.get("nameWithOwner") == name), "")
        return RepoEntry(name, desc, f"https://github.com/{name}")

    def _favorite_selected_repo(self) -> None:
        """F in the repository list: favorite the repository, or unfavorite it."""
        repo = self._selected_repo_entry()
        if repo is None:
            self._announce("Select a repository to favorite.")
            return
        entry = self._build_favorite_entry(repo)
        self.favorites, was_added = toggle_favorite(entry, self.favorites)
        if was_added:
            self._announce("Added to favorites")
        else:
            self._announce("Removed from favorites")
        self._refresh_repo_list_fav_count()
        if self.view_mode == VIEW_FAVORITES:
            self._load_favorites_view()
        else:
            self._redraw_favorite_marks()

    def on_favorite(self, event: wx.CommandEvent) -> None:
        """Actions ▸ Add or Remove Favorite: the repository when the
        repository list has focus, else the row in the list."""
        if self._pane_index(self._current_focus()) == 0:
            self._favorite_selected_repo()
        else:
            self._toggle_favorite()

    def _activate_repo_entry(self) -> None:
        """Open whatever is selected in the repo list: a repo or a pseudo-entry."""
        idx = self.repo_list.GetSelection()
        if idx == wx.NOT_FOUND:
            return
        name = self.repo_list.GetClientData(idx)
        if not name:
            return
        if name == FAVORITES_ENTRY:
            self._select_favorites()
        elif name == CHOOSE_REPOS_ENTRY:
            self._choose_across_repos()
        elif name.startswith(ACROSS_ENTRY_PREFIX):
            self._select_across(name[len(ACROSS_ENTRY_PREFIX):])
        elif name in PEOPLE_ENTRIES:
            self._open_my_people(PEOPLE_ENTRIES[name])
        elif name in ENTRY_VIEWS:
            self._select_category(ENTRY_VIEWS[name])
        elif name.startswith(SEARCH_ENTRY_PREFIX):
            saved = self._saved_search(name[len(SEARCH_ENTRY_PREFIX):])
            if saved:
                self._run_search(saved.kind, saved.query)
        else:
            self._select_repo(name)

    def _select_repo(self, repo: str, view: str = VIEW_ISSUES) -> None:
        if " — " in repo:
            repo = repo.split(" — ")[0].strip()
        self.repo = repo
        self._return_to = None
        self._pending_target = None
        self.current_limit = self.page_size  # reset to first page
        self.filter_text = ""  # clear filter on repo switch
        self.label_filter = ""  # a label of the old repo means nothing here
        self.milestone_filter = None  # nor a milestone
        GhViewerFrame._reset_code(self)  # nor a folder or branch of it
        self._update_actions_menu()  # repo-dependent items (New Label…)
        self._update_title()
        # A new repo opens on its issues, unless asked for another view
        if self.view_mode != view:
            self._switch_view(view)
        else:
            self._load_items()

    def _select_favorites(self) -> None:
        """Switch to the Favorites view — shows all favorited items across repos."""
        self.repo = None
        self._update_title()
        self._update_actions_menu()
        if self.view_mode != VIEW_FAVORITES:
            self._switch_view(VIEW_FAVORITES)
        else:
            self._load_favorites_view()

    def _select_category(self, view: str) -> None:
        """Switch to Activity, Starred or Watched — lists across all repos.

        Unlike Favorites these keep the repository you were in, so Ctrl+1
        after a glance at one takes you straight back to it.
        """
        if view == VIEW_ACTIVITY:
            self._activity_of = ""  # your feed, not someone's from People
            self._activity_org = False
        if self.view_mode != view:
            self._switch_view(view)
        else:
            self.current_limit = self.page_size
            self._load_items()

    def _select_org(self, login: str) -> None:
        """Enter on an organization in My Organizations: its repositories.
        Backspace goes back up to the organizations."""
        if self.view_mode == VIEW_ORG and login != self._org:
            # A filter typed for one organization means nothing in the next.
            self.filter_text = ""
        self._org = login
        self._select_category(VIEW_ORG)

    # ── People (#25) ───────────────────────────────────────────────────
    #
    # People I Follow and My Followers are repo-list entries; View User
    # (Ctrl+U) opens anyone's profile from wherever you are. From a person,
    # Enter lists their repositories, O their followers, W who they follow, S
    # their stars and A what they have done lately, each as deep as you like.
    # _people_trail is the way back: a snapshot of each view you came
    # through, popped by Backspace while one of those views is showing.

    # What a view keeps beyond its view mode, for coming back to it after
    # View User (the snapshot's "context"). _switch_view clears most of these.
    _VIEW_CONTEXT = ("commit_branch", "artifacts_run", "jobs_run", "assets_release",
                     "_files_of", "_files_back", "_compare_list", "_history_of", "_history_back",
                     "label_filter", "milestone_filter", "pages_site", "_org")
    _PEOPLE_TRAIL_MAX = 50

    def _open_my_people(self, kind: str) -> None:
        """People I Follow ("following") or My Followers ("followers"), from
        the repository list or View ▸ View Mode."""
        self._people_trail = []
        if self.view_mode == VIEW_PEOPLE and self._people != (kind, ""):
            self.filter_text = ""  # a filter typed for one list means nothing in the other
        self._people = (kind, "")
        self._read_profile = False
        self._select_category(VIEW_PEOPLE)
        self._update_menu_checks()
        self._restore_repo_selection(None)

    def _in_people(self) -> bool:
        """Whether the view showing was reached through People, so Backspace
        follows _people_trail."""
        view = getattr(self, "view_mode", None)
        return view in (VIEW_PEOPLE, VIEW_USER_REPOS) or (
            view == VIEW_ACTIVITY and bool(getattr(self, "_activity_of", "")))

    def _people_snapshot(self) -> dict:
        """The view showing, to come back to with Backspace."""
        item = self._focused_item()
        snap = {
            "view": self.view_mode, "repo": self.repo, "item": item,
            "row": max(self.list_ctrl.GetFirstSelected(), 0),
            "people": self._people, "user_repos": self._user_repos,
            "activity_of": self._activity_of,
            "activity_org": getattr(self, "_activity_org", False),
            # Still loading: what the list holds is the last view's, so
            # coming back reloads rather than drawing those.
            "items": (list(self._view_source())
                      if getattr(self, "_landed_token", None) == self._fetch_token else None),
            "more": self._activity_more,
            "limit": self.current_limit, "filter_text": self.filter_text,
            "return_to": self._return_to,
            "return_view": getattr(self, "_return_view", VIEW_ISSUES),
            "context": {name: getattr(self, name, None) for name in self._VIEW_CONTEXT},
        }
        if self.view_mode == VIEW_CODE:
            snap["code"] = self._code_snapshot(item)
        return snap

    def _push_people(self) -> None:
        """Save the view showing as the next step back. From outside People
        a new trail starts, except in a repository opened from someone's
        repositories, whose way back leads into People still."""
        return_to = getattr(self, "_return_to", None)
        if not self._in_people() and not (return_to and return_to[0] == VIEW_USER_REPOS):
            self._people_trail = []
        self._people_trail.append(self._people_snapshot())
        if len(self._people_trail) > self._PEOPLE_TRAIL_MAX:
            # The first step is the way out to where you started: keep it.
            del self._people_trail[1]

    def _snapshot_label(self, snap: dict, lower: bool = False) -> str:
        """The name of the view a snapshot was taken in, as _view_label
        names a view: "People I Follow", "alice's Repositories", "Issues"."""
        context = snap.get("context") or {}
        view_of = SimpleNamespace(
            view_mode=snap["view"], _people=snap["people"], _user_repos=snap["user_repos"],
            _activity_of=snap["activity_of"], _org=context.get("_org") or "")
        return GhViewerFrame._view_label(view_of, snap["view"], lower=lower)

    def _selected_person(self) -> Person | None:
        """The person selected in People, or None (said aloud)."""
        item = self._focused_item() if self.view_mode == VIEW_PEOPLE else None
        if not isinstance(item, Person):
            self._tell("Select a person first.")
            return None
        return item

    def _person_people(self, kind: str) -> None:
        """O and W on a person: their followers, or the people they follow."""
        person = self._selected_person()
        if person is None:
            return
        if person.is_org:
            self._tell(f"{person.login} is an organization; it has no followers or "
                       "following to list here.")
            return
        self._push_people()
        self.filter_text = ""
        self._read_profile = False
        self._people = (kind, "" if person.is_viewer else person.login)
        self._show_people_view(VIEW_PEOPLE)

    def _person_repos(self, kind: str = "repos") -> None:
        """Enter on a person: their repositories; S: the ones they starred."""
        person = self._selected_person()
        if person is None:
            return
        if kind == "starred" and person.is_org:
            self._tell(f"{person.login} is an organization; organizations don't star "
                       "repositories.")
            return
        self._push_people()
        self._user_repos = (kind, person.login)
        self._show_people_view(VIEW_USER_REPOS)

    def _person_activity(self) -> None:
        """A on a person: what they have done in public lately."""
        person = self._selected_person()
        if person is None:
            return
        self._push_people()
        self._activity_of, self._activity_org = person.login, person.is_org
        self._show_people_view(VIEW_ACTIVITY)

    def _people_back(self) -> None:
        """Backspace through People: the view before, as it was, on the row
        you left."""
        snap = self._people_trail.pop()
        view = snap["view"]
        label = self._snapshot_label(snap, lower=True)
        self._people, self._user_repos = snap["people"], snap["user_repos"]
        self._activity_of = snap["activity_of"]
        self._activity_org = snap.get("activity_org", False)
        self._read_profile = False
        item = snap["item"]
        focus = item if item is not None else snap["row"]
        if snap["items"] is None and view != VIEW_CODE:
            # Left while it was still loading: load it again.
            self._restore_view(snap)
        elif view in (VIEW_PEOPLE, VIEW_USER_REPOS) or (view == VIEW_ACTIVITY
                                                         and snap["activity_of"]):
            self._switch_view(view, load=False)
            self.current_limit, self.filter_text = snap["limit"], snap["filter_text"]
            self._return_to, self._return_view = snap["return_to"], snap["return_view"]
            token = self._begin_fetch()
            if view == VIEW_PEOPLE:
                self._on_people_loaded(token, snap["items"], None, focus)
            elif view == VIEW_USER_REPOS:
                self._on_repo_list_loaded(token, snap["items"], focus)
            else:
                self._on_activity_loaded(token, snap["items"], bool(snap["more"]), focus)
            self._update_menu_checks()
            self._restore_repo_selection(None)
        else:
            self._restore_view(snap)
        self._announce(f"Back to {label}")

    def _restore_view(self, snap: dict) -> None:
        """Back from View User to the view it was chosen in: the same
        repository, view, drill-down and row. Lists that were read whole are
        drawn again from what was read; the rest are fetched again and land
        on the same item."""
        view, item = snap["view"], snap["item"]
        if view not in REPOLESS_VIEWS:
            self.repo = snap["repo"]
        if view == VIEW_CODE and snap.get("code"):
            self._restore_code(snap["code"])
            self._update_title()
            self._restore_repo_selection(None)
            return
        self._switch_view(view, load=False)
        for name, value in snap["context"].items():
            setattr(self, name, value)
        self.current_limit, self.filter_text = snap["limit"], snap["filter_text"]
        self._return_to, self._return_view = snap["return_to"], snap["return_view"]
        self._update_actions_menu()
        self._update_title()
        self._restore_repo_selection(None)
        items = snap["items"]
        if view == VIEW_FAVORITES:
            self._load_favorites_view(focus=item)
            return
        token = self._begin_fetch()
        if items is None:
            pass  # it hadn't loaded: fetched again below
        elif view == VIEW_ACTIVITY:
            self._on_activity_loaded(token, items, bool(snap["more"]), item)
        elif view == VIEW_MY_WORK:
            self._on_my_work_loaded(token, items, item)
        elif view in ACROSS_VIEWS and self._across_matches(view):
            self._on_across_loaded(token, self._across_result, item)
        elif view in SEARCH_VIEWS:
            self._on_search_loaded(token, items, self._search_total, item)
        elif view in REPO_LIST_VIEWS:
            self._on_repo_list_loaded(token, items, item)
        elif view == VIEW_ORGS:
            self._on_orgs_loaded(token, items, snap["row"])
        elif view == VIEW_GISTS:
            self._on_gists_loaded(token, items, None, snap["row"])
        else:
            items = None
        if items is None:
            # Fetched again, landing on the same item, or else the same row.
            self._pending_focus_row = snap["row"]
            self._url_fallback_row = snap["row"]
            self._load_items()
            url = getattr(item, "url", "") or ""
            if url:
                self._set_pending_target(view, "url", url)

    def _show_people_view(self, view: str) -> None:
        """Show ``view`` (People or a list of repositories) for the
        _people or _user_repos just set: loaded afresh when it is already
        the view."""
        if self.view_mode == view:
            self.current_limit = self.page_size
            self._load_items()
            self._update_menu_checks()
            self._restore_repo_selection(None)
        else:
            self._switch_view(view)

    def _repo_people(self, kind: str) -> None:
        """Actions ▸ Stargazers, Watchers or Forks: of the repository in
        front of you. Backspace comes back here."""
        repo = self._repo_in_front()
        if not repo:
            self._tell("Select a repository first.")
            return
        self._push_people()
        self.filter_text = ""
        self._read_profile = False
        if kind == "forks":
            self._user_repos = ("forks", repo)
            self._show_people_view(VIEW_USER_REPOS)
        else:
            self._people = (kind, repo)
            self._show_people_view(VIEW_PEOPLE)

    def _view_user_flow(self) -> None:
        """View User (Ctrl+U): anyone's profile, offering the people the
        selected item names (its author first), or a name typed."""
        item = self._focused_item()
        suggestions = peopleview.people_of(item, self.repo or "") if item is not None else (
            peopleview.people_of(None, self.repo or ""))
        dlg = ViewUserDialog(self, suggestions)
        try:
            if dlg.ShowModal() != wx.ID_OK:
                return
            login = dlg.login()
        finally:
            dlg.Destroy()
        if not login:
            return
        if not peopleview.is_login(login):
            self._tell(f"{login} isn't a GitHub user name.")
            return
        self._view_user(login)

    def _view_user(self, login: str) -> None:
        """Open ``login``'s profile: a list of one, read from the top when it
        arrives. Backspace comes back here."""
        self._push_people()
        self.filter_text = ""
        self._people = ("user", login)
        self._read_profile = True
        self._show_people_view(VIEW_PEOPLE)

    def _on_people_loaded(self, token: int, people: list, count=None, focus=0) -> None:
        """A list of people, or View User's one profile."""
        if not self._fetch_is_current(token):
            return  # the user has moved on; these belong to a view they left
        self.git_items = people
        self.items = []
        filtered = self._populate_filtered_list(people)
        kind, login = self._people
        entry = self._view_entry(VIEW_PEOPLE)
        if entry:
            if len(people) < self.current_limit:
                count = len(people)  # all of them, so newer than the startup count
            if count is not None and self._category_counts.get(entry) != count:
                self._category_counts[entry] = count
                self._refresh_category_labels()
        message = peopleview.status_message(kind, login, people, self.current_limit)
        keys = keys_hint(
            enter_hint(VIEW_PEOPLE) if people else "",
            ctrl_o_hint(VIEW_PEOPLE) if people else "",
            peopleview.person_keys(people),
            "" if kind == "user" or not people else "Ctrl++=view more",
            "R=refresh", "Ctrl+F=filter")
        self._set_view_status(message, keys)
        self._update_title()
        self._update_actions_menu()
        read = getattr(self, "_read_profile", False)
        self._read_profile = False
        if not people:
            self.details_text.SetValue(
                message if kind == "user" else peopleview.empty_text(kind, login))
            announce.announce(message, announce.RESULT)
            return
        row = focus if isinstance(focus, int) else max(self._row_of(focus), 0)
        if filtered:
            wx.CallLater(100, self._focus_list, row)
            if read and kind == "user":
                # View User goes into the profile, as opening an address goes
                # into what it points to; Backspace comes out to its row.
                wx.CallLater(150, self._if_still_current, token, self._read_item)

    def _show_person_details(self, idx: int) -> None:
        """A person's profile. A row of a list leaves out their stars (too
        slow to count for a page of people); they are read once the
        selection rests on it, as a gist's files are."""
        if idx < 0 or idx >= len(self.git_items) or not isinstance(self.git_items[idx], Person):
            self.details_text.Clear()
            return
        person = self.git_items[idx]
        self.details_text.SetValue(peopleview.person_details(person))
        self._comment_positions = []
        self._current_comment = -1
        if not person.full and not person.is_org:
            self._fetch_person_later(person, self._detail_gen)

    def _fetch_person_later(self, person: Person, gen: int) -> None:
        def worker() -> None:
            # A follow or unfollow after this read began outdates what it
            # says about following; see _on_person_fetched.
            follows = self._follow_count.get(person.login, 0)
            try:
                got = fetch_person(person.login)
            except GhError:
                got = None  # the row's profile stands; nothing to say
            wx.CallAfter(self._on_person_fetched, gen, person, got, follows)

        def start() -> None:
            if gen == self._detail_gen:
                threading.Thread(target=worker, daemon=True).start()

        wx.CallLater(250, start)

    def _on_person_fetched(self, gen: int, person: Person, got: Person | None,
                           follows: int = 0) -> None:
        if got is None or got.is_org:
            return
        # Kept on the row's own Person, so coming back to it needs no fetch.
        names = ["starred", "repos", "repos_public", "following", "follows_you", "status",
                 "full"]
        if self._follow_count.get(person.login, 0) == follows:
            names += ["you_follow", "followers"]  # no follow since the read began
        for name in names:
            setattr(person, name, getattr(got, name))
        if not self._shows(VIEW_PEOPLE, person, gen):
            return
        self._redraw_profile(person)

    def _redraw_profile(self, person: Person) -> None:
        """Draw ``person``'s profile again, the caret kept on the same line
        when you are reading it (a line may change length, the count of
        lines before it doesn't)."""
        text = self.details_text
        reading = self.FindFocus() is text
        line = 0
        if reading:
            caret = _text_index(text.GetValue(), text.GetInsertionPoint())
            line = text.GetValue().count("\n", 0, caret)
        value = peopleview.person_details(person)
        text.SetValue(value)
        if reading:
            starts = [0] + [i + 1 for i, ch in enumerate(value) if ch == "\n"]
            text.SetInsertionPoint(_ctrl_pos(value, starts[min(line, len(starts) - 1)]))

    def _follow_person(self, follow: bool) -> None:
        """Insert follows the selected person, Delete unfollows them."""
        person = self._selected_person()
        if person is None:
            return
        if person.is_org:
            self._tell(f"{person.login} is an organization; GHManage follows people, "
                       "not organizations.")
            return
        if person.is_viewer:
            self._tell("That's you.")
            return
        if follow and person.you_follow:
            self._tell(f"You already follow {person.login}.")
            return
        if not follow and not person.you_follow:
            self._tell(f"You don't follow {person.login}.")
            return
        if person.login in self._follow_pending:
            self._tell(f"Still {'following' if follow else 'unfollowing'} {person.login}…")
            return
        self._follow_pending.add(person.login)
        self._follow_count[person.login] = self._follow_count.get(person.login, 0) + 1
        self._announce(f"{'Following' if follow else 'Unfollowing'} {person.login}…")

        def worker() -> None:
            try:
                (follow_user if follow else unfollow_user)(person.login)
            except GhError as exc:
                wx.CallAfter(self._on_follow_done, person, follow, exc)
                return
            wx.CallAfter(self._on_follow_done, person, follow, None)

        threading.Thread(target=worker, daemon=True).start()

    def _on_follow_done(self, person: Person, follow: bool, exc: GhError | None) -> None:
        self._follow_pending.discard(person.login)
        verb = "follow" if follow else "unfollow"
        if isinstance(exc, MissingScope):
            self._permission_needed("Follow" if follow else "Unfollow",
                                    f"Couldn't {verb} {person.login}", exc)
            return
        if exc is not None:
            self._tell(f"Couldn't {verb} {person.login}: {exc}")
            return
        person.you_follow = follow
        if person.followers is not None:
            person.followers = max(0, person.followers + (1 if follow else -1))
        count = self._category_counts.get(FOLLOWING_ENTRY)
        if count is not None:
            self._category_counts[FOLLOWING_ENTRY] = max(0, count + (1 if follow else -1))
            self._refresh_category_labels()
        # The row stays, so Insert puts back what Delete took away; its
        # Connection and Followers say what changed.
        if self.view_mode == VIEW_PEOPLE:
            row = self._row_of(person)
            if row >= 0:
                self._redraw_row(row, person)
                if row == self.list_ctrl.GetFirstSelected():
                    self._redraw_profile(person)
        self._update_actions_menu()
        self._tell(f"Now following {person.login}." if follow
                   else f"Unfollowed {person.login}.")

    # ── Item loading ───────────────────────────────────────────────────

    def _begin_fetch(self) -> int:
        """Claim the list for a new load and invalidate any still in flight.

        Fetches run on background threads and come back through `wx.CallAfter`,
        so a slow one can land long after the user has moved on — the issues of
        a big repo arriving into the Labels view, filling it with blank rows
        under the wrong columns and a status bar describing a different view.
        Nothing cancels a `gh` call, so instead every load takes a token and the
        handlers ignore results that are no longer the current one.
        """
        self._fetch_token += 1
        # A landing to be said belongs to the load that was just replaced.
        self._speak_landing = False
        self._landing_files = False
        return self._fetch_token

    def _fetch_is_current(self, token: int) -> bool:
        """True if `token` is still the load whose results the list wants."""
        return token == self._fetch_token

    def _load_favorites_view(self, focus=None) -> None:
        """Populate the list with all favorited items (mixed types, cross-repo).

        ``focus`` is a favorite to land on (Backspace from a repository
        opened from here), found by its address since the list is reread.
        """
        # Favorites load synchronously from disk, but still take a token — an
        # in-flight repo fetch must not land on top of them.
        self._begin_fetch()
        self._set_view_status("Loading favorites…")
        self.details_text.Clear()
        self.favorites = load_favorites()
        self.git_items = list(self.favorites)  # favorites are stored as git_items for the list
        self.items = []
        filtered = self._populate_filtered_list(self.favorites)
        n = len(self.favorites)
        self._set_view_status(
            f"★ Favorites — {n} item{'s' if n != 1 else ''}.",
            keys_hint(enter_hint(VIEW_FAVORITES), ctrl_o_hint(VIEW_FAVORITES),
                      "F=unfavorite  Ctrl+F=filter"),
        )
        self._update_title()
        url = getattr(focus, "url", None)
        row = next((i for i, f in enumerate(self._shown) if url and f.url == url), 0)
        if filtered:
            wx.CallLater(100, self._focus_list, row)

    def _load_items(self) -> None:
        # Categories mode (#130): land back on the row you were on after View
        # More or R; merged lists interleave, so by its address, not number.
        across_focus = (getattr(self._focused_item(), "url", "") or 0) \
            if self.view_mode in ACROSS_VIEWS and getattr(self, "_shown", None) else 0
        # Name the view as well as the repo: after a Ctrl+<n> switch this is the
        # first confirmation of where you landed.
        view_label = self._VIEW_LABELS.get(self.view_mode, self.view_mode)
        if self.view_mode == VIEW_ACTIVITY and getattr(self, "_activity_of", ""):
            self._set_view_status(f"Loading {self._view_label(VIEW_ACTIVITY, lower=True)}…")
            self._activity_more = None
        elif self.view_mode == VIEW_PEOPLE:
            self._set_view_status(f"Loading {self._view_label(VIEW_PEOPLE, lower=True)}…")
        elif self.view_mode == VIEW_ACTIVITY:
            self._set_view_status("Loading your activity feed…")
            self._activity_more = None  # unknown until this load lands
        elif self.view_mode == VIEW_NOTIFICATIONS:
            self._set_view_status("Loading your notifications…")
            self._notif_more = None
        elif self.view_mode == VIEW_MY_WORK:
            self._set_view_status("Finding what needs you — five searches, a few seconds…")
        elif self.view_mode in SEARCH_VIEWS:
            query = self._search[1] if self._search else ""
            self._set_view_status(f"Searching GitHub for {query}…")
        elif self.view_mode == VIEW_ORG:
            self._set_view_status(f"Loading {self._org}'s repositories…")
        elif self.view_mode == VIEW_ORGS:
            self._set_view_status("Loading your organizations…")
        elif self.view_mode in REPO_LIST_VIEWS:
            self._set_view_status(f"Loading {self._view_label(self.view_mode, lower=True)}…")
        elif self.view_mode == VIEW_GISTS:
            self._set_view_status("Loading your gists…")
        elif self.view_mode in ACROSS_VIEWS:
            n = len(settings.load_across_repos())
            self._set_view_status(
                f"Reading {across.LABELS[ACROSS_KIND_OF[self.view_mode]].lower()} from "
                f"{n} {'repository' if n == 1 else 'repositories'}…")
        else:
            self._set_view_status(f"Loading {view_label} for {self.repo}…")
        self.list_ctrl.DeleteAllItems()
        self._shown = []
        self.details_text.Clear()
        # Read the view and repo once, here on the UI thread, so the worker
        # cannot see them change halfway through and dispatch on a mix of both.
        token = self._begin_fetch()
        view = self.view_mode
        limit = self.current_limit
        commit_branch = self.commit_branch
        files_of = getattr(self, "_files_of", None)
        code_ref, code_path = getattr(self, "_code_ref", ""), getattr(self, "_code_path", "")
        # Read README: this load of Files lands on the README. One load only.
        readme = view == VIEW_CODE and getattr(self, "_code_readme", None) == self.repo
        self._code_readme = None
        history_of = getattr(self, "_history_of", None)
        repo = self.repo
        state = self.state_filter
        include_read = self._include_read
        milestone = getattr(self, "milestone_filter", None)
        across_repos = settings.load_across_repos()
        # Each repository is asked for ACROSS_PAGE, and View More asks each
        # for that many more: a page of 100 from each of ten repositories
        # would be a thousand rows, and slow.
        across_limit = ACROSS_PAGE * max(1, limit // max(getattr(self, "page_size", 100), 1))
        latest_only = settings.load_flag("latest_release_only", True)
        item_filter = getattr(self, "item_filter", None)
        tabs = getattr(self, "tab_filter", "both")
        if view in ACROSS_VIEWS:
            # Not the last category's: a sort or grouping change while this
            # loads mustn't draw that one again.
            self._across_result = None
        org = self._org
        org_logins = [o.login for o in self._orgs]
        people = getattr(self, "_people", ("following", ""))
        user_repos = getattr(self, "_user_repos", ("repos", ""))
        activity_of = getattr(self, "_activity_of", "")
        activity_org = getattr(self, "_activity_org", False)
        entry = self._view_entry(view) if view in REPO_LIST_VIEWS else None
        search = self._search
        # View More in a search: what is already listed, to add the next page to
        more_of, self._search_more = getattr(self, "_search_more", None), None
        focus_row, self._pending_focus_row = self._pending_focus_row, 0

        def worker() -> None:
            try:
                if view in ACROSS_VIEWS:
                    kind = ACROSS_KIND_OF[view]
                    result = across.fetch(
                        kind, across_repos, across_limit, state, latest_only,
                        item_filter if kind == "issues" else None,
                        progress=lambda d, n: wx.CallAfter(self._across_progress, token, kind, d, n),
                        tabs=tabs)
                    wx.CallAfter(self._on_across_loaded, token, result, across_focus)
                elif view == VIEW_ISSUES:
                    issues = []
                    prs = []
                    if self.tab_filter in ("issues", "both"):
                        issues = fetch_issues(
                            self.repo, self.state_filter, self.current_limit,
                            self.label_filter, milestone, self.item_filter,
                        )
                    if self.tab_filter in ("prs", "both"):
                        prs = fetch_prs(
                            self.repo, self.state_filter, self.current_limit,
                            self.label_filter, milestone, self.item_filter,
                        )
                    combined = sort_items(issues + prs, self.sort_order)
                    wx.CallAfter(
                        self._on_items_loaded, token, combined, len(issues), len(prs)
                    )
                elif view == VIEW_BRANCHES:
                    # Read alongside the list, so a row usually arrives whole:
                    # filling one in later makes a screen reader read it twice.
                    counts = BRANCH_COUNT_POOL.submit(read_branch_counts, repo, limit)
                    branches = fetch_branches(self.repo, self.current_limit)
                    try:
                        apply_branch_counts(branches, *counts.result(BRANCH_COUNT_WAIT))
                        wx.CallAfter(self._on_git_items_loaded, token, branches, "branches")
                    except FutureTimeout:
                        # The rows are worth having without them on a big repository.
                        wx.CallAfter(self._on_git_items_loaded, token, branches, "branches")
                        wx.CallAfter(self._on_branch_counts, token, branches, *counts.result())
                elif view == VIEW_COMMITS and commit_branch == ALL_BRANCHES:
                    commits, unread = fetch_all_branch_commits(self.repo, limit)
                    wx.CallAfter(self._on_all_branch_commits_loaded, token, commits, unread)
                elif view == VIEW_COMMITS:
                    commits = fetch_commits(self.repo, commit_branch, limit)
                    wx.CallAfter(self._on_git_items_loaded, token, commits, "commits")
                elif view == VIEW_TAGS:
                    tags = fetch_tags(self.repo, self.current_limit)
                    wx.CallAfter(self._on_git_items_loaded, token, tags, "tags")
                elif view == VIEW_RELEASES:
                    releases = fetch_releases(self.repo, self.current_limit)
                    wx.CallAfter(self._on_git_items_loaded, token, releases, "releases")
                elif view == VIEW_WORKFLOWS:
                    workflows = fetch_workflows(self.repo, self.current_limit)
                    wx.CallAfter(self._on_git_items_loaded, token, workflows, "workflows")
                elif view == VIEW_LABELS:
                    labels = fetch_labels(self.repo, self.current_limit)
                    wx.CallAfter(self._on_git_items_loaded, token, labels, "labels")
                elif view == VIEW_WORKFLOW:
                    runs = fetch_workflow_runs(self.repo, self.current_limit)
                    wx.CallAfter(self._on_git_items_loaded, token, runs, "workflow runs")
                elif view == VIEW_ARTIFACTS:
                    if self.artifacts_run:
                        arts = fetch_run_artifacts(
                            self.repo, self.artifacts_run.run_id, self.current_limit
                        )
                        wx.CallAfter(self._on_git_items_loaded, token, arts, "artifacts")
                    else:
                        wx.CallAfter(self._on_git_items_loaded, token, [], "artifacts")
                elif view == VIEW_JOBS:
                    run = self.jobs_run
                    jobs = fetch_run_jobs(self.repo, run.run_id) if run else []
                    # The run as it is now, not as it was when J was pressed:
                    # it may have finished, or been rerun, since.
                    fresh = fetch_workflow_run(self.repo, run.run_id) if run else None
                    wx.CallAfter(self._on_jobs_loaded, token, jobs, fresh)
                elif view == VIEW_COMPARE or (view == VIEW_FILES
                                              and isinstance(files_of, CompareResult)):
                    self._read_comparison(token, repo, files_of)
                elif view == VIEW_FILES:
                    note, head = "", ""
                    if isinstance(files_of, Item):
                        # The commit these lines are of, read first: a line
                        # comment is refused if the pull request has moved on
                        # from it (see _comment_on_line).
                        try:
                            head = fetch_pr_head_sha(files_of.url)
                        except GhError:
                            head = ""
                        files = fetch_pr_files(files_of.url)
                        # The files still show if their comments can't be read.
                        try:
                            GhViewerFrame._attach_comments(
                                files, fetch_pr_review_comments(files_of.url))
                        except GhError as exc:
                            note = f"Couldn't read the review comments: {exc}"
                    elif isinstance(files_of, Commit):
                        files = fetch_commit_files(self.repo, files_of.sha)
                    else:
                        files = []
                    wx.CallAfter(self._on_files_loaded, token, files, note, head)
                elif view == VIEW_CODE:
                    ref = code_ref or fetch_default_branch(repo) or "HEAD"
                    path, note, readme_path = code_path, "", ""
                    if readme:
                        try:
                            readme_path = fetch_readme_path(repo) or ""
                        except GhError as exc:
                            note = f"Couldn't find the README: {exc}"
                        else:
                            if readme_path:
                                path = readme_path.rpartition("/")[0]
                            else:
                                note = f"{repo} has no README."
                    try:
                        entries, cut = fetch_repo_folder(repo, ref, path)
                    except GhError as exc:
                        if not path or "404" not in str(exc):
                            raise
                        # Not on this branch or tag: its top instead.
                        note = f"{path} isn't on {ref}, so this is the top."
                        path = ""
                        entries, cut = fetch_repo_folder(repo, ref, path)
                    wx.CallAfter(self._on_code_loaded, token, ref, path, entries, cut, note,
                                 readme_path)
                elif view == VIEW_HISTORY:
                    commits = (fetch_file_history(repo, history_of[1], history_of[0], limit)
                               if history_of else [])
                    wx.CallAfter(self._on_history_loaded, token, commits)
                elif view == VIEW_ASSETS:
                    if self.assets_release:
                        assets = fetch_release_assets(
                            self.repo,
                            self.assets_release.id,
                            self.assets_release.tag,
                            self.current_limit,
                        )
                        wx.CallAfter(self._on_git_items_loaded, token, assets, "assets")
                    else:
                        wx.CallAfter(self._on_git_items_loaded, token, [], "assets")
                elif view == VIEW_MY_WORK:
                    work, capped, failed = fetch_my_work()
                    wx.CallAfter(self._on_my_work_loaded, token, work, focus_row, capped, failed)
                elif view in SEARCH_VIEWS:
                    if not search:
                        wx.CallAfter(self._on_search_loaded, token, [], 0, 0)
                    else:
                        fetch = search_issues if view == VIEW_SEARCH_ISSUES else search_repos
                        if more_of:
                            offset = (len(more_of) // 100) * 100
                            found, total = fetch(search[1], 100, offset)
                            have = {getattr(x, "url", "") for x in more_of}
                            found = more_of + [x for x in found if getattr(x, "url", "") not in have]
                        else:
                            found, total = fetch(search[1], limit)
                        wx.CallAfter(self._on_search_loaded, token, found, total, focus_row)
                elif view == VIEW_NOTIFICATIONS:
                    notes, more = fetch_notifications(limit, include_read)
                    wx.CallAfter(self._on_notifications_loaded, token, notes, more, focus_row)
                elif view == VIEW_ACTIVITY:
                    events, more = (fetch_activity(limit, of=activity_of, org=activity_org) if activity_of
                                    else fetch_activity(limit))
                    wx.CallAfter(self._on_activity_loaded, token, events, more, focus_row)
                elif view == VIEW_ORGS:
                    wx.CallAfter(self._on_orgs_loaded, token, fetch_orgs(), focus_row)
                elif view == VIEW_PEOPLE:
                    kind, login = people
                    count = None
                    if kind == "user":
                        person = fetch_person(login)
                        found = [person] if person else []
                    else:
                        found = fetch_people(kind, login, limit)
                        if not login and len(found) >= limit:
                            try:
                                count = (count_following if kind == "following"
                                         else count_followers)()
                            except GhError:
                                pass
                    wx.CallAfter(self._on_people_loaded, token, found, count, focus_row)
                elif view in REPO_LIST_VIEWS:
                    if view == VIEW_ORG:
                        repos = fetch_org_repos(org, limit)
                    elif view == VIEW_SHARED:
                        repos = fetch_shared_repos(limit, org_logins)
                    elif view == VIEW_STARRED:
                        repos = fetch_starred_repos(limit)
                    elif view == VIEW_USER_REPOS:
                        kind, login = user_repos
                        if kind == "starred":
                            repos = fetch_user_starred(login, limit)
                        elif kind == "forks":
                            repos = fetch_repo_forks(login, limit)
                        else:
                            # Yours with your private ones; anyone else's public.
                            mine = login.lower() == gh_data.current_login().lower()
                            repos = fetch_user_repos(login, limit, viewer=mine)
                    else:
                        repos = fetch_watched_repos(limit)
                    # A full page may not be all of them; ask for the count
                    # so the entry in the repo list stays true. Organizations
                    # and Shared were counted with the repo list.
                    count = None
                    if len(repos) >= limit and entry in COUNTED_ENTRIES:
                        try:
                            count = COUNTED_ENTRIES[entry]()
                        except GhError:
                            pass
                    wx.CallAfter(self._on_repo_list_loaded, token, repos, focus_row, count)
                elif view == VIEW_SECURITY:
                    report = fetch_security_alerts(repo, state, limit)
                    wx.CallAfter(self._on_security_loaded, token, report, state)
                elif view == VIEW_GISTS:
                    gists = fetch_gists(limit)
                    count = None
                    if len(gists) >= limit:
                        try:
                            count = count_gists()
                        except GhError:
                            pass
                    wx.CallAfter(self._on_gists_loaded, token, gists, count, focus_row)
                elif view == VIEW_INSIGHTS:
                    insights = fetch_insights(repo, INSIGHT_CONTRIBUTORS)
                    wx.CallAfter(self._on_insights_loaded, token, insights)
                elif view == VIEW_MILESTONES:
                    milestones = fetch_milestones(repo, state, limit)
                    wx.CallAfter(self._on_milestones_loaded, token, milestones, state)
                elif view == VIEW_DISCUSSIONS:
                    result = fetch_discussions(repo, state, limit)
                    wx.CallAfter(self._on_discussions_loaded, token, result, state)
                elif view == VIEW_PAGES:
                    # The config comes first: with Pages off it is the whole
                    # answer, and when it is on it says where to read the rest.
                    site = fetch_pages_site(self.repo)
                    builds = fetch_pages_builds(self.repo, self.current_limit) if site else []
                    wx.CallAfter(self._on_pages_loaded, token, site, builds)
                elif view == VIEW_PAGEFILES:
                    # Normally arrived at from the Pages view, which has already
                    # fetched the config; re-fetch only when it hasn't.
                    site = self.pages_site or fetch_pages_site(self.repo)
                    files = fetch_pages_files(self.repo, site, self.current_limit) if site else []
                    wx.CallAfter(self._on_pagefiles_loaded, token, site, files)
            except GhError as exc:
                wx.CallAfter(self._on_fetch_error, token, str(exc))
                return

        threading.Thread(target=worker, daemon=True).start()

    def _item_label(self, item, col: str) -> str:
        """Get the display value for a single column, with mode-aware formatting."""
        values = _row_values(item, self.columns)
        val = values.get(col, "")
        column = _view_columns(self.view_mode).column(col)
        position = self.columns.index(col) if col in self.columns else 0
        text = cell_text(column, val, self.list_mode == "full" and names_cell(position))
        # Full mode, where a row says what each thing is, also says which two
        # are being compared: at the row's end, since it isn't a column of the
        # list to choose or lay out. In the last cell with something in it, as
        # a screen reader names the cell it reads: not "Comments: Comparing".
        comparison = GhViewerFrame._comparison_in_hand(self)
        if comparison is not None and self.list_mode == "full":
            last = next((c for c in reversed(self.columns) if (values.get(c) or "").strip()),
                        self.columns[0])
            if col == last:
                return compareview.with_naming(text, comparison)
        return text

    def _favorite_prefix(self, item) -> str:
        """Return '★ ' if the item is in favorites, else empty string."""
        if isinstance(item, ActivityEvent):
            # An event is starred when what it is about is a favorite; many
            # events share the repo's address and must not all light up.
            url = item.subject_url
        else:
            url = getattr(item, "url", "") or ""
        if url and is_favorite(url, self.favorites):
            return "★ "
        return ""

    # View-mode display labels for the window title
    _VIEW_LABELS = {
        VIEW_ISSUES: "Issues",
        VIEW_BRANCHES: "Branches",
        VIEW_COMMITS: "Commits",
        VIEW_TAGS: "Tags",
        VIEW_RELEASES: "Releases",
        VIEW_WORKFLOWS: "Workflows",
        VIEW_WORKFLOW: "Workflow Runs",
        VIEW_ARTIFACTS: "Artifacts",
        VIEW_JOBS: "Jobs",
        VIEW_ASSETS: "Release Assets",
        VIEW_FILES: "Changed Files",
        VIEW_CODE: "Files",
        VIEW_HISTORY: "File History",
        VIEW_COMPARE: "Comparison",
        VIEW_LABELS: "Labels",
        VIEW_FAVORITES: "Favorites",
        VIEW_PAGES: "GitHub Pages",
        VIEW_PAGEFILES: "Published Pages",
        VIEW_ACTIVITY: "Activity",
        VIEW_STARRED: "Starred Repositories",
        VIEW_WATCHED: "Watched Repositories",
        VIEW_NOTIFICATIONS: "Notifications",
        VIEW_MY_WORK: "My Work",
        VIEW_SEARCH_ISSUES: "Search Results",
        VIEW_SEARCH_REPOS: "Repository Search Results",
        VIEW_ORGS: "My Organizations",
        VIEW_ORG: "Organization Repositories",
        VIEW_SHARED: SHARED_LABEL,
        VIEW_SECURITY: "Security Alerts",
        VIEW_DISCUSSIONS: "Discussions",
        VIEW_MILESTONES: "Milestones",
        VIEW_INSIGHTS: "Insights",
        VIEW_GISTS: "Gists",
        VIEW_PEOPLE: "People",
        VIEW_USER_REPOS: "Repositories",
        **{view: f"{across.LABELS[kind]} Across Repositories"
           for kind, view in ACROSS_VIEW_OF.items()},
    }

    def _view_label(self, view: str, lower: bool = False) -> str:
        """A view's name for titles and messages. An organization's carries
        its name, which keeps its capitals when the rest is lowered."""
        org = getattr(self, "_org", "")
        if view == VIEW_ORG and org:
            return f"{org} {'repositories' if lower else 'Repositories'}"
        if view == VIEW_PEOPLE:
            kind, login = getattr(self, "_people", ("following", ""))
            return peopleview.people_label(kind, login, lower=lower)
        if view == VIEW_USER_REPOS:
            kind, login = getattr(self, "_user_repos", ("repos", ""))
            return peopleview.repos_label(kind, login, lower=lower)
        if view == VIEW_ACTIVITY and getattr(self, "_activity_of", ""):
            return peopleview.activity_label(self._activity_of, lower=lower)
        if view == VIEW_SHARED and lower:
            return "repositories shared with you"  # "back to shared with me" isn't English
        label = GhViewerFrame._VIEW_LABELS.get(view, view.title())
        return label.lower() if lower else label

    def _view_entry(self, view: str):
        """The repo-list entry standing for ``view``, or None. An
        organization's repositories are reached through My Organizations."""
        if view == VIEW_ORG:
            return MY_ORGS_ENTRY
        if view == VIEW_PEOPLE:
            kind, login = getattr(self, "_people", ("following", ""))
            if login:
                return None
            return next((e for e, k in PEOPLE_ENTRIES.items() if k == kind), None)
        if view == VIEW_USER_REPOS or (view == VIEW_ACTIVITY
                                       and getattr(self, "_activity_of", "")):
            return None
        if view in ACROSS_KIND_OF:
            return ACROSS_ENTRY_PREFIX + ACROSS_KIND_OF[view]
        return VIEW_ENTRIES.get(view)

    def _update_title(self) -> None:
        """Set the window title: <view> [<branch>] — <repo> — ghviewer."""
        view_label = self._view_label(self.view_mode)
        parts: list[str] = [view_label]
        # Include branch where it matters (commits view)
        if self.view_mode == VIEW_COMMITS and self.commit_branch:
            parts.append(_commit_branch_label(self.commit_branch))
        # Include the run being drilled into (artifacts view)
        if self.view_mode == VIEW_ARTIFACTS and self.artifacts_run:
            parts.append(f"run #{self.artifacts_run.run_number} {self.artifacts_run.name}")
        if self.view_mode == VIEW_JOBS and self.jobs_run:
            parts.append(f"run #{self.jobs_run.run_number} {self.jobs_run.name}")
        # Include the release being drilled into (assets view)
        if self.view_mode == VIEW_ASSETS and self.assets_release:
            parts.append(self.assets_release.tag or self.assets_release.name)
        if self.view_mode in (VIEW_FILES, VIEW_COMPARE) and self._files_of is not None:
            parts.append(self._files_of_label())
        if self.view_mode == VIEW_CODE:
            parts.append(self._code_where())
        if self.view_mode == VIEW_HISTORY and self._history_of:
            parts.append(f"{self._history_of[1]} {self._history_of[2]}".strip())
        # Include the label the issues list is restricted to
        if self.view_mode == VIEW_ISSUES and self.label_filter:
            parts.append(f"label: {self.label_filter}")
        milestone = getattr(self, "milestone_filter", None)
        if self.view_mode == VIEW_ISSUES and milestone is not None:
            parts.append(f"milestone: {milestone.title}")
        item_filter = getattr(self, "item_filter", None)
        if self.view_mode == VIEW_ISSUES and item_filter is not None and item_filter.active:
            parts.append(item_filter.describe())
        if self.repo and self.view_mode not in REPOLESS_VIEWS:
            parts.append(self.repo)
        parts.append("ghviewer")
        self.SetTitle(" — ".join(parts))
        self._update_list_label()

    def _update_list_label(self) -> None:
        """Keep the item list's visible label and accessible name in step.

        Called from _update_title, which already runs on every view, repo and
        drill-down change, so the list announces what it is currently showing.
        Both are set: the StaticText is what a sighted user reads and what a
        screen reader may pick up as the associated label, and SetName is the
        control's own accessible name for when it does not.
        """
        label = self._view_label(self.view_mode)
        if self.view_mode == VIEW_CODE:
            # Where you are, as the issue asked: "Files: src/ on main".
            label = f"{label}: {self._code_where()}"
        elif self.view_mode == VIEW_HISTORY and self._history_of:
            label = f"{label}: {self._history_of[1]} {self._history_of[2]}".strip()
        comparison = GhViewerFrame._comparison(self)
        if comparison is not None:
            which = getattr(self, "_compare_list", compareview.FILES)
            label = f"{compareview.LIST_NAMES[which]}: {compareview.name(comparison)}"
        self.list_label.SetLabel(label)
        _name(self.list_ctrl, label)

    def _populate_filtered_list(self, source_items: list, use_favorite_prefix: bool = False) -> None:
        """Populate the list ctrl with items that match the current filter.

        ``source_items`` is the full unfiltered list (self.items, self.git_items,
        or self.favorites). Only items matching ``self.filter_text`` are shown.
        """
        self.list_ctrl.DeleteAllItems()
        filtered = [it for it in source_items if self._matches_filter(it)]
        self._shown = filtered
        # This load has landed: what the list holds is this view's.
        self._landed_token = getattr(self, "_fetch_token", 0)
        for i, item in enumerate(filtered):
            prefix = self._favorite_prefix(item) if use_favorite_prefix else ""
            for j, col in enumerate(self.columns):
                label = self._item_label(item, col)
                if j == 0:
                    self.list_ctrl.InsertItem(i, prefix + label)
                else:
                    self.list_ctrl.SetItem(i, j, label)
        self._update_filter_status()
        return filtered

    def _on_items_loaded(
        self, token: int, items: list[Item], n_issues: int, n_prs: int
    ) -> None:
        if not self._fetch_is_current(token):
            return  # the user has moved on; these belong to a view they left
        self.items = items
        self.git_items = []
        filtered = self._populate_filtered_list(items, use_favorite_prefix=True)
        # Note fork→parent redirection in the status bar
        upstream = parent_repo(self.repo)
        source = f"{self.repo} (issues from upstream {upstream})" if upstream else self.repo
        label_info = f" labelled '{self.label_filter}'" if self.label_filter else ""
        label_hint = "  Backspace=back to labels" if self.label_filter else ""
        milestone = getattr(self, "milestone_filter", None)
        if milestone is not None:
            label_info = f" in milestone '{milestone.title}'"
            label_hint = "  Backspace=back to milestones"
        item_filter = getattr(self, "item_filter", None)
        if item_filter is not None and item_filter.active:
            label_info += f", {item_filter.describe()}"
        if self._return_to:
            back = self._view_label(self._return_to[0], lower=True)
            label_hint = f"  Backspace=back to {back}"
        unsized = ""
        if any(it.is_pr and not getattr(it, "has_stats", True) for it in items):
            unsized = (" GitHub took too long to measure these pull requests, so Changes "
                       "and Files are blank.")
        self._set_view_status(
            f"{source} — {n_issues} issues, {n_prs} PRs ({self.state_filter}){label_info}. "
            f"Showing up to {self.current_limit} newest.{unsized}",
            keys_hint(enter_hint(VIEW_ISSUES), "H=changed files", ctrl_o_hint(VIEW_ISSUES),
                      "M=comment  I=milestone  L=labels  A=assignees  P=projects  E=edit  N=new issue  K=checks  V=review  C=close  O=reopen  "
                      "F=favorite  Ctrl++=view more  R=refresh  Ctrl+F=filter", label_hint),
        )
        self._update_title()
        row = self._take_pending_row(items, token)
        say_milestone = getattr(self, "_say_milestone", False)
        self._say_milestone = False
        if not items and label_info:
            # Enter on a milestone or label that has nothing in this state:
            # focus stays put, so say so rather than leave silence.
            which = "" if self.state_filter == "all" else f"{self.state_filter} "
            said = f"No {which}issues or PRs{label_info}."
            if self.state_filter != "all":
                said += " View, State, All shows every one."
            self.details_text.SetValue(said)
            announce.announce(said, announce.STATUS)
        if filtered:
            wx.CallLater(100, self._focus_list, row)
            milestone = getattr(self, "milestone_filter", None)
            if milestone is not None and say_milestone:
                # Once, after Enter on it, and behind the first row: said when
                # Enter was pressed, it came seconds before the list (NVDA run).
                wx.CallLater(150, announce.announce, f"Milestone {milestone.title}",
                             announce.STATUS)

    def _on_jobs_loaded(self, token: int, jobs: list, fresh) -> None:
        if not self._fetch_is_current(token):
            return
        if fresh is not None and self.jobs_run and fresh.run_id == self.jobs_run.run_id:
            self.jobs_run = fresh
        self._on_git_items_loaded(token, jobs, "jobs")

    def _on_pages_loaded(self, token: int, site: "PagesSite | None", builds: list) -> None:
        """Pages view: keep the site config, list its publish history."""
        if not self._fetch_is_current(token):
            return  # the user has moved on; these belong to a view they left
        # Whether there is a site to open is only known now, after the fetch —
        # the Actions entry was disabled when the view switched.
        self.pages_site = site
        self._update_actions_menu()
        if site is None:
            self._show_pages_disabled()
            return
        self._on_git_items_loaded(token, builds, "publishes")

    def _on_pagefiles_loaded(self, token: int, site: "PagesSite | None", files: list) -> None:
        """Published-pages view: one row per file the site serves."""
        if not self._fetch_is_current(token):
            return
        self.pages_site = site
        self._update_actions_menu()
        if site is None:
            self._show_pages_disabled()
            return
        self._on_git_items_loaded(token, files, "published files")

    def _on_security_loaded(self, token: int, report, state: str) -> None:
        """Security Alerts: the alerts GitHub would show, most severe first,
        and a sentence for each kind it wouldn't (not set up, no rights, or
        gh lacking the security_events permission)."""
        if not self._fetch_is_current(token):
            return  # the user has moved on; these belong to a view they left
        alerts = report.alerts
        self.git_items = alerts
        self.items = []
        filtered = self._populate_filtered_list(alerts, use_favorite_prefix=True)
        message = security_status(self.repo, report, state, self.current_limit)
        keys = "R=refresh  Ctrl+F=filter"
        if alerts:  # nothing to open, or more to show, in an empty list
            keys = keys_hint(enter_hint(VIEW_SECURITY), ctrl_o_hint(VIEW_SECURITY),
                             "F=favorite  Ctrl++=view more", keys)
        self._set_view_status(message, keys)
        self._update_title()
        if not alerts:
            # Nothing in the list to read, so say why here and out loud.
            self.details_text.SetValue(alertview.empty_text(report, state))
            announce.announce(message, announce.STATUS)
            return
        row = self._take_pending_row(alerts, token)
        if filtered:
            wx.CallLater(100, self._focus_list, row)

    def _show_pages_disabled(self) -> None:
        """Pages is switched off for this repo — say so instead of showing nothing.

        An empty list would read the same as a site that has never published,
        so the details panel carries the explanation.
        """
        self.git_items = []
        self.items = []
        self.list_ctrl.DeleteAllItems()
        self._shown = []
        self.details_text.SetValue(
            "GitHub Pages is not enabled for this repository.\n\n"
            "Turn it on under Settings → Pages on github.com, then press R "
            "here to refresh."
        )
        self._announce(f"{self.repo} — GitHub Pages is not enabled.")
        self._update_title()

    def _on_all_branch_commits_loaded(self, token: int, commits: list, unread: int) -> None:
        """Commits on all branches, and how many branches couldn't be read."""
        if not self._fetch_is_current(token):
            return
        self._branches_unread = unread
        self._on_git_items_loaded(token, commits, "commits")
        if unread:
            # The status bar says so too, but a list with gaps is worth hearing
            self._announce(
                f"{unread} branch{'es' if unread != 1 else ''} couldn't be read, "
                "so their commits may be missing."
            )

    def _on_git_items_loaded(self, token: int, items: list, kind: str) -> None:
        """Handle loaded git items (branches, commits, tags, releases, workflow runs)."""
        if not self._fetch_is_current(token):
            return  # the user has moved on; these belong to a view they left
        self.git_items = items
        self.items = []  # clear issues/PRs
        filtered = self._populate_filtered_list(items, use_favorite_prefix=True)
        # Build status text — include branch name for commits view
        branch_info = ""
        if self.view_mode == VIEW_COMMITS:
            branch_info = (f" on {_commit_branch_label(self.commit_branch)}"
                           if self.commit_branch else " on default branch")
        # The view's own keys, after Enter's and Ctrl+O's; Backspace's is
        # added by _set_view_status, where Backspace goes.
        compare_hint = {
            VIEW_BRANCHES: "C=compare with default branch  Ctrl+Shift+B=compare branches",
            VIEW_COMMITS: "H=changed files  C=compare with latest on branch",
            VIEW_TAGS: "C=compare with previous tag",
            VIEW_RELEASES: "C=compare with previous release",
            VIEW_WORKFLOW: "J=jobs  L=what failed  E=rerun  X=cancel  Delete/Ctrl+D=delete run",
            VIEW_JOBS: "L=what failed  E=rerun  X=cancel",
            VIEW_LABELS: "Insert/Ctrl+I=new  Delete/Ctrl+D=delete",
            VIEW_PAGES: "S=open site",
            VIEW_PAGEFILES: "S=open site",
        }.get(self.view_mode, "")
        # Download totals lead the status line where they are the point of the view
        totals = ""
        if self.view_mode == VIEW_RELEASES:
            totals = f" {total_downloads(items):,} downloads across them."
        elif self.view_mode == VIEW_ASSETS:
            totals = f" {sum(a.download_count for a in items):,} downloads in total."
        elif self.view_mode in (VIEW_PAGES, VIEW_PAGEFILES) and self.pages_site:
            # Where the site lives and what it is built from is the thing you
            # came to check, so it leads rather than sitting in the details pane.
            site = self.pages_site
            totals = (
                f" Live at {site.url} — {site.status_display}, "
                f"published from {site.source_branch}{site.source_path}."
            )
        elif (self.view_mode == VIEW_COMMITS and self.commit_branch == ALL_BRANCHES
              and self._branches_unread):
            n = self._branches_unread
            totals = (f" {n} branch{'es' if n != 1 else ''} couldn't be read, "
                      "so their commits may be missing.")
        # Ctrl+B only picks a branch in the Commits view — offering it in the
        # tags, releases, or labels list is advertising a key that answers
        # "Select Branch is only available in Commits view."
        branch_hint = "  Ctrl+B=select branch" if self.view_mode == VIEW_COMMITS else ""
        self._set_view_status(
            f"{self.repo} — {len(items)} {kind}{branch_info}.{totals} "
            f"Showing up to {self.current_limit}.",
            keys_hint(enter_hint(self.view_mode) if items else "",
                      ctrl_o_hint(self.view_mode) if items else "", compare_hint,
                      "" if self.view_mode in NO_MORE_VIEWS else "Ctrl++=view more",
                      "R=refresh", branch_hint, "Ctrl+F=filter"),
        )
        self._update_title()
        target = self._pending_target
        if not items and not (target and target[0] == token and target[1] == self.view_mode):
            # Focus stays on an empty list, which gives a screen reader
            # nothing to say: Enter on a run with no artifacts was silent.
            # Not when an address or favorite is waiting for this load:
            # _take_pending_row says what became of it, and a commit not
            # among these is fetched, so "No commits" would be wrong.
            announce.announce(_empty_list_message(self.view_mode, kind, self.commit_branch),
                              announce.RESULT)
        row = self._take_pending_row(items, token)
        if filtered:
            wx.CallLater(100, self._focus_list, row)

    def _on_activity_loaded(
        self, token: int, events: list, more: bool = False, focus=0,
    ) -> None:
        """Activity view: your feed, newest first.

        ``focus`` is the row to land on, or the event to land on wherever the
        list now shows it (Backspace from a repo reached with G).
        """
        if not self._fetch_is_current(token):
            return  # the user has moved on; these belong to a view they left
        self._activity_more = more
        self.git_items = events
        self.items = []
        filtered = self._populate_filtered_list(events, use_favorite_prefix=True)
        n = len(events)
        if n:
            tail = (
                " Ctrl++ loads older ones." if more
                else " That is all GitHub keeps."
            )
            label = self._view_label(VIEW_ACTIVITY)
            message = f"{label} — {n} event{'s' if n != 1 else ''}, newest first.{tail}"
        elif getattr(self, "_activity_of", ""):
            message = (f"{self._view_label(VIEW_ACTIVITY)} — nothing public in the "
                       "last 90 days.")
            announce.announce(message, announce.RESULT)
        else:
            message = (
                "Activity — nothing yet. The feed shows what happens in "
                "repositories you star or watch and by people you follow."
            )
        self._set_view_status(
            message,
            keys_hint(enter_hint(VIEW_ACTIVITY), ctrl_o_hint(VIEW_ACTIVITY),
                      "G=go to repository  F=favorite  Ctrl++=view more  R=refresh  "
                      "Ctrl+F=filter"),
        )
        self._update_title()
        row = focus if isinstance(focus, int) else max(self._row_of(focus), 0)
        if filtered:
            wx.CallLater(100, self._focus_list, row)

    def _on_notifications_loaded(
        self, token: int, notes: list, more: bool = False, focus=0, fresh: bool = True,
    ) -> None:
        """Notifications view: newest first, unread only unless asked.

        ``focus`` is the row to land on; or the notification to land on
        wherever the list now shows it (Backspace from one opened here); or,
        after View More, the ids already heard, to land on the first new one.
        """
        if not self._fetch_is_current(token):
            return  # the user has moved on; these belong to a view they left
        self._notif_more = more
        if fresh:
            # What this list is, and how far it reaches: Mark All Read marks
            # read only up to the newest thing in it, so nothing that arrived
            # since — unseen — is marked. Not on a restore from Backspace, whose
            # list is as old as when you left it.
            self._notif_loaded_include = self._include_read
            self._notif_loaded_at = max((n.updated_at for n in notes), default="") or \
                _utc_now_iso()
        self.git_items = notes
        self.items = []
        filtered = self._populate_filtered_list(notes, use_favorite_prefix=True)
        if fresh and not self._include_read and not more:
            # Every unread one is here, so the count is known exactly.
            self._category_counts[NOTIFICATIONS_ENTRY] = sum(1 for x in notes if x.unread)
            self._refresh_category_labels()
        self._set_notifications_status()
        self._update_title()
        if isinstance(focus, frozenset):
            # View More: the first notification not on the list before. Rows
            # read or done meanwhile have gone, so a row number would skip.
            row = next((i for i, x in enumerate(self._shown) if x.id not in focus),
                       max(len(self._shown) - 1, 0))
        elif isinstance(focus, int):
            row = focus
        else:
            row = max(self._row_of_id(focus), 0)
        if filtered:
            wx.CallLater(100, self._focus_list, row)

    def _on_search_loaded(self, token: int, results: list, total: int, focus=0) -> None:
        """Search results: issues and PRs, or repositories, across GitHub."""
        if not self._fetch_is_current(token):
            return
        self._search_total = total
        if self.view_mode == VIEW_SEARCH_ISSUES:
            self.items, self.git_items = results, []
            noun = "issue or pull request" if total == 1 else "issues and pull requests"
        else:
            self.git_items, self.items = results, []
            noun = "repository" if total == 1 else "repositories"
        filtered = self._populate_filtered_list(results, use_favorite_prefix=True)
        query = self._search[1] if self._search else ""
        n = len(results)
        if not n:
            message = f"Search — nothing matches {query}."
        else:
            reach = min(total, SEARCH_MAX)
            if n < reach:
                tail = " Ctrl++ loads more."
            elif total > SEARCH_MAX:
                tail = f" GitHub returns at most the first {SEARCH_MAX:,}; narrow the search for the rest."
            else:
                tail = ""
            verb = "matches" if total == 1 else "match"
            message = f"Search — {total:,} {noun} {verb} {query}, showing {n:,}.{tail}"
        self._set_view_status(
            message,
            keys_hint(enter_hint(self.view_mode), ctrl_o_hint(self.view_mode),
                      ("I=milestone  L=labels  A=assignees  P=projects  E=edit  " if self.view_mode == VIEW_SEARCH_ISSUES else "")
                      + "G=go to repository  F=favorite  Ctrl+S=save search  "
                      "Ctrl+Shift+F=new search  Ctrl+F=filter"),
        )
        self._update_title()
        self._restore_repo_selection(None)
        row = focus if isinstance(focus, int) else max(self._row_of(focus), 0)
        if filtered:
            wx.CallLater(100, self._focus_list, row)

    def _on_my_work_loaded(self, token: int, items: list, focus=0,
                           capped: set | None = None, failed: list | None = None) -> None:
        """My Work: open issues and PRs that need you, grouped by why."""
        if not self._fetch_is_current(token):
            return
        self.items, self.git_items = items, []
        filtered = self._populate_filtered_list(items, use_favorite_prefix=True)
        if capped is None:  # restored by Backspace: as it was
            capped = getattr(self, "_my_work_capped", set())
            failed = getattr(self, "_my_work_failed", [])
        self._my_work_capped, self._my_work_failed = capped, failed or []
        self._category_counts[MY_WORK_ENTRY] = len(items)
        self._refresh_category_labels()
        if items:
            counts: dict[str, int] = {}
            for it in items:
                counts[it.why] = counts.get(it.why, 0) + 1
            parts = ", ".join(f"{n}{'+' if why in capped else ''} {why}"
                              for why, n in counts.items())
            message = f"My Work — {len(items)} open: {parts}."
            if capped:
                message += " Lists marked + have more than 100; search finds the rest."
        else:
            message = "My Work — nothing open needs you."
        if self._my_work_failed:
            message += (f" Couldn't load: {', '.join(self._my_work_failed)} — "
                        "GitHub allows 30 searches a minute; R tries again shortly.")
        self._set_view_status(
            message,
            keys_hint(enter_hint(VIEW_MY_WORK), ctrl_o_hint(VIEW_MY_WORK),
                      "I=milestone  L=labels  A=assignees  P=projects  E=edit  G=go to repository  F=favorite  R=refresh  "
                      "Ctrl+F=filter"),
        )
        self._update_title()
        row = focus if isinstance(focus, int) else max(self._row_of(focus), 0)
        if filtered:
            wx.CallLater(100, self._focus_list, row)

    def _set_notifications_status(self) -> None:
        notes = self.git_items
        n = len(notes)
        unread = sum(1 for x in notes if x.unread)
        tail = " Ctrl++ loads more." if self._notif_more else ""
        if not n:
            message = ("Notifications — nothing unread." if not self._include_read
                       else "Notifications — none.")
        elif unread == n and not self._include_read:
            message = f"Notifications — {n:,} unread, newest first.{tail}"
        else:
            message = f"Notifications — {n:,}, {unread:,} unread, newest first.{tail}"
        self._set_view_status(
            message,
            keys_hint(enter_hint(VIEW_NOTIFICATIONS), ctrl_o_hint(VIEW_NOTIFICATIONS),
                      "M=mark read  Delete=done  U=unsubscribe  "
                      f"I={'hide' if self._include_read else 'include'} read  "
                      "G=go to repository  F=favorite  R=refresh  Ctrl+F=filter"),
        )

    def _row_of_id(self, note) -> int:
        """The row showing the notification with ``note``'s id, or -1."""
        nid = getattr(note, "id", None)
        return next((i for i, x in enumerate(self._shown)
                     if isinstance(x, Notification) and x.id == nid), -1)

    def _on_repo_list_loaded(
        self, token: int, repos: list, focus=0, count: int | None = None,
    ) -> None:
        """Starred, Watched, Shared or an organization's: one row per repository.

        ``focus`` is the row to land on, or the repository to land on wherever
        the list now shows it (Backspace from a repo opened from here).
        """
        if not self._fetch_is_current(token):
            return  # the user has moved on; these belong to a view they left
        self.git_items = repos
        self.items = []
        filtered = self._populate_filtered_list(repos, use_favorite_prefix=True)
        n = len(repos)
        label = self._view_label(self.view_mode)
        if n < self.current_limit:
            # The whole list is here, so its length is the count: newer than
            # the one fetched at startup if you have starred something since.
            count = n
        if count is not None and self.view_mode == VIEW_ORG:
            # The count belongs to the organization's row, not an entry.
            for org in self._orgs:
                if org.login == self._org:
                    org.repo_count = count
        elif count is not None and self._view_entry(self.view_mode):
            self._category_counts[self._view_entry(self.view_mode)] = count
            self._refresh_category_labels()
        if n:
            more = " Ctrl++ loads more." if n >= self.current_limit else ""
            message = f"{label} — {n} repositor{'ies' if n != 1 else 'y'}.{more}"
        elif self.view_mode == VIEW_STARRED:
            message = f"{label} — you haven't starred any repositories."
        elif self.view_mode == VIEW_ORG:
            message = f"{label} — none that you can see."
        elif self.view_mode == VIEW_SHARED:
            message = f"{label} — nobody has shared a repository with you."
        elif self.view_mode == VIEW_USER_REPOS:
            kind, login = self._user_repos
            message = (f"{label} — {login} hasn't starred any repositories."
                       if kind == "starred" else f"{label} — {login} has no forks."
                       if kind == "forks" else f"{label} — none that you can see.")
            # Focus stays on an empty list; say why, or S or Forks is silent.
            announce.announce(message, announce.RESULT)
        else:
            message = f"{label} — you aren't watching any repositories."
        self._set_view_status(
            message,
            keys_hint(enter_hint(self.view_mode), ctrl_o_hint(self.view_mode),
                      "F=favorite  Ctrl++=view more  R=refresh  Ctrl+F=filter"),
        )
        self._update_title()
        row = focus if isinstance(focus, int) else max(self._row_of(focus), 0)
        if filtered:
            wx.CallLater(100, self._focus_list, row)

    def _on_orgs_loaded(self, token: int, orgs: list, focus=0) -> None:
        """My Organizations: one row per organization you belong to."""
        if not self._fetch_is_current(token):
            return  # the user has moved on; these belong to a view they left
        self._orgs = orgs
        self.git_items = orgs
        self.items = []
        filtered = self._populate_filtered_list(orgs)
        self._category_counts[MY_ORGS_ENTRY] = len(orgs)
        self._refresh_category_labels()
        n = len(orgs)
        if n:
            message = (f"My Organizations — {n} organization{'s' if n != 1 else ''}, "
                       "the ones you own first.")
        else:
            message = "My Organizations — you don't belong to any organizations."
        self._set_view_status(
            message,
            keys_hint(enter_hint(VIEW_ORGS), ctrl_o_hint(VIEW_ORGS), "R=refresh  Ctrl+F=filter"),
        )
        self._update_title()
        if filtered:
            wx.CallLater(100, self._focus_list, focus if isinstance(focus, int) else 0)

    def _focus_list(self, row: int = 0) -> None:
        """Move keyboard focus to the list and select a row (the first by default)."""
        row = max(0, min(row, self.list_ctrl.GetItemCount() - 1))
        self.list_ctrl.SetFocus()
        self.list_ctrl.Select(row, on=True)
        self.list_ctrl.Focus(row)
        if hasattr(self.list_ctrl, "EnsureVisible"):
            self.list_ctrl.EnsureVisible(row)
        self._show_details(row)

    def _set_pending_target(self, view: str, kind: str, ref: str) -> None:
        """Select ``ref`` when the load just started for ``view`` lands.

        Call right after starting that load (``_select_repo``,
        ``_switch_view``, ``_load_items``), whose token it takes.
        """
        self._pending_target = (self._fetch_token, view, kind, ref)

    def _take_pending_row(self, items: list, token: int) -> int:
        """The row to land on for a pending GitHub address, else the first.

        Only the load the target was set for can take it. Any other load
        that lands means that one was superseded — the user moved on — so the
        target goes with it rather than firing on some later visit. When the
        thing isn't among what loaded, an issue or PR is fetched by number
        (Go To does the same), a commit by SHA; anything else is announced.
        """
        target = self._pending_target
        if not target:
            return 0
        self._pending_target = None
        target_token, view, kind, ref = target
        if target_token != token or view != self.view_mode:
            self._speak_landing = False
            return 0

        def matches(it) -> bool:
            if kind == "same":
                return it is ref
            if kind == "url":
                return getattr(it, "url", "") == ref
            if kind == "item":
                return isinstance(it, Item) and str(it.number) == ref
            if kind == "commit":
                return isinstance(it, Commit) and it.sha.startswith(ref.lower())
            if kind == "release":
                return isinstance(it, Release) and it.tag == ref
            if kind == "run":
                return isinstance(it, WorkflowRun) and str(it.run_id) == ref
            if kind == "discussion":
                return isinstance(it, Discussion) and str(it.number) == ref
            if kind == "discussion_title":
                return isinstance(it, Discussion) and it.title == ref
            if kind == "milestone":
                return isinstance(it, Milestone) and str(it.number) == ref
            # Favorites found by name (FAVORITE_BY_NAME).
            if kind == "tag":
                return isinstance(it, Tag) and it.name == ref
            if kind == "label":
                return isinstance(it, Label) and it.name == ref
            if kind == "workflow":
                return isinstance(it, Workflow) and it.name == ref
            if kind == "alert":
                return isinstance(it, SecurityAlert) and it.url == ref
            return False

        found = next((it for it in items if matches(it)), None)
        row = self._row_of(found) if found is not None else -1
        if row >= 0:
            if kind not in ("same", "url"):
                msg = self._describe_landing(found)
                if getattr(self, "_speak_landing", False) and kind in GO_IN_KINDS:
                    # Opening an address of something you read goes into it,
                    # as Enter on its row would: a pull request's text, a
                    # commit's changed files. Only finding its row left you
                    # in a list (Kelly, cli/cli #14845).
                    wx.CallLater(150, self._if_still_current, token, self._go_in, found, msg)
                else:
                    wx.CallLater(150, self._say_landing, msg)
            return row
        if kind == "url":
            # Not there any more (closed, say): the row it was on.
            return getattr(self, "_url_fallback_row", 0)
        if kind == "same":
            return 0
        # After the list has settled on its first row, or that would land on
        # top of the item these select — and only if that list is still the
        # one on screen when they run.
        if kind == "item":
            wx.CallLater(150, self._if_still_current, token, self._goto_issue, int(ref))
        elif kind == "discussion" and found is None:
            wx.CallLater(150, self._if_still_current, token, self._goto_discussion, int(ref))
        elif kind == "commit":
            wx.CallLater(150, self._if_still_current, token, self._goto_commit, ref)
        elif kind in ("release", "run", "discussion", "discussion_title", "milestone",
                      "tag", "label", "workflow", "alert"):
            # (what it is, the newest of its kind, its kind)
            what, newest, plural = {
                "release": (f"Release {ref}", "newest releases", "releases"),
                "run": (f"Run {ref}", "newest workflow runs", "workflow runs"),
                "discussion": (f"Discussion #{ref}", "most recently active discussions",
                               "discussions"),
                "discussion_title": (f"The discussion “{ref}”",
                                     "most recently active discussions", "discussions"),
                "milestone": ("That milestone", "milestones listed", "milestones"),
                "tag": (f"Tag {ref}", "newest tags", "tags"),
                "label": (f"The label {ref}", "labels listed", "labels"),
                "workflow": (f"The workflow {ref}", "workflows listed", "workflows"),
                "alert": ("That alert", "alerts listed", "alerts"),
            }[kind]
            if found is not None:
                said = f"{what} is hidden by the quick filter. Escape clears it."
            elif items:
                said = f"{what} isn't among the {len(items)} {newest}."
            else:
                said = f"{what} wasn't found: there are no {plural} to show."
            if kind in ("discussion_title", "milestone", "tag", "label", "workflow", "alert"):
                # Enter was pressed to land on it: say aloud that it didn't.
                self._speak_landing = False
                if (kind in ("discussion_title", "milestone")
                        and getattr(self, "state_filter", "all") != "all"):
                    said += " A closed one shows with View, State, All."
                wx.CallLater(150, self._tell, said)
            else:
                wx.CallLater(150, self._say_landing, said)
        return 0

    def _landed_on(self, item, number: int) -> str:
        """Where Go To, or opening an address, landed on an issue or PR:
        an address names what it opened, as its other landings do."""
        if getattr(self, "_speak_landing", False):
            return self._describe_landing(item)
        return f"Jumped to #{number} — {item.title}"

    def _go_in(self, item, msg: str) -> None:
        """After landing on an address's row: what Enter on that row does, if
        the row is still the one selected and focus still on the list (the
        user may have moved). Then where it landed, said after the focus has
        moved, so the move doesn't cut it off."""
        speak = getattr(self, "_speak_landing", False)
        files = getattr(self, "_landing_files", False)
        self._landing_files = False
        if (self._focused_item() is item
                and self._pane_index(self.FindFocus()) == 1):
            # A commit's changed files are a new load, which forgets the
            # landing; so it was read above. An issue at a /pull/N/files
            # address opens as an issue, as GitHub sends it there too.
            if files and getattr(item, "is_pr", False):
                self._show_changed_files()
            else:
                self.on_item_activated(None)
        if speak:
            self._speak_landing = False
            self._tell(msg, announce.STATUS)
        else:
            self._announce(msg)

    def _say_landing(self, msg: str, final: bool = True) -> None:
        """Where opening an address, or an item from Activity, Notifications
        or search, ended up. Said when it came from one of those (which set
        ``_speak_landing``): a big repository takes seconds to load, and
        without it all you hear is a list. Queued behind the row focus lands
        on. Anywhere else, the status bar, as before. ``final=False`` for a
        "fetching…" on the way there."""
        if final:
            # Whatever happened, the …/files wish belonged to this landing.
            self._landing_files = False
        if not getattr(self, "_speak_landing", False):
            self._announce(msg)
            return
        if final:
            self._speak_landing = False
        self._tell(msg, announce.STATUS)

    def _if_still_current(self, token: int, fn, *args) -> None:
        if self._fetch_is_current(token):
            fn(*args)

    @staticmethod
    def _describe_landing(item) -> str:
        if isinstance(item, Item):
            what = "pull request" if item.is_pr else "issue"
            return f"Opened {what} #{item.number} — {item.title}"
        if isinstance(item, Commit):
            return f"Opened commit {item.short_sha} — {_first_line(item.message)}"
        if isinstance(item, Release):
            return f"Opened release {item.tag}"
        if isinstance(item, WorkflowRun):
            return f"Opened run #{item.run_number} {item.name}"
        if isinstance(item, Discussion):
            return f"Opened discussion #{item.number} — {item.title}"
        if isinstance(item, Milestone):
            return f"Milestone {item.title}"
        if isinstance(item, Tag):
            return f"Tag {item.name}"
        if isinstance(item, Label):
            return f"Label {item.name}"
        if isinstance(item, Workflow):
            return f"Workflow {item.name}"
        if isinstance(item, SecurityAlert):
            return f"{item.kind_display} alert {item.number}".strip()
        return "Opened"

    def _goto_discussion(self, number: int) -> None:
        """Show a discussion that isn't in the list (closed, or not among the
        most recently active): fetched, and put at the top."""
        if self.view_mode != VIEW_DISCUSSIONS or not self.repo:
            return
        self._announce(f"Discussion #{number} isn't in this list, fetching…")
        repo, token = self.repo, self._fetch_token

        def worker() -> None:
            try:
                found = fetch_discussion(repo, number)
            except GhError as exc:
                wx.CallAfter(self._on_discussion_fetched, None, repo, token, str(exc), number)
                return
            wx.CallAfter(self._on_discussion_fetched, found, repo, token, "", number)

        threading.Thread(target=worker, daemon=True).start()

    def _on_discussion_fetched(self, found, repo: str, token: int, err: str,
                               number: int) -> None:
        if (self.view_mode != VIEW_DISCUSSIONS or self.repo != repo
                or token != self._fetch_token):
            return  # moved on, or the list was read again since
        if found is None:
            self._tell(f"Couldn't open discussion #{number}: {err}")
            return
        self.filter_text = ""
        self.git_items = [found] + [d for d in self.git_items
                                    if getattr(d, "number", None) != found.number]
        self._populate_filtered_list(self.git_items, use_favorite_prefix=True)
        self._focus_list(0)
        where = "closed, so" if found.closed else "not among the most recently active, so"
        said = (f"Opened discussion #{found.number} — {found.title}. It is {where} "
                "it is shown first.")
        if getattr(self, "_speak_landing", False):
            # Into it, as Enter on its row would: its text and comments.
            wx.CallLater(150, self._if_still_current, token, self._go_in, found, said)
            return
        self._announce(said)
        announce.announce(said, announce.STATUS)

    def _goto_commit(self, sha: str) -> None:
        """Show a commit that isn't in the list: fetched, and put at the top."""
        if self.view_mode != VIEW_COMMITS or not self.repo:
            return
        where = "any branch" if self.commit_branch == ALL_BRANCHES else "this branch"
        self._say_landing(f"Commit {sha[:7]} isn't among the newest on {where}, fetching…",
                          final=False)
        repo, token = self.repo, self._fetch_token

        def worker() -> None:
            try:
                commit = fetch_commit_detail(repo, sha)
            except GhError as exc:
                wx.CallAfter(self._on_fetch_error, token, f"Couldn't fetch commit {sha[:7]}: {exc}")
                return
            wx.CallAfter(self._on_commit_fetched, commit, repo, token)

        threading.Thread(target=worker, daemon=True).start()

    def _on_commit_fetched(self, commit: Commit, repo: str, token: int) -> None:
        # The list it was meant for must still be the one on screen: not
        # another repo, view or branch, nor a refresh of it since.
        if self.view_mode != VIEW_COMMITS or self.repo != repo or token != self._fetch_token:
            return
        self.filter_text = ""
        self.git_items = [commit] + [c for c in self.git_items if c.sha != commit.sha]
        self._populate_filtered_list(self.git_items, use_favorite_prefix=True)
        self._focus_list(0)
        msg = (f"Opened commit {commit.short_sha} — {_first_line(commit.message)}. "
               "It is not among the latest commits listed, so it is shown first.")
        if getattr(self, "_speak_landing", False):
            # Into it, as Enter on its row would: its changed files.
            wx.CallLater(150, self._if_still_current, token, self._go_in, commit, msg)
        else:
            self._say_landing(msg)

    def _on_items_error(self, msg: str) -> None:
        self._announce(f"Error: {msg}")
        self._update_title()

    def _on_fetch_error(self, token: int, msg: str) -> None:
        """Error from a list load — swallowed if that load is no longer current.

        A failure in a view you have already left is not worth replacing the
        status of the view you are now looking at.
        """
        if not self._fetch_is_current(token):
            return
        if self.view_mode == VIEW_ACTIVITY and self._activity_more is None:
            self._activity_more = False  # not loading any more; R tries again
        if self.view_mode == VIEW_NOTIFICATIONS and self._notif_more is None:
            self._notif_more = False
        self._pending_target = None  # its load failed; don't let it fire later
        said = getattr(self, "_speak_landing", False)
        self._on_items_error(msg)
        if said:
            # "Opening…" was said: so is why it didn't.
            self._say_landing(f"Error: {msg}")

    # ── Details panel ──────────────────────────────────────────────────

    def _show_details(self, row: int) -> None:
        """Show details for the item in list row ``row`` in the details panel."""
        self._comment_positions = []
        self._current_comment = -1
        # Text still on its way for the last row is not for this one.
        self._detail_gen = getattr(self, "_detail_gen", 0) + 1
        item = self._row_item(row)
        source = self._view_source()
        idx = next((i for i, it in enumerate(source) if it is item), -1)
        if self.view_mode in ACROSS_ROW_VIEWS:
            self._show_across_details(item)
        elif self.view_mode in ITEM_VIEWS:
            self._show_issue_details(idx)
        elif self.view_mode == VIEW_FILES:
            self._show_file_details(idx)
        elif self.view_mode == VIEW_CODE:
            self._show_code_details(idx)
        elif self.view_mode == VIEW_HISTORY:
            self._show_history_details(idx)
        elif self.view_mode == VIEW_FAVORITES:
            self._show_favorite_details(idx)
        elif self.view_mode == VIEW_SECURITY:
            self._show_security_details(idx)
        elif self.view_mode == VIEW_DISCUSSIONS:
            self._show_discussion_details(idx)
        elif self.view_mode == VIEW_MILESTONES:
            self._show_milestone_details(idx)
        elif self.view_mode == VIEW_INSIGHTS:
            self._show_insight_details(idx)
        elif self.view_mode == VIEW_GISTS:
            self._show_gist_details(idx)
        elif self.view_mode == VIEW_PEOPLE:
            self._show_person_details(idx)
        else:
            self._show_git_details(idx)

    # ── Discussions ─────────────────────────────────────────────────────

    def _on_discussions_loaded(self, token: int, result, state: str) -> None:
        """Discussions: most recently active first; with discussions turned
        off, or none to show, the details panel and speech say so."""
        if not self._fetch_is_current(token):
            return  # the user has moved on; these belong to a view they left
        items = result.items
        self.git_items = items
        self.items = []
        self._discussions_off = not result.enabled
        filtered = self._populate_filtered_list(items, use_favorite_prefix=True)
        message = discussionview.status_message(result, self.repo, state,
                                                self.current_limit)
        keys = "R=refresh  Ctrl+F=filter"
        if items:
            keys = keys_hint(enter_hint(VIEW_DISCUSSIONS), ctrl_o_hint(VIEW_DISCUSSIONS),
                             "M=comment  Alt+N/Alt+P=comments  F=favorite  Ctrl++=view more",
                             keys)
        self._set_view_status(message, keys)
        self._update_title()
        if not items:
            self.details_text.SetValue(discussionview.empty_text(result, self.repo, state))
            announce.announce(message, announce.STATUS)
            if result.enabled:
                # A notification or event about a discussion was on its way
                # here: a closed one is still fetched by its number.
                self._take_pending_row(items, token)
            else:
                self._pending_target = None  # turned off says it all
            return
        row = self._take_pending_row(items, token)
        if filtered:
            wx.CallLater(100, self._focus_list, row)

    def _on_milestones_loaded(self, token: int, milestones: list, state: str) -> None:
        """Milestones: GitHub's order, nearest due date first, then those
        without one."""
        if not self._fetch_is_current(token):
            return  # the user has moved on; these belong to a view they left
        self.git_items = milestones
        self.items = []
        filtered = self._populate_filtered_list(milestones, use_favorite_prefix=True)
        source = self.repo
        if milestones and milestones[0].repo and milestones[0].repo != self.repo:
            source = f"{self.repo} (milestones from upstream {milestones[0].repo})"
        message = milestoneview.status_message(source, milestones, state)
        keys = "R=refresh  Ctrl+F=filter"
        if milestones:
            keys = keys_hint(enter_hint(VIEW_MILESTONES), ctrl_o_hint(VIEW_MILESTONES),
                             "F=favorite  Ctrl++=view more", keys)
        self._set_view_status(message, keys)
        self._update_title()
        row = self._take_pending_row(milestones, token)
        if not milestones:
            which = {"open": "open ", "closed": "closed "}.get(state, "")
            self.details_text.SetValue(f"{source} has no {which}milestones.")
            announce.announce(message, announce.STATUS)
            return
        if filtered:
            wx.CallLater(100, self._focus_list, row)

    def _on_gists_loaded(self, token: int, gists: list, count, focus=0) -> None:
        """Your gists, most recently updated first; the entry in the
        repository list counts them."""
        if not self._fetch_is_current(token):
            return  # the user has moved on; these belong to a view they left
        self.git_items = gists
        self.items = []
        filtered = self._populate_filtered_list(gists, use_favorite_prefix=False)
        if len(gists) < self.current_limit:
            count = len(gists)  # all of them, so newer than the startup count
        if count is not None and self._category_counts.get(GISTS_ENTRY) != count:
            # Only when it changed: relabelling the entry with focus on it
            # makes the screen reader read it again ("Gists (0)" twice).
            self._category_counts[GISTS_ENTRY] = count
            self._refresh_category_labels()
        message = gistview.status_message(gists, self.current_limit)
        keys = "R=refresh"
        if gists:
            keys = keys_hint(enter_hint(VIEW_GISTS), ctrl_o_hint(VIEW_GISTS),
                             "Alt+N/Alt+P=next/previous file  Ctrl++=view more  R=refresh  "
                             "Ctrl+F=filter")
        self._set_view_status(message, keys)
        self._update_title()
        if not gists:
            self.details_text.SetValue("You have no gists. Gists you make on "
                                       "gist.github.com are listed here.")
            announce.announce(message, announce.STATUS)
            return
        row = focus if isinstance(focus, int) else 0
        if filtered:
            wx.CallLater(100, self._focus_list, row)

    def _show_gist_details(self, idx: int) -> None:
        """A gist and, once read (when the selection has rested on it a
        moment), each of its files' text, headed by its name."""
        if idx < 0 or idx >= len(self.git_items):
            self.details_text.Clear()
            return
        item = self.git_items[idx]
        if not isinstance(item, Gist):
            self.details_text.Clear()
            return
        self._render_gist(item)
        if not item.loaded:
            self._fetch_gist_later(item, self._detail_gen)

    def _render_gist(self, item: Gist) -> None:
        text, positions = gistview.gist_text(item)
        self.details_text.SetValue(text)
        self._comment_positions = [(line, 1) for line in positions]
        self._current_comment = -1

    def _fetch_gist_later(self, item: Gist, gen: int) -> None:
        """Read a gist's files once the selection has rested on it, so
        arrowing down the list doesn't read every gist passed."""

        def worker() -> None:
            try:
                got, err = fetch_gist(item.id), ""
            except GhError as exc:
                got, err = None, str(exc)
            wx.CallAfter(self._on_gist_fetched, gen, item, got, err)

        def start() -> None:
            if gen == self._detail_gen:
                threading.Thread(target=worker, daemon=True).start()

        wx.CallLater(250, start)

    def _on_gist_fetched(self, gen: int, item: Gist, got, err: str) -> None:
        if got is not None:
            # Kept on the row's own Gist, so coming back to it needs no fetch.
            item.files, item.files_truncated, item.loaded = got.files, got.files_truncated, True
        if not self._shows(VIEW_GISTS, item, gen):
            return
        reading = self.FindFocus() is self.details_text
        if got is None:
            said = f"Couldn't get the files of {item.title}: {err}"
            text = self.details_text.GetValue()
            self.details_text.SetValue(text.rsplit("\n", 1)[0] + "\n" + said)
            self._announce(said)  # on the status bar, not spoken over the list
            if reading:
                announce.announce(said, announce.STATUS)
            return
        caret = self.details_text.GetInsertionPoint() if reading else 0
        self._render_gist(item)
        if reading:
            # A focused text box's new value isn't read: say it arrived.
            self.details_text.SetInsertionPoint(min(caret, self.details_text.GetLastPosition()))
            n = len(item.files)
            announce.announce(f"Files here: {n}.", announce.STATUS)

    def _on_insights_loaded(self, token: int, insights) -> None:
        """Insights: a row a figure, Section first; what is missing (no push
        access, contributors still being counted) said aloud."""
        if not self._fetch_is_current(token):
            return  # the user has moved on; these belong to a view they left
        rows = insights.rows
        self.git_items = rows
        self.items = []
        filtered = self._populate_filtered_list(rows, use_favorite_prefix=False)
        message = insightview.status_message(self.repo, insights, INSIGHT_CONTRIBUTORS)
        keys = "R=refresh  Ctrl+F=filter"
        if rows:
            keys = keys_hint(enter_hint(VIEW_INSIGHTS), ctrl_o_hint(VIEW_INSIGHTS), keys)
        self._set_view_status(message, keys)
        self._update_title()
        notes = insightview.notes(insights)
        if not rows:
            self.details_text.SetValue(message)
            announce.announce(message, announce.STATUS)
            return

        def land() -> None:
            if not self._fetch_is_current(token):
                return
            if filtered:
                self._focus_list(0)
            if notes:
                # A status, so it waits for the row focus lands on to be read.
                announce.announce(" ".join(notes), announce.STATUS)

        wx.CallLater(100, land)

    def _show_insight_details(self, idx: int) -> None:
        if idx < 0 or idx >= len(self.git_items):
            self.details_text.Clear()
            return
        item = self.git_items[idx]
        if not isinstance(item, InsightRow):
            self.details_text.Clear()
            return
        self.details_text.SetValue(insightview.insight_details(item))

    def _show_milestone_details(self, idx: int) -> None:
        if idx < 0 or idx >= len(self.git_items):
            self.details_text.Clear()
            return
        item = self.git_items[idx]
        if not isinstance(item, Milestone):
            self.details_text.Clear()
            return
        self.details_text.SetValue(milestoneview.milestone_details(item))

    def _show_discussion_details(self, idx: int) -> None:
        """A discussion: its fields and body now, its comments once read
        (fetched when the selection has rested on it a moment)."""
        if idx < 0 or idx >= len(self.git_items):
            self.details_text.Clear()
            return
        item = self.git_items[idx]
        if not isinstance(item, Discussion):
            self.details_text.Clear()
            return
        self._render_discussion(item)
        if item.comments is None and item.comment_count:
            self._fetch_discussion_comments_later(item, self._detail_gen)

    def _render_discussion(self, item: Discussion, keep_place: bool = False) -> None:
        """Put ``item`` in the details panel. With ``keep_place``, the caret
        stays on the line and column it was on, so text arriving under what
        is being read doesn't move it."""
        line = col = 0
        if keep_place:
            old = self.details_text.GetValue()
            caret = _text_index(old, self.details_text.GetInsertionPoint())
            line = old.count("\n", 0, caret)
            col = caret - (old.rfind("\n", 0, caret) + 1)
        text, positions = discussionview.discussion_details(item)
        self.details_text.SetValue(text)
        self._comment_positions = list(positions)
        self._current_comment = -1
        if keep_place and (line or col):
            start = self._line_to_position(line)
            end = self._line_to_position(line + 1)
            self.details_text.SetInsertionPoint(
                _ctrl_pos(text, min(start + col, max(start, end - 1))))
            # Alt+N from here goes on to the next comment after the caret.
            self._current_comment = sum(1 for p in positions if p[0] <= line) - 1

    def _fetch_discussion_comments_later(self, item: Discussion, gen: int) -> None:
        """Read a discussion's comments once the selection has rested on it,
        so arrowing down the list doesn't read every discussion passed."""
        repo = self.repo
        version = item.comments_version

        def worker() -> None:
            try:
                comments, cut = fetch_discussion_comments(repo, item.number)
                err = ""
            except GhError as exc:
                comments, cut, err = None, False, str(exc)
            wx.CallAfter(self._on_discussion_comments, gen, item, comments, cut, err, version)

        def start() -> None:
            if gen == self._detail_gen:
                threading.Thread(target=worker, daemon=True).start()

        wx.CallLater(250, start)

    def _on_discussion_comments(self, gen: int, item: Discussion, comments, cut: bool,
                                err: str, version: int = 0) -> None:
        if version != item.comments_version:
            return  # read again since (after M posted); that reading is newer
        if comments is not None:
            item.comments, item.comments_cut = comments, cut
        if not self._shows(VIEW_DISCUSSIONS, item, gen):
            return
        reading = self.FindFocus() is self.details_text
        if comments is None:
            caret = self.details_text.GetInsertionPoint()
            text = self.details_text.GetValue()
            said = f"Couldn't read the comments: {err}"
            self.details_text.SetValue(text.rsplit("\n", 1)[0] + "\n" + said)
            self.details_text.SetInsertionPoint(caret)
        else:
            self._render_discussion(item, keep_place=reading)
            n = len(comments)
            said = f"{n} comment{'' if n == 1 else 's'} read." if n else ""
        if reading and said:
            # A focused text box's new value isn't read: say it arrived.
            announce.announce(said, announce.STATUS)

    def _comment_on_discussion(self) -> None:
        """M, or Actions > Add Comment, in Discussions: a comment on the
        selected discussion, then its comments read again."""
        if self.view_mode != VIEW_DISCUSSIONS:
            return
        item = self._focused_item()
        if not isinstance(item, Discussion):
            self._tell(f"{self.repo} has discussions turned off."
                       if getattr(self, "_discussions_off", False)
                       else "Select a discussion first.")
            return
        if item.locked:
            self._tell(f"Discussion #{item.number} is locked, so it can't take comments.")
            return
        if getattr(self, "_discussion_comment_busy", False):
            self._tell("Still adding the last comment.")
            return
        dlg = wx.TextEntryDialog(
            self, f"Add a comment to discussion #{item.number}:\n{item.title}",
            "Add Comment", "", style=wx.TE_MULTILINE | wx.OK | wx.CANCEL)
        try:
            if dlg.ShowModal() != wx.ID_OK:
                return
            body = dlg.GetValue().strip()
        finally:
            dlg.Destroy()
        if not body:
            return
        self._discussion_comment_busy = True
        self._announce(f"Adding a comment to discussion #{item.number}…")
        repo = self.repo
        # Any read of the comments still on its way is older than the one
        # after this post.
        item.comments_version += 1

        def worker() -> None:
            # Any failure, not only gh's, comes back to clear the busy flag.
            try:
                add_discussion_comment(item, body)
            except Exception as exc:  # noqa: BLE001
                wx.CallAfter(self._on_discussion_comment_done, item, False, None, False,
                             str(exc))
                return
            try:
                comments, cut = fetch_discussion_comments(repo, item.number)
                err = ""
            except Exception as exc:  # noqa: BLE001
                comments, cut, err = None, False, str(exc)
            wx.CallAfter(self._on_discussion_comment_done, item, True, comments, cut, err)

        threading.Thread(target=worker, daemon=True).start()

    def _on_discussion_comment_done(self, item: Discussion, posted: bool, comments,
                                    cut: bool, err: str) -> None:
        """The comment is in (or isn't): the discussion read again with it,
        the caret kept where it was, and its Comments column brought up to date."""
        self._discussion_comment_busy = False
        if not posted:
            self._tell(f"Couldn't add the comment. {err}".strip())
            return
        msg = f"Comment added to discussion #{item.number}."
        if comments is None:
            item.comment_count += 1
            # What was read is out of date: read it again when next shown.
            item.comments = None
            msg += f" Couldn't read the comments again: {err}"
        else:
            item.comments, item.comments_cut = comments, cut
            item.comment_count = (max(item.comment_count + 1, len(comments)) if cut
                                  else len(comments))
        if self.view_mode == VIEW_DISCUSSIONS:
            row = self._row_of(item)
            if row >= 0:
                self._redraw_row(row, item)
            if self._focused_item() is item:
                self._render_discussion(item, keep_place=True)
                if item.comments is None:
                    self._fetch_discussion_comments_later(item, self._detail_gen)
        self._tell(msg)

    def _show_security_details(self, idx: int) -> None:
        """A security alert: everything GitHub says about it (alertview)."""
        if idx < 0 or idx >= len(self.git_items):
            self.details_text.Clear()
            return
        item = self.git_items[idx]
        if not isinstance(item, SecurityAlert):
            self.details_text.Clear()
            return
        self.details_text.SetValue(alertview.alert_details(item))

    def _show_favorite_details(self, idx: int) -> None:
        """Show details for a favorited item in the details panel."""
        if idx < 0 or idx >= len(self.favorites):
            self.details_text.Clear()
            return
        fav = self.favorites[idx]
        lines = []
        lines.append(f"★ {fav.title}")
        lines.append(f"Type: {fav.item_type}")
        lines.append(f"Repo: {fav.repo}")
        # Pages files were favourited with their address as the subtitle;
        # it is shown under URL already, so don't read it out twice.
        if fav.subtitle and fav.subtitle != fav.url:
            lines.append(f"Detail: {fav.subtitle}")
        if fav.added_at:
            lines.append(f"Favorited: {fav.added_at[:10]}")
        lines.append("URL:")
        lines.append(fav.url or "(none)")
        self.details_text.SetValue("\n".join(lines))

    def _show_issue_details(self, idx: int) -> None:
        """Show details for an issue/PR."""
        if idx < 0 or idx >= len(self.items):
            self.details_text.Clear()
            return
        item = self.items[idx]
        lines = []
        lines.append(f"#{item.number} [{item.kind}] {item.title}")
        if item.repo:
            lines.append(f"Repository: {item.repo}")
        if item.why:
            lines.append(f"On My Work because: {item.why}")
        lines.append(f"State: {item.state_display}")
        lines.append(f"Author: {item.author}")
        lines.append(f"Created: {item.created_at}")
        lines.append(f"Updated: {item.updated_at}")
        lines.append("URL:")
        lines.append(item.url or "(none)")
        if item.labels:
            lines.append(f"Labels: {', '.join(item.labels)}")
        if item.assignees:
            lines.append(f"Assignees: {', '.join(item.assignees)}")
        if item.milestone:
            lines.append(f"Milestone: {item.milestone}")
        if item.projects:
            lines.append(f"Projects: {', '.join(item.projects)}")
        if item.comments and not item.comment_list and item.repo:
            # Search and My Work don't fetch comments; the item's own view does.
            lines.append(f"Comments: {item.comments} (not read in this list)")
        else:
            lines.append(f"Comments: {item.comments}")
        if item.is_pr:
            lines.append(f"Draft: {'Yes' if item.is_draft else 'No'}")
            lines.append(f"Merged: {'Yes' if item.is_merged else 'No'}")
            if item.review_status:
                lines.append(f"Review: {item.review_status}")
            if item.head_branch or item.base_branch:
                lines.append(f"Branches: {item.head_branch} → {item.base_branch}")
            if item.changed_files or item.additions or item.deletions:
                lines.append(f"Changes: +{item.additions} -{item.deletions} ({item.changed_files} files)")
        lines.append("")
        lines.append("─" * 60)
        lines.append("")
        body = item.body or "(no description)"
        # One list entry per text line, so the comment positions recorded
        # below count the same lines _line_to_position does.
        lines.extend(body.splitlines() or [""])
        # Show actual comments if we have them, tracking line positions
        if item.comment_list:
            lines.append("")
            lines.append("─" * 60)
            lines.append(f"Comments ({len(item.comment_list)}):")
            lines.append("─" * 60)
            for i, c in enumerate(item.comment_list):
                lines.append("")
                start_line = len(lines)
                header = f"  Comment {i + 1} of {len(item.comment_list)} — {c['author']} ({c['created_at'][:10] if c['created_at'] else ''}):"
                lines.append(header)
                comment_lines = []
                for body_line in c["body"].splitlines():
                    comment_lines.append(f"    {body_line}")
                lines.extend(comment_lines)
                # Track this comment's position: (line index, number of lines)
                self._comment_positions.append((start_line, len(comment_lines) + 1))
        self.details_text.SetValue("\n".join(lines))

    def _show_git_details(self, idx: int) -> None:
        """Show details for a git item (branch, commit, tag, release, workflow run)."""
        if idx < 0 or idx >= len(self.git_items):
            self.details_text.Clear()
            return
        self.details_text.SetValue(
            "\n".join(GhViewerFrame._git_detail_lines(self, self.git_items[idx])))

    def _git_detail_lines(self, item) -> list[str]:
        """The details panel's lines for a branch, commit, tag, release,
        workflow run and the rest: also used for one from Categories mode
        (#130), under its repository."""
        lines = []
        if isinstance(item, Branch):
            lines.append(f"Branch: {item.name}")
            lines.append(f"Last commit: {item.commit_sha}")
            lines.append(f"Message: {item.commit_message}")
            lines.append(f"Author: {item.commit_author}")
            lines.append(f"Date: {item.commit_date}")
            lines.append(f"Protected: {'Yes' if item.protected else 'No'}")
            if item.ahead is not None and item.behind is not None:
                lines.append(f"Compared with {item.compared_with}: "
                             f"{item.ahead} ahead, {item.behind} behind")
            lines.append("URL:")
            lines.append(item.url or "(none)")
        elif isinstance(item, Commit):
            comparison = GhViewerFrame._comparison(self)
            if comparison is not None:
                lines.append(compareview.naming(comparison))
            lines.append(f"Commit: {item.sha}")
            lines.append(f"Short SHA: {item.short_sha}")
            if len(item.branches) > 1:
                lines.append(f"Branches: {', '.join(item.branches)}")
            elif item.branches:
                lines.append(f"Branch: {item.branches[0]}")
            elif self.commit_branch != ALL_BRANCHES:
                # Opened on its own (Go To, an address): the list's branch.
                # On all branches there is no telling which, so nothing.
                lines.append(f"Branch: {self.commit_branch or 'default branch'}")
            lines.append(f"Author: {item.author}")
            lines.append(f"Date: {item.date}")
            lines.append("URL:")
            lines.append(item.url or "(none)")
            lines.append("")
            lines.append("─" * 60)
            lines.append("")
            lines.append(item.message or "(no message)")
            if item.files:
                lines.append("")
                lines.append("─" * 60)
                lines.append(f"Files changed ({item.files_changed}):")
                lines.append("─" * 60)
                for f in item.files:
                    status = f.get("status", "")
                    fname = f.get("filename", "")
                    adds = f.get("additions", 0)
                    dels = f.get("deletions", 0)
                    lines.append(f"  {status}: {fname} (+{adds} -{dels})")
            if item.additions or item.deletions:
                lines.append("")
                lines.append(f"Total: +{item.additions} -{item.deletions} ({item.files_changed} files)")
        elif isinstance(item, Tag):
            lines.append(f"Tag: {item.name}")
            lines.append(f"Commit: {item.commit_sha}")
            lines.append("URL:")
            lines.append(item.url or "(none)")
        elif isinstance(item, Label):
            lines.append(f"Label: {item.name}")
            lines.append(f"Description: {item.description or '(none)'}")
            lines.append(f"Colour: {'#' + item.color if item.color else '(none)'}")
            lines.append(f"Default label: {'Yes' if item.is_default else 'No'}")
            lines.append("URL:")
            lines.append(item.url or "(none)")
            lines.append("")
            lines.append("─" * 60)
            lines.append("")
            lines.append("Deleting a label strips it from every issue and PR that")
            lines.append("has it, and GitHub offers no way to undo that.")
        elif isinstance(item, Release):
            lines.append(f"Release: {item.name}")
            lines.append(f"Tag: {item.tag}")
            lines.append(f"Date: {item.created_at}")
            lines.append(f"Draft: {'Yes' if item.draft else 'No'}")
            lines.append(f"Prerelease: {'Yes' if item.prerelease else 'No'}")
            lines.append(f"Downloads: {item.downloads:,} across {len(item.assets)} assets")
            lines.append("URL:")
            lines.append(item.url or "(none)")
            if item.assets:
                lines.append("")
                lines.append("─" * 60)
                lines.append("Downloads by asset:")
                lines.append("─" * 60)
                # Most-downloaded first — the number is why you are looking here
                for a in sorted(item.assets, key=lambda x: x.download_count, reverse=True):
                    lines.append(f"  {a.download_count:>7,}  {a.name}  ({a.size_human()})")
            lines.append("")
            lines.append("─" * 60)
            lines.append("")
            lines.append(item.body or "(no release notes)")
        elif isinstance(item, Workflow):
            lines.append(f"Workflow: {item.name}")
            lines.append(f"State: {item.state}")
            lines.append(f"File: {item.path}")
            lines.append(f"ID: {item.id}")
            lines.append("URL:")
            lines.append(item.url or "(none)")
        elif isinstance(item, WorkflowRun):
            lines.append(f"Workflow: {item.name}")
            lines.append(f"Run #: {item.run_number}")
            lines.append(f"Status: {item.status}")
            lines.append(f"Result: {item.conclusion or '(running)'}")
            lines.append(f"Branch: {item.branch}")
            lines.append(f"Event: {item.event}")
            lines.append(f"Date: {item.created_at}")
            lines.append("URL:")
            lines.append(item.url or "(none)")
        elif isinstance(item, WorkflowJob):
            lines.append(f"Job: {item.name}")
            lines.append(f"Status: {item.status}")
            lines.append(f"Result: {item.conclusion or '(running)'}")
            if item.duration:
                lines.append(f"Took: {item.duration}")
            lines.append(f"ID: {item.id}")
            lines.append("URL:")
            lines.append(item.url or "(none)")
            lines.append("")
            lines.append("─" * 60)
            lines.append(f"Steps ({len(item.steps)}):")
            lines.append("─" * 60)
            for step in item.steps:
                lines.append(f"  Step {step.number}, {step.name}: "
                             f"{step.conclusion or step.status or 'not started'}")
        elif isinstance(item, Artifact):
            lines.append(f"Artifact: {item.name}")
            lines.append(f"Size: {item.size_human()}")
            lines.append(f"Expired: {'Yes' if item.expired else 'No'}")
            lines.append(f"Created: {item.created_at}")
            lines.append(f"ID: {item.id}")
            lines.append("")
            lines.append("─" * 60)
            lines.append("")
            if item.expired:
                lines.append("This artifact has expired and can no longer be downloaded.")
            lines.append("An artifact has no page of its own on GitHub.")
        elif isinstance(item, ReleaseAsset):
            lines.append(f"Asset: {item.name}")
            lines.append(f"Downloads: {item.download_count:,}")
            lines.append(f"Size: {item.size_human()}")
            if item.release_tag:
                lines.append(f"Release: {item.release_tag}")
            lines.append(f"Updated: {item.updated_at}")
            lines.append(f"ID: {item.id}")
            lines.append("URL:")
            lines.append(item.url or "(none)")
            lines.append("")
            lines.append("─" * 60)
            lines.append("")
            lines.append("The download count is a lifetime running total kept by GitHub.")
            lines.append("It is not broken down by date, and no API offers that — to see")
            lines.append("downloads over time you have to record these numbers yourself")
            lines.append("and compare them later.")
        elif isinstance(item, PagesBuild):
            site = self.pages_site
            lines.append(f"Publish: {item.status}")
            lines.append(f"Commit: {item.commit}")
            lines.append(f"By: {item.pusher}")
            lines.append(f"Date: {item.created_at}")
            if item.duration_human():
                lines.append(f"Duration: {item.duration_human()}")
            if item.error:
                lines.append(f"Error: {item.error}")
            lines.append(f"ID: {item.id}")
            if site:
                lines.append("")
                lines.append("Site:")
                lines.append(site.url or "(none)")
                lines.append(f"Source: {site.source_branch}{site.source_path}")
                lines.append(f"Built by: {'Actions' if site.built_by_actions else 'GitHub'}")
                lines.append(f"HTTPS enforced: {'Yes' if site.https_enforced else 'No'}")
                if site.cname:
                    lines.append(f"Custom domain: {site.cname}")
                lines.append(f"Visibility: {'public' if site.public else 'private'}")
                lines.append(f"Custom 404: {'Yes' if site.custom_404 else 'No'}")
            lines.append("")
            lines.append("─" * 60)
            lines.append("")
            if item.kind == "deployment":
                # Worth saying: this row did not come from where the reader
                # probably assumes, and it carries less than a build does.
                lines.append("This site is published by Actions, so its history comes from")
                lines.append("the github-pages deployments rather than the Pages build log.")
                lines.append("Deployments record a state but not a build duration.")
        elif isinstance(item, PagesFile):
            site = self.pages_site
            lines.append(f"Page: {item.path}")
            lines.append("URL:")
            lines.append(item.url or "(none)")
            lines.append(f"Size: {item.size_human()}")
            lines.append("")
            lines.append("─" * 60)
            lines.append("")
            if site and site.built_by_actions:
                # The distinction matters: a workflow can publish a subset of
                # the branch, or something it generated that is not in it at all.
                lines.append("This site is built by Actions, so this list is the source")
                lines.append("branch, not the output. What the workflow actually ships")
                lines.append("may be a subset of these files — or files it generated")
                lines.append("that never appear here.")
            elif item.path.endswith((".md", ".markdown")) and item.url.endswith(".html"):
                lines.append("Jekyll renders Markdown to HTML, so this file is stored as")
                lines.append(f"{item.path} but served at the .html URL above.")
        elif isinstance(item, RepoEntry):
            lines.append(item.name)
            if item.description:
                lines.append(item.description)
            lines.append("URL:")
            lines.append(item.url or "(none)")
            if item.language:
                lines.append(f"Language: {item.language}")
            lines.append(f"Stars: {item.stars:,}")
            lines.append(f"Forks: {item.forks:,}")
            lines.append(f"Open issues and pull requests: {item.open_issues:,}")
            if item.pushed_at:
                lines.append(f"Last pushed: {item.pushed_at[:10]}")
            notes = [n for n, on in (("Archived (read-only)", item.archived),
                                     ("A fork", item.fork), ("Private", item.private)) if on]
            for note in notes:
                lines.append(note)
        elif isinstance(item, OrgEntry):
            lines.append(item.login)
            lines.append(f"Your role: {item.role}")
            if item.repo_count is not None:
                lines.append(f"Repositories you can see: {item.repo_count:,}")
            lines.append("URL:")
            lines.append(item.url)
        elif isinstance(item, Notification):
            lines.append(f"#{item.number} {item.title}" if item.number else item.title)
            lines.append(f"{item.kind} in {item.repo}" if item.kind else item.repo)
            lines.append(f"Why: {item.reason_display}")
            lines.append(f"Status: {'unread' if item.unread else 'read'}")
            lines.append(f"Updated: {item.to_row(['updated'])['updated']}")
            lines.append("URL:")
            lines.append(item.url or "(none)")
        elif isinstance(item, ActivityEvent):
            lines.append(item.summary)
            lines.append(f"Who: {item.actor}")
            lines.append(f"What: {item.action}")
            if item.title:
                lines.append(f"About: {item.title}")
            lines.append(f"Repository: {item.repo}")
            lines.append(f"When: {item.to_row(['date'])['date']}")
            lines.append("URL:")
            lines.append(item.url or "(none)")
            if item.body:
                lines.append("")
                lines.append("─" * 60)
                lines.append("")
                lines.extend(item.body.splitlines())
        # A rule with nothing under it (a publish built by GitHub, a page
        # with no note) would read as a gap at the end: leave it off.
        while lines and lines[-1] in ("", "─" * 60):
            lines.pop()
        return lines

    # ── Helpers ─────────────────────────────────────────────────────────

    def _focused_item(self):
        """Return the currently focused item (issue/PR, git item, or favorite)."""
        return self._row_item(self.list_ctrl.GetFirstSelected())

    def _row_item(self, row: int):
        """The item shown in list row ``row``, or None.

        Not ``items[row]``: with a quick filter on, the rows are a subset of
        the items, and the two only line up when nothing is filtered out.
        """
        if 0 <= row < len(self._shown):
            return self._shown[row]
        return None

    def _row_of(self, item) -> int:
        """The list row showing ``item``, or -1 if it is filtered out."""
        return next((i for i, it in enumerate(self._shown) if it is item), -1)

    def _view_source(self) -> list:
        """The full, unfiltered items behind the current view."""
        if self.view_mode in ITEM_VIEWS:
            return self.items
        if self.view_mode == VIEW_FAVORITES:
            return self.favorites
        return self.git_items

    # What Actions ▸ Copy ▸ Copy <noun> copies in each view. Mirrors the
    # ident_noun copy_values() gives that view's items; Activity mixes
    # numbered events with repository-wide ones, so it says both.
    _COPY_IDENT_NOUNS = {
        VIEW_ISSUES: "Number",
        VIEW_BRANCHES: "Branch Name",
        VIEW_COMMITS: "SHA",
        VIEW_TAGS: "Tag",
        VIEW_RELEASES: "Tag",
        VIEW_WORKFLOWS: "File Path",
        VIEW_WORKFLOW: "Run ID",
        VIEW_ARTIFACTS: "Name",
        VIEW_JOBS: "Job ID",
        VIEW_ASSETS: "File Name",
        VIEW_FILES: "Path",
        VIEW_CODE: "Path",
        VIEW_HISTORY: "SHA",
        VIEW_COMPARE: "SHA",
        VIEW_LABELS: "Label Name",
        VIEW_FAVORITES: "Name",
        VIEW_PAGES: "Commit",
        VIEW_PAGEFILES: "Path",
        VIEW_ACTIVITY: "Number, Tag or Repository",
        VIEW_STARRED: "Repository Name",
        VIEW_WATCHED: "Repository Name",
        VIEW_ORGS: "Organization Name",
        VIEW_ORG: "Repository Name",
        VIEW_SHARED: "Repository Name",
        VIEW_NOTIFICATIONS: "Number or Repository",
        VIEW_MY_WORK: "Number",
        VIEW_SEARCH_ISSUES: "Number",
        VIEW_SEARCH_REPOS: "Repository Name",
        # CVE or GHSA ID, rule ID, or secret type, by the kind of alert.
        VIEW_SECURITY: "Advisory, Rule or Secret Type",
        VIEW_DISCUSSIONS: "Number",
        VIEW_MILESTONES: "Milestone Title",
        VIEW_INSIGHTS: "Name",
        VIEW_GISTS: "Gist ID",
        VIEW_PEOPLE: "User Name",
        VIEW_USER_REPOS: "Repository Name",
        # Categories mode (#130): what the same kind copies in its own view.
        ACROSS_VIEW_OF["issues"]: "Number",
        ACROSS_VIEW_OF["releases"]: "Tag",
        ACROSS_VIEW_OF["runs"]: "Run ID",
        ACROSS_VIEW_OF["commits"]: "SHA",
        ACROSS_VIEW_OF["tags"]: "Tag",
        ACROSS_VIEW_OF["milestones"]: "Milestone Title",
        ACROSS_VIEW_OF["discussions"]: "Number",
        ACROSS_VIEW_OF["alerts"]: "Advisory, Rule or Secret Type",
    }

    _COPY_WHAT = {
        "link": "link",
        "markdown": "Markdown link",
        "title": "title",
        "details": "details",
    }

    def _copy_target(self) -> CopyValues | None:
        """What Copy acts on: the repository when the repo list has focus,
        else the item selected in the list."""
        if self._pane_index(self._current_focus()) == 0:
            idx = self.repo_list.GetSelection()
            name = self.repo_list.GetClientData(idx) if idx != wx.NOT_FOUND else None
            if is_repo_entry(name):
                return repo_copy_values(name)
            return None
        item = self._focused_item()
        return copy_values(item) if item is not None else None

    def _copy(self, what: str) -> None:
        """Actions ▸ Copy: put one thing about the current item on the clipboard."""
        if what == "details":
            text = self.details_text.GetValue().strip()
            noun = "details"
            if not text:
                self._announce("The details panel is empty — nothing to copy.")
                return
        else:
            values = self._copy_target()
            if values is None:
                if self._pane_index(self._current_focus()) == 0:
                    self._announce("That entry is not a repository — nothing to copy.")
                else:
                    self._announce("Nothing selected to copy.")
                return
            if what == "ident":
                text, noun = values.ident, values.spoken_noun
            elif what == "markdown":
                text, noun = values.markdown, "Markdown link"
            else:
                text, noun = getattr(values, what), self._COPY_WHAT[what]
            if not text:
                self._announce(f"This item has no {noun} to copy.")
                return
        if self._set_clipboard(text):
            # Say what was copied when it is short enough to be worth hearing.
            shown = text if len(text) <= 120 and "\n" not in text else ""
            self._announce(f"Copied {noun}: {shown}" if shown else f"Copied {noun}.")
        else:
            self._announce("Couldn't open the clipboard. Try again.")

    def _copy_clone_url(self, kind: str) -> None:
        """Copy ▸ Copy HTTPS / SSH Clone URL, for the repository in front of you."""
        repo = self._repo_in_front()
        if not repo:
            self._announce("Select a repository first: there is nothing to clone.")
            return
        url = clone_url(repo, kind)
        noun = "SSH clone URL" if kind == "ssh" else "HTTPS clone URL"
        if self._set_clipboard(url):
            self._announce(f"Copied {noun}: {url}")
        else:
            self._announce("Couldn't open the clipboard. Try again.")

    def _set_clipboard(self, text: str) -> bool:
        return copy_text(text)

    def _announce(self, msg: str) -> None:
        """Update status bar (screen reader accessible)."""
        self.status_bar.set_item("message", msg)

    def _set_view_status(self, message: str, keys: str = "") -> None:
        """Describe the view in the status bar: what it shows and its keys.

        A load in progress passes no keys, which takes the last view's keys off
        the bar — they may not work in the view that is on its way.
        """
        if keys:
            # Backspace's hint is where it goes from here, as File ▸ Back says
            # (_back_label): back to the list this was opened from, say,
            # whatever it would do in this view otherwise (Commits > Branches).
            back = GhViewerFrame._back_label(self, lower=True)
            keys = keys_hint(*[k for k in keys.split("  ") if not k.startswith("Backspace=")],
                             f"Backspace={back}" if back else "")
        self.status_bar.set_item("message", message)
        self.status_bar.set_item("keys", keys)
        self._update_filter_status()

    def _update_mode_status(self) -> None:
        self.status_bar.set_item("mode", f"{self.list_mode.capitalize()} mode")

    # ── List events ─────────────────────────────────────────────────────

    def on_item_selected(self, event) -> None:
        # Read the row from the control, not the event: wx.ListEvent has
        # GetIndex() but the macOS DataViewEvent does not, and this handler
        # serves both. GetFirstSelected() means the same thing on each.
        idx = self.list_ctrl.GetFirstSelected()
        if idx < 0:
            return
        self._show_details(idx)
        if self.list_mode == "full":
            item = self._focused_item()
            if item:
                text = row_text(_row_values(item, self.columns),
                                _view_columns(self.view_mode).defs(self.columns))
                comparison = GhViewerFrame._comparison_in_hand(self)
                if comparison is not None:
                    text = compareview.with_naming(text, comparison)
                self._announce(text)

    def on_item_activated(self, event) -> None:  # wx.ListEvent / DataViewEvent
        """Double-click or Enter: in, inside GHManage (OPEN_LABELS names it
        per view). A deeper list where there is one; else into the item, in
        the details panel; or an action here. Never the browser: that is
        Ctrl+O's (on_open_browser)."""
        item = self._focused_item()
        if not item:
            return
        if self.view_mode in READ_VIEWS and self.view_mode != VIEW_FILES:
            # Issues, discussions, alerts, insights, gists, published pages:
            # into the details panel, at the top. Backspace comes back.
            self._read_item()
            return
        if self.view_mode == VIEW_TAGS and isinstance(item, Tag):
            self._open_tag_files(item)
            return
        if self.view_mode == VIEW_ASSETS and isinstance(item, ReleaseAsset):
            self._download_asset_flow(item)
            return
        # In Branches view, Enter switches to Commits for that branch
        if self.view_mode == VIEW_BRANCHES and isinstance(item, Branch):
            self.commit_branch = item.name
            self._switch_view(VIEW_COMMITS)
            self._announce(f"Showing commits on branch {item.name}")
            return
        # In Labels view, Enter shows the issues and PRs carrying that label
        if self.view_mode == VIEW_LABELS and isinstance(item, Label):
            self._browse_label(item)
            return
        if self.view_mode == VIEW_MILESTONES and isinstance(item, Milestone):
            self._browse_milestone(item)
            return
        # In Workflows view, Enter offers to run the workflow on a branch
        if self.view_mode == VIEW_WORKFLOWS and isinstance(item, Workflow):
            self._run_workflow_flow(item)
            return
        # In Workflow Runs view, Enter drills into that run's artifacts
        if self.view_mode == VIEW_WORKFLOW and isinstance(item, WorkflowRun):
            self.artifacts_run = item
            self._switch_view(VIEW_ARTIFACTS)
            self._announce(f"Showing artifacts for run #{item.run_number} {item.name}")
            return
        if self.view_mode == VIEW_JOBS and isinstance(item, WorkflowJob):
            self._show_job_log(item)
            return
        if self.view_mode == VIEW_FILES and isinstance(item, ChangedFile):
            self._read_changes()
            return
        if self.view_mode == VIEW_CODE and isinstance(item, RepoFile):
            if item.is_dir:
                self._code_open_folder(item)
            else:
                self._read_changes()
            return
        if self.view_mode in (VIEW_HISTORY, VIEW_COMPARE) and isinstance(item, Commit):
            self._show_changed_files()
            return
        # In Commits, Enter steps into the commit's changed files, as Enter on
        # a branch steps into its commits; Ctrl+O opens it on GitHub.
        if self.view_mode == VIEW_COMMITS and isinstance(item, Commit):
            self._show_changed_files()
            return
        # In Artifacts view, Enter downloads the selected artifact
        if self.view_mode == VIEW_ARTIFACTS and isinstance(item, Artifact):
            self._download_artifact_flow(item)
            return
        # In Releases view, Enter drills into that release's assets and their counts
        if self.view_mode == VIEW_RELEASES and isinstance(item, Release):
            if not item.assets:
                self._tell(f"{item.tag} has no files attached.")
                return
            self.assets_release = item
            self._switch_view(VIEW_ASSETS)
            self._announce(
                f"Showing {len(item.assets)} assets for {item.tag}, "
                f"{item.downloads:,} downloads in total"
            )
            return
        # In Pages view, Enter drills into the pages the site serves. Which
        # publish is selected doesn't change that: the file list is the site as
        # it stands now, and GitHub keeps no per-publish snapshot to browse.
        if self.view_mode == VIEW_PAGES and isinstance(item, PagesBuild):
            if not self.pages_site:
                self._tell("No Pages site for this repository.")
                return
            self._switch_view(VIEW_PAGEFILES)
            self._announce(f"Browsing the pages published at {self.pages_site.url}")
            return
        # In Favorites, Enter opens it here, in its own view; Backspace
        # comes back to the favorite.
        if self.view_mode == VIEW_FAVORITES and isinstance(item, FavoriteEntry):
            self._open_favorite(item)
            return
        if self.view_mode == VIEW_ORGS and isinstance(item, OrgEntry):
            self._select_org(item.login)
            return
        if self.view_mode == VIEW_PEOPLE and isinstance(item, Person):
            self._person_repos("repos")
            return
        # In the lists of repositories, Enter opens the repository here
        if self.view_mode in REPO_LIST_VIEWS and isinstance(item, RepoEntry):
            self._open_repo_from_list(item.name, item)
            return
        if self.view_mode == VIEW_NOTIFICATIONS and isinstance(item, Notification):
            self._open_notification(item)
            return
        # Categories mode (#130): the item in its own repository's view.
        if self.view_mode in ACROSS_ROW_VIEWS and isinstance(item, across.Row):
            self._open_across_row(item)
            return
        # Across repositories: open the issue or PR here, Backspace returns
        if self.view_mode in (VIEW_MY_WORK, VIEW_SEARCH_ISSUES, VIEW_ACROSS_ISSUES) \
                and isinstance(item, Item):
            self._open_item_here(item)
            return
        if self.view_mode == VIEW_SEARCH_REPOS and isinstance(item, RepoEntry):
            self._open_repo_from_list(item.name, item)
            return
        # In Activity view, Enter opens what the event was about
        if self.view_mode == VIEW_ACTIVITY and isinstance(item, ActivityEvent):
            self._open_event(item)
            return
        # Anything else: into it, in the details panel. Never the browser.
        self._read_item()

    # Kept for the context menu's tests and callers: see OPEN_LABELS.
    _OPEN_LABELS = OPEN_LABELS

    def _context_entries(self) -> list:
        """The item list's context menu, as data: everything the Actions
        menu offers in this view, which starts with Enter's action.

        Built from the Actions menu itself rather than listed again, so the two
        can't drift apart — a new action there is in the context menu too, and
        one greyed out there is left out here. Entries are ("item", id, label),
        ("sub", label, entries) and ("sep",).
        """
        self._update_actions_menu()  # the enables must be this view's, now
        entries: list = []
        item = self._focused_item()
        # Actions entries that do what the Enter entry already does: in
        # Commits and File History, Enter is Changed Files.
        same_as_enter = set()
        if self.view_mode in (VIEW_COMMITS, VIEW_HISTORY, VIEW_COMPARE) and item is not None:
            same_as_enter.add(ID_CHANGED_FILES)

        def walk(menu) -> list:
            out: list = []
            for mi in menu.GetMenuItems():
                if mi.IsSeparator():
                    if out and out[-1] != ("sep",):
                        out.append(("sep",))
                    continue
                if not mi.IsEnabled() or mi.GetId() in same_as_enter:
                    continue
                sub = mi.GetSubMenu()
                if sub is not None:
                    inner = walk(sub)
                    if inner:
                        out.append(("sub", mi.GetItemLabel(), inner))
                else:
                    out.append(("item", mi.GetId(), mi.GetItemLabel()))
            while out and out[-1] == ("sep",):
                out.pop()
            return out

        entries += walk(self._actions_menu)
        if entries[:1] and entries[0][0] == "item" and entries[0][1] == ID_CTX_OPEN:
            # Enter's own entry stands apart from the rest.
            entries.insert(1, ("sep",))
        while entries and entries[-1] == ("sep",):
            entries.pop()
        if isinstance(item, RepoEntry):
            # After Enter's entry.
            at = 1 if entries[:1] and entries[0][1] == ID_CTX_OPEN else 0
            entries[at:at] = [("sep",), go_to_submenu(), ("sep",)]
        # View More lives on the File menu, so it was missing here, where
        # people look for "what else can I do in this list" (#52).
        if self.view_mode not in NO_MORE_VIEWS:
            entries += ([("sep",)] if entries else []) + [
                ("item", ID_VIEW_MORE, "View More\tCtrl++")]
        # Say which way F goes for this row, or leave it off where there is
        # nothing it could favorite.
        if self.view_mode == VIEW_FAVORITES:
            fav_label = "Remove from Favorites (F)"
        elif (item is None or isinstance(item, (OrgEntry, ChangedFile, Gist, InsightRow, Person))
              or not getattr(item, "url", "")):
            fav_label = None
        elif self._favorite_prefix(item):
            fav_label = "Remove from Favorites (F)"
        else:
            fav_label = "Add to Favorites (F)"
        out = []
        for entry in entries:
            if entry[0] == "item" and entry[1] == ID_FAVORITE:
                if fav_label:
                    out.append(("item", ID_FAVORITE, fav_label))
            elif entry == ("sep",) and (not out or out[-1] == ("sep",)):
                continue
            else:
                out.append(entry)
        while out and out[-1] == ("sep",):
            out.pop()
        return out

    @staticmethod
    def _menu_from_entries(entries: list) -> wx.Menu:
        menu = wx.Menu()
        for entry in entries:
            if entry[0] == "sep":
                menu.AppendSeparator()
            elif entry[0] == "sub":
                menu.AppendSubMenu(GhViewerFrame._menu_from_entries(entry[2]), entry[1])
            else:
                menu.Append(entry[1], entry[2])
        return menu

    def _popup(self, window: wx.Window, menu: wx.Menu, event=None) -> None:
        """Show ``menu`` by the selection when opened from the keyboard, where
        the mouse is when opened by a click."""
        pos = wx.DefaultPosition
        from_keyboard = event is None or (
            hasattr(event, "GetPosition") and event.GetPosition() == wx.DefaultPosition)
        if from_keyboard and window is self.list_ctrl and not IS_MAC:
            row = self.list_ctrl.GetFirstSelected()
            if row >= 0:
                self.list_ctrl.EnsureVisible(row)
                pos = self.list_ctrl.GetItemRect(row).GetBottomLeft()
        window.PopupMenu(menu, pos)
        menu.Destroy()

    def on_item_context_menu(self, event) -> None:  # ContextMenuEvent / DataViewEvent
        """Applications key, Shift+F10 or right-click in the item list."""
        if IS_MAC and hasattr(event, "GetItem"):
            # A right- or Ctrl-click acts on the row clicked, which on macOS
            # is not selected by the click itself.
            clicked = event.GetItem()
            if clicked and clicked.IsOk():
                row = self.list_ctrl.ItemToRow(clicked)
                if row >= 0 and row != self.list_ctrl.GetFirstSelected():
                    self.list_ctrl.Select(row)
                    self._show_details(row)
        # Copy and Watch Settings act on the pane with focus; a click doesn't
        # always move it, so the menu's commands could otherwise reach the
        # other list.
        self.list_ctrl.SetFocus()
        clicked_off_rows = (
            not IS_MAC and hasattr(event, "GetPosition")
            and event.GetPosition() != wx.DefaultPosition and self._focused_item() is None
        )
        if clicked_off_rows:
            return  # a click on empty space: nothing there to act on
        entries = self._context_entries()
        if not entries:
            self._announce("Nothing to do here.")
            return
        self._popup(self.list_ctrl, self._menu_from_entries(entries), event)

    def _repo_context_entries(self, data) -> list:
        """The repository list's context menu, for the entry ``data``."""
        if is_repo_entry(data):
            entries = [
                ("item", ID_REPO_OPEN, "Open\tEnter"),
                ("item", ID_REPO_BROWSER, "Open on GitHub\tCtrl+O"),
                go_to_submenu(),
                ("sep",),
                ("item", ID_NEW_ISSUE, "New Issue…\tCtrl+N"),
                ("item", ID_SEARCH_REPO, "Search This Repository…\tCtrl+Shift+S"),
                ("item", ID_READ_README, "Read README\tCtrl+Shift+R"),
                ("item", ID_REPO_STARGAZERS, "Stargazers"),
                ("item", ID_REPO_WATCHERS, "Watchers"),
                ("item", ID_REPO_FORKS, "Forks"),
                ("item", ID_WATCH_SETTINGS, "Watch Settings…\tCtrl+Shift+U"),
                ("item", ID_FAVORITE,
                 "Remove from Favorites (F)" if is_favorite(f"https://github.com/{data}",
                                                            self.favorites)
                 else "Add to Favorites (F)"),
                ("sep",),
                ("sub", "Copy", [
                    ("item", ID_COPY_LINK, "Copy Link\tCtrl+Shift+C"),
                    ("item", ID_COPY_MARKDOWN, "Copy Markdown Link\tCtrl+Shift+L"),
                    ("item", ID_COPY_IDENT, "Copy Repository Name\tCtrl+Shift+I"),
                    ("sep",),
                    ("item", ID_COPY_CLONE_HTTPS, "Copy HTTPS Clone URL"),
                    ("item", ID_COPY_CLONE_SSH, "Copy SSH Clone URL"),
                ]),
            ]
            archived = self._known_archived(data)
            entries += [("sep",), ("item", ID_REMOVE_REPO, "Remove from List\tDelete"),
                        ("item", ID_ARCHIVE_REPO,
                         "Unarchive Repository…" if archived else "Archive Repository…"),
                        ("item", ID_DELETE_REPO, "Delete Repository from GitHub…")]
            return entries
        if isinstance(data, str) and data.startswith(SEARCH_ENTRY_PREFIX):
            return [("item", ID_REPO_OPEN, "Run Search\tEnter"),
                    ("item", ID_REMOVE_REPO, "Remove Saved Search…\tDelete")]
        if data:
            return [("item", ID_REPO_OPEN, "Open\tEnter")]
        return []

    def on_repo_context_menu(self, event: wx.ContextMenuEvent) -> None:
        """Applications key, Shift+F10 or right-click in the repository list."""
        pos = event.GetPosition()
        if pos != wx.DefaultPosition:
            # A click: act on the entry clicked, which a right-click on a list
            # box does not select by itself.
            hit = self.repo_list.HitTest(self.repo_list.ScreenToClient(pos))
            if hit != wx.NOT_FOUND:
                self.repo_list.SetSelection(hit)
        # Copy and Watch Settings act on the pane with focus, and a right-click
        # on a list box doesn't move it there by itself.
        self.repo_list.SetFocus()
        idx = self.repo_list.GetSelection()
        data = self.repo_list.GetClientData(idx) if idx != wx.NOT_FOUND else None
        entries = self._repo_context_entries(data)
        if not entries:
            return
        self._popup(self.repo_list, self._menu_from_entries(entries), event)

    def _search_repo_in_front(self) -> None:
        """Actions ▸ Search This Repository (Ctrl+Shift+S): a search that
        starts repo:owner/name, for the repository in front of you."""
        repo = self._repo_in_front()
        if not repo:
            self._announce("Select a repository first: Search This Repository needs one.")
            return
        self._search_flow(prefill=(KIND_ISSUES, f"repo:{repo} "))

    def _go_to_repo_view(self, view: str) -> None:
        """Go To ▸ <view> on a repository's context menu: open the repository
        in front of you on that view. From a row in a list of repositories,
        Backspace comes back to the row."""
        repo, source = self._repo_in_front_from()
        if not repo:
            self._announce("Select a repository first.")
            return
        if source == "row":
            self._open_repo_from_list(repo, self._focused_item(), view)
        else:
            if view == VIEW_COMMITS:
                self.commit_branch = ""  # its default branch, not one picked elsewhere
            self._select_repo(repo, view)
            self._select_in_repo_list(repo)

    def _repo_entry_action(self, action: str) -> None:
        """A repository-list context menu action, on the repo selected there."""
        idx = self.repo_list.GetSelection()
        name = self.repo_list.GetClientData(idx) if idx != wx.NOT_FOUND else None
        if not is_repo_entry(name):
            self._tell("Select a repository first.")
            return
        if action == "browser":
            url = f"https://github.com/{name}"
            webbrowser.open(url)
            self._announce(f"Opened {name} on GitHub")

    # ── Run a workflow (workflow_dispatch) ──────────────────────────────

    def _run_workflow_flow(self, wf: "Workflow") -> None:
        """Start the 'run this workflow' flow.

        Branch first, then inputs. That order is deliberate and matches the web
        UI: a workflow's inputs are declared in the workflow file, so a branch
        that adds or changes an input has a different form from the default
        branch. Reading the file before the branch is known would show the
        wrong set of inputs and silently drop the values the user typed.

        Nothing is triggered until the user confirms.
        """
        if not self.repo:
            self._tell("No repository loaded.")
            return
        self._announce(f"Loading branches for {wf.name}…")

        def worker() -> None:
            try:
                names = fetch_branch_names(self.repo, 200)
                wx.CallAfter(self._on_workflow_branches_ready, wf, names)
            except GhError as exc:
                wx.CallAfter(self._on_items_error, str(exc))

        threading.Thread(target=worker, daemon=True).start()

    def _on_workflow_branches_ready(self, wf: "Workflow", names: list[str]) -> None:
        """Ask which branch to run on, then read that branch's workflow file."""
        if not names:
            self._announce("No branches found to run against.")
            return
        dlg = wx.SingleChoiceDialog(
            self,
            f"Run '{wf.name}' on which branch?",
            "Run Workflow",
            names,
        )
        dlg.SetSelection(0)
        if dlg.ShowModal() != wx.ID_OK:
            dlg.Destroy()
            self._announce("Run cancelled.")
            return
        branch = dlg.GetStringSelection()
        dlg.Destroy()
        if not branch:
            return

        self._announce(f"Checking how {wf.name} can be run on {branch}…")

        def worker() -> None:
            try:
                spec = fetch_dispatch_spec(self.repo, wf.path, branch)
                wx.CallAfter(self._on_workflow_dispatch_ready, wf, branch, spec)
            except GhError as exc:
                wx.CallAfter(self._on_items_error, str(exc))

        threading.Thread(target=worker, daemon=True).start()

    def _on_workflow_dispatch_ready(
        self, wf: "Workflow", branch: str, spec: "DispatchSpec"
    ) -> None:
        """Collect inputs if the workflow declares any, then dispatch."""
        if not spec.supports_dispatch:
            msg = (
                f"'{wf.name}' can't be run manually because it doesn't declare a "
                f"workflow_dispatch trigger on {branch}.\n\n"
                "Add `on: workflow_dispatch` to the workflow file to enable "
                "manual runs and branch selection."
            )
            self._announce(f"{wf.name} doesn't support manual runs on {branch}.")
            wx.MessageBox(msg, "Run Workflow", wx.OK | wx.ICON_INFORMATION, self)
            return

        # No inputs declared: nothing to ask, so don't put an empty dialog in
        # the way — this is the original behaviour and stays unchanged.
        if not spec.inputs:
            self._dispatch_workflow(wf, branch, {})
            return

        dlg = WorkflowInputsDialog(self, wf.name, branch, spec.inputs)
        if dlg.ShowModal() == wx.ID_OK:
            values = dlg.values()
            dlg.Destroy()
            self._dispatch_workflow(wf, branch, values)
        else:
            dlg.Destroy()
            self._announce("Run cancelled.")

    def _dispatch_workflow(
        self, wf: "Workflow", branch: str, inputs: dict[str, str]
    ) -> None:
        """Trigger the workflow on ``branch`` in the background."""
        summary = ", ".join(f"{k}={v}" for k, v in inputs.items())
        self._announce(
            f"Starting '{wf.name}' on {branch}"
            + (f" with {summary}…" if summary else "…")
        )

        def worker() -> None:
            try:
                dispatch_workflow(self.repo, wf.id, branch, inputs)
                wx.CallAfter(
                    self._announce,
                    f"Started '{wf.name}' on {branch}"
                    + (f" with {summary}. " if summary else ". ")
                    + "Switch to Workflow Runs and refresh to watch it.",
                )
            except GhError as exc:
                wx.CallAfter(self._on_items_error, str(exc))

        threading.Thread(target=worker, daemon=True).start()

    # ── Download an artifact ────────────────────────────────────────────

    def _download_artifact_flow(self, art: "Artifact") -> None:
        """Prompt for a destination folder, then download the artifact into it."""
        if not self.repo:
            self._tell("No repository loaded.")
            return
        if art.expired:
            self._announce(f"'{art.name}' has expired and can't be downloaded.")
            wx.MessageBox(
                f"'{art.name}' has expired and can no longer be downloaded.",
                "Download Artifact",
                wx.OK | wx.ICON_INFORMATION,
                self,
            )
            return
        dlg = wx.DirDialog(
            self,
            f"Choose a folder to download '{art.name}' into",
            style=wx.DD_DEFAULT_STYLE,
        )
        if dlg.ShowModal() == wx.ID_OK:
            dest = dlg.GetPath()
            dlg.Destroy()
            self._do_download_artifact(art, dest)
        else:
            dlg.Destroy()
            self._announce("Download cancelled.")

    def _do_download_artifact(self, art: "Artifact", dest: str) -> None:
        """Download ``art`` into ``dest`` in the background."""
        run_id = art.run_id or (self.artifacts_run.run_id if self.artifacts_run else 0)
        repo = self.repo
        self._tell(f"Downloading '{art.name}'…")

        def worker() -> None:
            try:
                download_artifact(repo, run_id, art.name, dest)
                said = f"Downloaded '{art.name}' into {dest}."
            except GhError as exc:
                said = f"Couldn't download '{art.name}': {exc}"
            wx.CallAfter(self._tell, said)

        threading.Thread(target=worker, daemon=True).start()

    def _download_asset_flow(self, asset: ReleaseAsset) -> None:
        """Enter on a release's file: download it into a folder you pick,
        as Enter on an artifact does."""
        if not self.repo or not asset.release_tag:
            self._tell(f"Couldn't tell which release {asset.name} is in.")
            return
        dlg = wx.DirDialog(self, f"Choose a folder to download {asset.name} into",
                           style=wx.DD_DEFAULT_STYLE)
        try:
            if dlg.ShowModal() != wx.ID_OK:
                self._announce("Download cancelled.")
                return
            dest = dlg.GetPath()
        finally:
            dlg.Destroy()
        replace = False
        if os.path.exists(os.path.join(dest, asset.name)):
            if wx.MessageBox(f"{asset.name} is already in {dest}. Replace it?",
                             "Download", wx.YES_NO | wx.NO_DEFAULT | wx.ICON_QUESTION,
                             self) != wx.YES:
                self._announce("Download cancelled.")
                return
            replace = True
        self._do_download_asset(asset, dest, replace)

    def _do_download_asset(self, asset: ReleaseAsset, dest: str, replace: bool) -> None:
        """Download ``asset`` into ``dest`` in the background, and say how it went."""
        repo = self.repo
        self._tell(f"Downloading {asset.name}…")

        def worker() -> None:
            try:
                download_release_asset(repo, asset.release_tag, asset.name, dest, replace)
                said = f"Downloaded {asset.name} into {dest}."
            except GhError as exc:
                said = f"Couldn't download {asset.name}: {exc}"
            wx.CallAfter(self._tell, said)

        threading.Thread(target=worker, daemon=True).start()

    def on_char_hook(self, event: wx.KeyEvent) -> None:
        """Frame-wide keys that must not depend on which pane has focus.

        The bare Insert and Delete keys are handled here rather than in
        ``on_list_key_down`` so they work from the details panel too — that panel
        is where the text describing them is read. They cannot be menu
        accelerators: a bare Delete accelerator would swallow the Delete key
        everywhere in the window. Their Ctrl+I / Ctrl+D twins in the Actions menu
        are ordinary accelerators, which is why those need nothing here.

        F6 and Shift+F6 move between panes, see ``_cycle_pane``. Ctrl+O is
        here so it works from every pane and speaks where its menu item is
        greyed out. In the details panel, Backspace goes back to the row
        (``_back_to_row``) and Enter does the list's Enter (``_enter_from_details``).

        Everything else is skipped, so the focused control keeps first claim on
        its own keys.
        """
        key = event.GetKeyCode()
        if key == wx.WXK_F6 and event.GetModifiers() in (wx.MOD_NONE, wx.MOD_SHIFT):
            self._cycle_pane(backward=event.ShiftDown())
            return
        if key == ord("O") and event.GetModifiers() == wx.MOD_CONTROL:
            # Ctrl+O here as well as on the menu: it acts on the pane with
            # focus, the repository list included, and where there's no page
            # (an artifact) its menu item is greyed out, which would leave
            # the key silent; this says so aloud instead.
            self.on_open_browser(None)
            return
        # Not from the repository list: Delete there reads as "remove this
        # repo", and acting on the item list from another pane is a surprise.
        # Nor from the status bar, which is not about any item in the list.
        focus = self.FindFocus()
        in_status_bar = focus is not None and self.status_bar.IsDescendant(focus)
        if focus is self.repo_list or in_status_bar:
            event.Skip()
            return
        # The keys below are bare keys. With a modifier they are something
        # else: Ctrl+Insert copies, Shift+Delete cuts.
        plain = not event.HasAnyModifiers()
        if focus is self.details_text and plain:
            if key == wx.WXK_BACK:
                # Out of the details panel to its row in the list: the way
                # back from Enter, which brought you in.
                self._back_to_row()
                return
            if key in (wx.WXK_RETURN, wx.WXK_NUMPAD_ENTER) and self._enter_from_details():
                return
        if self.view_mode == VIEW_PEOPLE and plain:
            # Here so they work from the profile in the details panel too.
            action = {
                ord("O"): lambda: self._person_people("followers"),
                ord("W"): lambda: self._person_people("following"),
                ord("S"): lambda: self._person_repos("starred"),
                ord("A"): self._person_activity,
                wx.WXK_INSERT: lambda: self._follow_person(True),
                wx.WXK_DELETE: lambda: self._follow_person(False),
            }.get(key)
            if action:
                action()
                return
        if key == wx.WXK_INSERT and plain and self.view_mode == VIEW_LABELS:
            self._do_new_label()
            return
        # ] and [ in Categories mode (#130): the next or previous repository,
        # from the list or the details panel.
        if self.view_mode in ACROSS_VIEWS and not event.HasAnyModifiers() \
                and chr(event.GetUnicodeKey() or 0) in "[]" and event.GetUnicodeKey():
            self._across_jump(1 if chr(event.GetUnicodeKey()) == "]" else -1)
            return
        # G here rather than in the list's handler so it also works from the
        # details panel, where the event is read.
        if (key == ord("G") and not event.HasAnyModifiers()
                and self.view_mode in GO_TO_REPO_VIEWS):
            self._go_to_event_repo()
            return
        if (key == ord("H") and not event.HasAnyModifiers()
                and self.view_mode in (VIEW_ISSUES, VIEW_COMMITS, VIEW_HISTORY, VIEW_COMPARE)):
            # Here so it works from the details panel, where the item is read.
            self._show_changed_files()
            return
        if not event.HasAnyModifiers():
            # Here so they work from the details panel, where a file or a
            # commit of the comparison is read.
            if key == ord("C") and self.view_mode in COMPARE_WITH_LABELS:
                self._compare_with()
                return
            if GhViewerFrame._comparison(self) is not None:
                action = {
                    ord("L"): self._compare_next_list,
                    ord("S"): self._compare_swap,
                    ord("P"): self._compare_pull,
                    ord("I"): self._compare_say_summary,
                }.get(key)
                if action:
                    action()
                    return
        if self.view_mode == VIEW_CODE and not event.HasAnyModifiers():
            # From the list or from the file's text.
            action = {ord("H"): self._show_file_history, ord("B"): self._toggle_blame}.get(key)
            if action:
                action()
                return
        if (key == ord("W") and not event.HasAnyModifiers()
                and self.view_mode == VIEW_FILES):
            self._open_whole_file()
            return
        if (key == ord("M") and not event.HasAnyModifiers()
                and self.view_mode == VIEW_FILES):
            # In the file's lines, where the caret says which line.
            if focus is not self.details_text and isinstance(self._files_of, Item):
                self._tell("Comment on This Line works in the file's lines: "
                           "press Enter, move to the line, then press M.")
                return
            self._comment_on_line()
            return
        if (key == ord("M") and not event.HasAnyModifiers()
                and self.view_mode == VIEW_DISCUSSIONS):
            # Here so it works from the details panel too, where the
            # discussion being commented on is read.
            self._comment_on_discussion()
            return
        if self.view_mode == VIEW_ISSUES and not event.HasAnyModifiers():
            # Pull request keys, here so they work from the details panel,
            # where the line naming them is read.
            action = {
                ord("K"): self._pr_checks,
                ord("V"): self._pr_review,
                ord("D"): self._pr_toggle_draft,
            }.get(key)
            if action:
                action()
                return
        if self.view_mode in ITEM_VIEWS and not event.HasAnyModifiers():
            # Changing the item (#120, #122), in every list of issues and pull
            # requests: My Work and search results know each item's repository.
            action = {
                ord("I"): self._set_milestone_flow,
                ord("L"): self._set_labels_flow,
                ord("A"): self._set_assignees_flow,
                ord("P"): self._set_projects_flow,
                ord("E"): self._edit_item_flow,
            }.get(key)
            if action:
                action()
                return
        if self.view_mode in (VIEW_WORKFLOW, VIEW_JOBS) and not event.HasAnyModifiers():
            action = {
                # Not in Jobs, which is where J takes you.
                ord("J"): self._show_run_jobs if self.view_mode == VIEW_WORKFLOW else None,
                ord("L"): self._show_what_failed,
                ord("E"): self._rerun_run,
                ord("X"): self._cancel_run,
            }.get(key)
            if action:
                action()
                return
        if self.view_mode == VIEW_NOTIFICATIONS and not event.HasAnyModifiers():
            action = {
                ord("M"): self._mark_notification_read,
                ord("U"): self._unsubscribe_notification,
                ord("I"): self._toggle_include_read,
            }.get(key)
            if action:
                action()
                return
        if key == wx.WXK_DELETE and plain and self.view_mode in (VIEW_LABELS, VIEW_WORKFLOW,
                                                                 VIEW_NOTIFICATIONS):
            self._delete_focused_item()
            return
        event.Skip()

    def _back_to_row(self) -> None:
        """Backspace in the details panel: back to the list, on the row it
        is about."""
        if self.list_ctrl.GetItemCount():
            self._focus_list(max(0, self.list_ctrl.GetFirstSelected()))
        else:
            self.list_ctrl.SetFocus()

    def _enter_from_details(self) -> bool:
        """Enter in the details panel does what it does in the list, so the
        item's keys work wherever it is read. Not where Enter
        reads (READ_VIEWS, a file in Files): you are reading already, and
        it would only move the caret. True when it acted."""
        item = self._focused_item()
        if item is None or self.view_mode in READ_VIEWS:
            return False
        if self.view_mode == VIEW_CODE and isinstance(item, RepoFile) and not item.is_dir:
            return False
        self.on_item_activated(None)
        return True

    def _focus_panes(self) -> list[wx.Window]:
        """The F6 loop, in order. The status bar is always the last stop."""
        return [self.repo_list, self.list_ctrl, self.details_text, self.status_bar]

    def _pane_index(self, window: wx.Window | None) -> int | None:
        """Which pane `window` belongs to, or None when it is in none of them.

        Walks up the parents: on macOS focus in the item list sits on a child
        of the table, not the table itself.
        """
        panes = self._focus_panes()
        while window is not None and not window.IsTopLevel():
            for index, pane in enumerate(panes):
                if window is pane:
                    return index
            window = window.GetParent()
        return None

    def _cycle_pane(self, backward: bool) -> None:
        """F6 / Shift+F6 — move focus to the next or previous pane, wrapping."""
        panes = self._focus_panes()
        current = self._pane_index(self.FindFocus())
        if current is None:
            target = len(panes) - 1 if backward else 0
        else:
            target = (current + (-1 if backward else 1)) % len(panes)
        if panes[target] is self.status_bar:
            self.status_bar.focus_first()
        else:
            panes[target].SetFocus()

    @staticmethod
    def _modifiers_down(event) -> bool:
        """Whether Ctrl, Alt, Shift or Cmd is held for this key.

        On Windows the list's key event is a wx.ListEvent, which carries no
        modifier state at all; the keyboard is asked directly instead. The
        list handles the key as it arrives, so that is the state it was
        pressed with. On macOS it is an ordinary wx.KeyEvent.
        """
        if isinstance(event, wx.KeyEvent):
            return event.HasAnyModifiers()
        return wx.GetMouseState().HasAnyModifiers()

    def on_list_key_down(self, event: wx.KeyEvent) -> None:
        GhViewerFrame._on_list_key(self, event)
        # A key acted on here still reaches the list as a character, and on
        # Windows the list looks for a row starting with it: F, R, C and the
        # rest beeped wherever none did. Remember to swallow that character.
        self._eat_list_char = not event.GetSkipped()

    def on_list_char(self, event: wx.KeyEvent) -> None:
        """The character after a key on_list_key_down acted on goes no
        further; any other goes on to the list's find-as-you-type."""
        if getattr(self, "_eat_list_char", False):
            self._eat_list_char = False
            return
        event.Skip()

    def _on_list_key(self, event: wx.KeyEvent) -> None:
        key = event.GetKeyCode()
        # The single-letter keys here are bare letters. With a modifier the
        # key belongs to something else — Ctrl+C is copy, not Close — so it is
        # passed on untouched.
        if self._modifiers_down(event):
            event.Skip()
            return
        if key == wx.WXK_ESCAPE:
            self._clear_filter()
        elif key == ord("F"):
            self._toggle_favorite()
        elif key == ord("R"):
            self.on_refresh(None)
        elif key == wx.WXK_BACK:
            # Where it goes is File ▸ Back's label (_back_label); with nowhere
            # to go, the list keeps the key.
            if not self._go_back():
                event.Skip()
        elif key == ord("S") and self.view_mode in (VIEW_PAGES, VIEW_PAGEFILES):
            self._open_pages_site()
        elif self.view_mode == VIEW_ISSUES:
            # Issue/PR-specific keys
            if key == ord("C"):
                self._do_close()
            elif key == ord("O"):
                self._do_reopen()
            elif key == ord("M"):
                self._do_comment()
            elif key == ord("N"):
                self._do_new_issue()
            else:
                event.Skip()
        else:
            event.Skip()

    def _back_label(self, lower: bool = False) -> str | None:
        """Where Backspace in the list goes from here, as File ▸ Back names
        it ("Back to Branches", "Up a Folder"), or None where it goes nowhere.
        ``lower`` for the status bar: "back to branches". Kept in step with
        _go_back, which does it."""
        view = getattr(self, "view_mode", None)
        return_to = getattr(self, "_return_to", None)
        returns = bool(return_to) and view == getattr(self, "_return_view", VIEW_ISSUES)

        def to(target: str) -> str:
            name = GhViewerFrame._view_label(self, target, lower=lower)
            return f"{'back' if lower else 'Back'} to {name}"

        trail = getattr(self, "_people_trail", None)
        if trail and GhViewerFrame._in_people(self):
            name = GhViewerFrame._snapshot_label(self, trail[-1], lower=lower)
            return f"{'back' if lower else 'Back'} to {name}"
        if view in (VIEW_FILES, VIEW_COMPARE):
            files_back = getattr(self, "_files_back", None)
            return to(files_back["view"] if files_back else VIEW_ISSUES)
        if view == VIEW_CODE:
            stack, path = getattr(self, "_code_stack", []), getattr(self, "_code_path", "")
            code_back = getattr(self, "_code_back", None)
            if stack or (path and not code_back):
                return "up a folder" if lower else "Up a Folder"
            if code_back:
                return to(code_back.get("view", VIEW_FILES))
            return to(return_to[0]) if returns else None
        if view == VIEW_HISTORY:
            return to(VIEW_CODE)
        if returns:
            return to(return_to[0])
        if view in PARENT_VIEW:
            return to(PARENT_VIEW[view])
        if view == VIEW_ISSUES and getattr(self, "milestone_filter", None) is not None:
            return to(VIEW_MILESTONES)
        if view == VIEW_ISSUES and getattr(self, "label_filter", ""):
            return to(VIEW_LABELS)
        return None

    def _go_back(self) -> bool:
        """Backspace in the list, or File ▸ Back: out to where Enter came in
        from. False when there is nowhere to go back to."""
        view = self.view_mode
        if getattr(self, "_people_trail", None) and self._in_people():
            self._people_back()
        elif view in (VIEW_FILES, VIEW_COMPARE):
            self._back_from_files()
        elif view == VIEW_CODE:
            self._code_up()  # at the top, it says so
        elif view == VIEW_HISTORY:
            self._back_from_history()
        elif self._return_to and view == getattr(self, "_return_view", VIEW_ISSUES):
            self._return_to_list()
        elif view in PARENT_VIEW:
            # Backspace steps back up a drill-down (artifacts -> runs, commits -> branches)
            parent = PARENT_VIEW[view]
            if view == VIEW_ORG:
                # Back on the organization you came from, not at the top.
                logins = [o.login for o in self._orgs]
                self._pending_focus_row = logins.index(self._org) if self._org in logins else 0
            self._switch_view(parent)
            self._announce(f"Back to {self._view_label(parent, lower=True)}")
        elif view == VIEW_ISSUES and getattr(self, "milestone_filter", None) is not None:
            self._back_to_milestones()
        elif view == VIEW_ISSUES and self.label_filter:
            # Issues restricted to a label is a drill-down too, even though the
            # view mode is the same one you reach with Ctrl+1.
            self._switch_view(VIEW_LABELS)
            self._announce("Back to labels")
        else:
            return False
        return True

    def _on_menu_open(self, event) -> None:
        """A menu is opening: its labels and enables for what is selected and
        focused now."""
        self._update_actions_menu()
        event.Skip()

    def on_open_pages_site(self, event: wx.CommandEvent) -> None:
        self._open_pages_site()

    def _open_pages_site(self) -> None:
        """Open the site's home page (S key, or Actions ▸ Open Published Site)."""
        if not self.pages_site or not self.pages_site.url:
            self._tell("No Pages site for this repository.")
            return
        webbrowser.open(self.pages_site.url)
        self._announce(f"Opened {self.pages_site.url} in browser")

    def _open_event(self, item: ActivityEvent, in_browser: bool = False) -> None:
        """Enter in Activity: what the event is about, here, in its view,
        with Backspace back to the event; said aloud where GHManage has no
        view for it. Open on GitHub (Ctrl+O, ``in_browser``): its page there."""
        if in_browser:
            if not item.url:
                self._tell("This event has no page to open.")
                return
            webbrowser.open(item.url)
            self._announce(f"Opened {item.action} in {item.repo} on GitHub")
            return
        if item.subject_kind in ("issue", "PR") and item.number and item.repo:
            self._open_item_here(item)
            return
        target = parse_github_url(item.url) if item.url else None
        if not self._open_address_here(target, item):
            self._tell(NO_VIEW_SAID)

    def on_go_to_event_repo(self, event: wx.CommandEvent) -> None:
        self._go_to_event_repo()

    def _go_to_event_repo(self) -> None:
        """Open the repository an activity event happened in (G key)."""
        item = self._focused_item()
        if isinstance(item, RepoEntry):
            self._open_repo_from_list(item.name, item)
            return
        if isinstance(item, across.Row):
            self._open_repo_from_list(item.repo, item)
            return
        if not isinstance(item, (ActivityEvent, Notification, Item)) or not item.repo:
            self._announce("No repository for this item.")
            return
        self._open_repo_from_list(item.repo, item)

    def _open_repo_from_list(self, repo: str, item, view: str = VIEW_ISSUES,
                             branch: str = "") -> None:
        """Open ``repo`` from a list of many (Activity, Starred, Watched), in
        ``view``; for Commits, on ``branch`` or else the default branch.

        Remembers the list and the item you were on, so Backspace from that
        view brings you back to it.
        """
        # The item itself, not its row: with a quick filter on, the row
        # number means something else once the filter is gone.
        if self.view_mode == VIEW_ACTIVITY:
            more = self._activity_more
        elif self.view_mode == VIEW_NOTIFICATIONS:
            more = self._notif_more
        else:
            more = False
        saved = (self.view_mode, list(self._view_source()), bool(more),
                 item, self.current_limit)
        if view == VIEW_COMMITS:
            self.commit_branch = branch
        self._select_repo(repo, view)
        # Set after _select_repo, which clears it for an ordinary repo change.
        self._return_to = saved
        self._return_view = view
        # Select it in the repo list too when it is there, so the list on the
        # left agrees with what the right side is showing — and nothing when
        # it isn't, rather than leaving the list you came from selected.
        self.repo_list.SetSelection(wx.NOT_FOUND)
        for i in range(self.repo_list.GetCount()):
            if self.repo_list.GetClientData(i) == repo:
                self.repo_list.SetSelection(i)
                break

    def _return_to_list(self) -> None:
        """Backspace from a repo opened from a list: that list, where you left it."""
        view, items, more, item, limit = self._return_to
        self._return_to = None
        self._pending_target = None
        self._switch_view(view, load=False)
        self.current_limit = limit
        self._restore_repo_selection(None)
        token = self._begin_fetch()
        if view in (VIEW_FILES, VIEW_COMPARE) and isinstance(more, dict):
            # From a comparison, to its pull request and back.
            self._files_of = more["files_of"]
            self._files_back = more["files_back"]
            self._compare_list = more["compare_list"]
            self.filter_text = more["filter_text"]
            self._pending_target = (token, view, "same", item)
            if view == VIEW_FILES:
                self._on_files_loaded(token, items)
            else:
                self._on_compare_commits_loaded(token, items)
        elif view == VIEW_ACTIVITY:
            self._on_activity_loaded(token, items, more, item)
        elif view == VIEW_MY_WORK:
            self._on_my_work_loaded(token, items, item)
        elif view in ACROSS_VIEWS and self._across_matches(view):
            self._on_across_loaded(token, self._across_result, item)
        elif view in SEARCH_VIEWS:
            self._on_search_loaded(token, items, self._search_total, item)
        elif view == VIEW_FAVORITES:
            self._load_favorites_view(focus=item)
        elif view == VIEW_NOTIFICATIONS:
            if self._include_read != self._notif_loaded_include:
                # Include Read was changed while you were away; the list you
                # left no longer matches it.
                self._pending_focus_row = 0
                self._load_items()
            else:
                self._on_notifications_loaded(token, items, more, item, fresh=False)
        else:
            self._on_repo_list_loaded(token, items, item)
        self._announce(f"Back to {self._view_label(view, lower=True)}")

    def _toggle_favorite(self) -> None:
        """Toggle favorite status on the currently focused item (F key)."""
        item = self._focused_item()
        comparison = GhViewerFrame._comparison(self)
        if comparison is not None and not isinstance(item, Commit):
            # A file of a comparison, or none: the comparison, which has an
            # address and can be opened again from Favorites.
            self._favorite_comparison(comparison)
            return
        if not item:
            return

        # In the favorites view, F unfavorites the item
        if self.view_mode == VIEW_FAVORITES and isinstance(item, FavoriteEntry):
            self.favorites = [f for f in self.favorites if f.url != item.url]
            save_favorites(self.favorites)
            self._announce("Removed from favorites")
            self._load_favorites_view()
            self._refresh_repo_list_fav_count()
            return

        if isinstance(item, Notification) and not item.own_page:
            self._announce(
                f"This {item.kind or 'notification'} has no page of its own to favorite, "
                "only its repository's list of them."
            )
            return

        if isinstance(item, ActivityEvent) and not item.subject_url:
            self._announce(
                "This event isn't about an issue, pull request, release or "
                "discussion, so there is nothing to favorite."
            )
            return

        if isinstance(item, Gist):
            self._tell("Gists can't be favorites. Ctrl+Shift+C copies its link.")
            return

        if isinstance(item, Person):
            self._tell("People can't be favorites. Insert follows them.")
            return

        if isinstance(item, InsightRow):
            self._tell("Insights can't be favorites. F on the repository in the "
                       "repository list favorites it.")
            return

        if isinstance(item, ChangedFile):
            self._announce("A changed file can't be a favorite. Backspace, then F "
                           "favorites the pull request or commit.")
            return

        # In other views, F toggles favorite on the current item
        url = getattr(item, "url", "") or ""
        if not url:
            self._announce("No URL for this item — can't favorite.")
            return

        entry = self._build_favorite_entry(item)
        if entry is None:
            self._announce("Can't determine item type for favorite.")
            return

        self.favorites, was_added = toggle_favorite(entry, self.favorites)
        if was_added:
            self._announce("Added to favorites")
        else:
            self._announce("Removed from favorites")
        self._refresh_repo_list_fav_count()
        self._redraw_favorite_marks()

    def _redraw_favorite_marks(self) -> None:
        """Put the ★ on, or take it off, every row whose favorite just changed.

        Every row, not just this one: in Activity several events can be about
        the same issue, and they should all agree.
        """
        if not self.columns:
            return
        for row, item in enumerate(self._shown):
            text = self._item_label(item, self.columns[0])
            self.list_ctrl.SetItem(row, 0, self._favorite_prefix(item) + text)

    def _build_favorite_entry(self, item, repo: str = "") -> FavoriteEntry | None:
        """Build a FavoriteEntry from any item type (Item, Branch, Commit, etc.).
        A row of Categories mode (#130) is its item, in its repository."""
        if isinstance(item, across.Row):
            return GhViewerFrame._build_favorite_entry(self, item.item, item.repo)
        url = getattr(item, "url", "") or ""
        repo = repo or self.repo or ""
        if isinstance(item, Item):
            repo = item.repo or repo
            item_type = "PR" if item.is_pr else "issue"
            title = f"#{item.number} — {item.title}"
            subtitle = item.state_display
        elif isinstance(item, Branch):
            item_type = "branch"
            title = item.name
            subtitle = item.commit_message[:60] if item.commit_message else ""
        elif isinstance(item, Commit):
            item_type = "commit"
            title = item.short_sha
            subtitle = item.message[:60] if item.message else ""
        elif isinstance(item, Tag):
            item_type = "tag"
            title = item.name
            subtitle = item.commit_sha
        elif isinstance(item, Label):
            item_type = "label"
            title = item.name
            subtitle = item.description[:60] if item.description else ""
        elif isinstance(item, Release):
            item_type = "release"
            title = item.tag
            subtitle = item.name
        elif isinstance(item, Workflow):
            item_type = "workflow"
            title = item.name
            subtitle = f"{item.state} — {item.path}"
        elif isinstance(item, WorkflowRun):
            item_type = "workflow run"
            title = f"#{item.run_number} {item.name}"
            subtitle = f"{item.conclusion or item.status} on {item.branch}"
        elif isinstance(item, WorkflowJob):
            item_type = "job"
            title = item.name
            subtitle = item.conclusion or item.status
        elif isinstance(item, PagesFile):
            item_type = "page"
            title = item.path
            subtitle = item.url
        elif isinstance(item, RepoFile):
            item_type = item.kind_display.lower()
            title = item.path
            subtitle = self._code_where() if self.view_mode == VIEW_CODE else ""
        elif isinstance(item, Milestone):
            item_type = "milestone"
            title = item.title
            subtitle = milestoneview.progress(item)
        elif isinstance(item, Discussion):
            # As F on a discussion's Activity event makes it.
            item_type = "discussion"
            title = f"#{item.number} — {item.title}"
            subtitle = item.category
        elif isinstance(item, SecurityAlert):
            item_type = "security alert"
            title = f"{item.kind_display} #{item.number} — {item.summary}"
            subtitle = " — ".join(x for x in (item.severity, item.package) if x)
        elif isinstance(item, RepoEntry):
            item_type = "repository"
            repo = item.name
            title = item.name
            subtitle = item.description[:60] if item.description else ""
        elif isinstance(item, Notification):
            if not item.own_page:
                return None
            repo = item.repo
            item_type = item.kind or "notification"
            title = f"#{item.number} — {item.title}" if item.number else item.title
            subtitle = ""
        elif isinstance(item, ActivityEvent):
            # F on an event favorites what it is about — the issue, pull
            # request, release or discussion — the same entry F makes in that
            # item's own view. Events with no such subject can't be favorited:
            # their address is the repo's, shared by many unrelated events.
            if not item.subject_url:
                return None
            url = item.subject_url
            repo = item.repo
            item_type = item.subject_kind
            if item.number:
                title = f"#{item.number} — {item.title}" if item.title else f"#{item.number}"
            else:
                title = item.title or item.action
            subtitle = ""
        else:
            return None

        from datetime import datetime
        return FavoriteEntry(
            repo=repo,
            item_type=item_type,
            url=url,
            title=title,
            subtitle=subtitle,
            added_at=datetime.now().isoformat(timespec="seconds"),
        )

    def _refresh_repo_list_fav_count(self) -> None:
        """Update the ★ Favorites count in the repo list without full reload."""
        for i in range(self.repo_list.GetCount()):
            data = self.repo_list.GetClientData(i)
            if data == FAVORITES_ENTRY:
                n = len(self.favorites)
                label = f"★ Favorites ({n})" if n else "★ Favorites"
                self._set_repo_list_label(i, label)
                break

    def on_details_key_down(self, event: wx.KeyEvent) -> None:
        """Pass key events through — comment navigation is handled via Alt+N/Alt+P menu accelerators."""
        event.Skip()

    def on_next_comment(self, event: wx.CommandEvent) -> None:
        """Alt+N — jump to the next comment in the details box."""
        self._navigate_comment(1)

    def on_prev_comment(self, event: wx.CommandEvent) -> None:
        """Alt+P — jump to the previous comment in the details box."""
        self._navigate_comment(-1)

    def _navigate_comment(self, direction: int) -> None:
        """Move to the next (1) or previous (-1) comment in the details box."""
        noun = GhViewerFrame._nav_noun(self)
        nouns = "changes or comments" if noun == "change or comment" else f"{noun}s"
        positions = self._comment_positions
        # Spoken, not only shown: nothing moves, so otherwise the key is met
        # with silence.
        if not positions:
            self._tell(f"No {nouns} to navigate.")
            return
        new_idx = self._current_comment + direction
        if new_idx < 0:
            self._tell(f"Already at first {noun}.")
            return
        if new_idx >= len(positions):
            self._tell(f"Already at last {noun}.")
            return
        self._current_comment = new_idx
        line, length = positions[new_idx][:2]
        # Changed Files names what each stop is, a change or a comment, and
        # counts each kind on its own: "Comment 1 of 3".
        kind = positions[new_idx][2] if len(positions[new_idx]) > 2 else None
        start_pos = self._line_to_position(line)
        end_pos = self._line_to_position(line + length)
        if noun != "comment" or kind:
            # Up to the end of its last line, not the newline after it (the
            # last line of all has none).
            text = self.details_text.GetValue()
            if end_pos > start_pos and text[end_pos - 1:end_pos] == "\n":
                end_pos -= 1
        if end_pos - start_pos > SELECTION_READ_MAX:
            # NVDA reads a selection only up to 512 characters; past that it
            # says just "592 characters selected". Select the first line, the
            # heading that says whose it is, and Down Arrow reads on.
            text = self.details_text.GetValue()
            first_nl = text.find("\n", start_pos, end_pos)
            if first_nl > start_pos:
                end_pos = min(first_nl, start_pos + SELECTION_READ_MAX)
            else:
                end_pos = start_pos + SELECTION_READ_MAX
        text = self.details_text.GetValue()
        jaws = speech.jaws_running()
        moved_focus = jaws and wx.Window.FindFocus() is not self.details_text
        self.details_text.SetFocus()
        self.details_text.SetSelection(_ctrl_pos(text, start_pos), _ctrl_pos(text, end_pos))
        self.details_text.ShowPosition(_ctrl_pos(text, start_pos))
        if jaws:
            # JAWS doesn't follow a selection made by a key it doesn't know,
            # so it hears what NVDA and Narrator read from the selection.
            # Forced: this is the text moved to, not feedback to switch off.
            selected = text[start_pos:end_pos]
            if moved_focus:
                # After JAWS has said where focus went, not cut off by it.
                wx.CallLater(150, announce.announce, selected, announce.RESULT,
                             force=True, queued=True)
            else:
                announce.announce(selected, announce.RESULT, force=True)
        if kind:
            kinds = [p[2] if len(p) > 2 else kind for p in positions]
            number = kinds[:new_idx + 1].count(kind)
            self._announce(f"{kind.capitalize()} {number} of {kinds.count(kind)}")
            return
        total = len(positions)
        self._announce(f"{noun.capitalize()} {new_idx + 1} of {total}")

    def _line_to_position(self, line: int) -> int:
        """Convert a 0-based line index to a character position in the
        TextCtrl's text (a Python index; _ctrl_pos makes it the control's)."""
        text = self.details_text.GetValue()
        pos = 0
        for _ in range(max(0, line)):
            nl = text.find("\n", pos)
            if nl < 0:
                return len(text)
            pos = nl + 1
        return pos

    # ── Menu actions ────────────────────────────────────────────────────

    def on_refresh(self, event: wx.CommandEvent) -> None:
        if self.view_mode == VIEW_CODE:
            item = self._focused_item()
            self._code_land = item.path if isinstance(item, RepoFile) else ""
            # A branch moves: read its folders and blame afresh.
            self._code_folders.clear()
            self._blame_cache.clear()
        if self.view_mode == VIEW_FAVORITES:
            self._load_favorites_view()
        elif self.repo or self.view_mode in FEED_VIEWS:
            self.current_limit = self.page_size  # reset to first page
            self._load_items()

    def on_view_more(self, event: wx.CommandEvent) -> None:
        """Increase the fetch limit and reload to show more items."""
        if self.view_mode == VIEW_ACTIVITY:
            if self._activity_more is None:
                self._announce("Activity is still loading.")
                return
            if not self._activity_more:
                whose = "the" if getattr(self, "_activity_of", "") else "your"
                self._announce(
                    f"No older activity. GitHub keeps only {whose} latest "
                    f"{ACTIVITY_MAX} events, from the last 90 days."
                )
                return
            # Land on the first of the older events, not back at the top.
            self._pending_focus_row = len(self._shown)
        elif self.view_mode == VIEW_NOTIFICATIONS:
            if self._notif_more is None:
                self._announce("Notifications are still loading.")
                return
            if not self._notif_more:
                self._announce("That is all your notifications.")
                return
            self._pending_focus_row = frozenset(x.id for x in self.git_items)
        elif self.view_mode in SEARCH_VIEWS:
            have = len(self._view_source())
            if have >= min(self._search_total, SEARCH_MAX):
                self._announce("That is every result GitHub gives for this search.")
                return
            # Only the next page, added to what is here.
            self._search_more = list(self._view_source())
            self._pending_focus_row = len(self._shown)
        elif self.view_mode == VIEW_MY_WORK:
            self._announce("My Work shows up to 100 of each kind. Search (Ctrl+Shift+F) "
                           "finds more.")
            return
        elif self.view_mode == VIEW_ORGS:
            self._announce("That is all your organizations.")
            return
        elif self.view_mode in (VIEW_CODE, VIEW_FILES, VIEW_COMPARE):
            self._announce(f"{self._view_label(self.view_mode)} lists everything at once.")
            return
        elif self.view_mode in ACROSS_VIEWS:
            if self.view_mode == ACROSS_VIEW_OF["releases"] \
                    and settings.load_flag("latest_release_only", True):
                self._tell("With Latest Release Only on, each repository shows its latest "
                           "release, so there are no more to add.")
                return
            per_repo = ACROSS_PAGE * max(1, self.current_limit // max(self.page_size, 1))
            if per_repo >= across.MAX_PER_REPO:
                self._tell(f"Each repository gives at most {across.MAX_PER_REPO} here, "
                           "and that is what's listed.")
                return
        elif self.view_mode in REPO_LIST_VIEWS:
            if len(self.git_items) < self.current_limit:
                label = self._view_label(self.view_mode, lower=True)
                whose = "" if self.view_mode in (VIEW_ORG, VIEW_SHARED, VIEW_USER_REPOS) else "your "
                self._announce(f"That is all {whose}{label}.")
                return
            self._pending_focus_row = len(self._shown)
        elif self.view_mode == VIEW_GISTS:
            if len(self.git_items) < self.current_limit:
                self._announce("That is all your gists.")
                return
            self._pending_focus_row = len(self._shown)
        elif self.view_mode == VIEW_PEOPLE:
            if self._people[0] == "user" or len(self.git_items) < self.current_limit:
                self._announce(f"That is all of {self._view_label(VIEW_PEOPLE, lower=True)}.")
                return
            self._pending_focus_row = len(self._shown)
        elif not self.repo:
            return
        elif (self.view_mode == VIEW_COMMITS and self.commit_branch == ALL_BRANCHES
              and len(self.git_items) < self.current_limit):
            self._announce(
                f"That is every commit All branches reads: the newest "
                f"{ALL_BRANCHES_PER_BRANCH_MAX} of each branch. To go further back, "
                "pick one branch with Ctrl+B."
            )
            return
        self.current_limit += self.page_size
        self._load_items()

    def on_open_browser(self, event) -> None:
        """Ctrl+O, Actions ▸ Open on GitHub: the selected thing's page on
        GitHub, or a published page on the web. From the pane with focus, as
        Copy and F are: in the repository list, the repository."""
        if self._pane_index(self._current_focus()) == 0:
            self._repo_entry_action("browser")
            return
        item = self._focused_item()
        if item is None and GhViewerFrame._comparison(self) is not None:
            self._compare_open_web()  # identical, say, with no rows to open
            return
        if item is None:
            self._tell("Select something in the list to open on GitHub.")
            return
        if isinstance(item, Artifact):
            # Greyed out on the menu; said here for the key.
            self._tell("An artifact has no page on GitHub. Enter downloads it.")
            return
        if isinstance(item, ActivityEvent):
            self._open_event(item, in_browser=True)
            return
        if isinstance(item, Notification):
            self._open_notification(item, in_browser=True)
            return
        url, name = self._web_target(item)
        if not url:
            self._tell(f"{name} has no page to open.")
            return
        webbrowser.open(url)
        self._announce(f"Opened {name} {on_the_web(url)}")

    def _web_target(self, item) -> tuple[str, str]:
        """What Ctrl+O opens for ``item``, and its name: its own page, but a
        release file's release (its own address only downloads it again)."""
        if isinstance(item, across.Row):
            return GhViewerFrame._web_target(self, item.item)
        if isinstance(item, ReleaseAsset):
            release = getattr(self, "assets_release", None)
            if release is not None and release.url and release.tag == item.release_tag:
                url = release.url
            elif item.release_tag and self.repo:
                url = f"https://github.com/{self.repo}/releases/tag/{quote(item.release_tag)}"
            else:
                url = ""
            return url, f"release {item.release_tag}".strip()
        if isinstance(item, PagesBuild):
            return item.url, f"commit {item.commit[:8]}".strip()
        if isinstance(item, PagesFile):
            return item.url, item.path
        if isinstance(item, SecurityAlert):
            return item.url, f"{item.kind_display} alert {item.number}".strip()
        if isinstance(item, FavoriteEntry):
            return item.url, item.title
        if isinstance(item, (Item, Discussion)):
            return item.url, f"#{item.number}"
        if isinstance(item, Person):
            return item.url, item.login
        label = (getattr(item, "name", "") or getattr(item, "short_sha", "")
                 or getattr(item, "title", "") or getattr(item, "path", "")
                 or getattr(item, "login", "") or "it")
        return getattr(item, "url", "") or "", label

    def on_close_item(self, event: wx.CommandEvent) -> None:
        self._do_close()

    def on_reopen(self, event: wx.CommandEvent) -> None:
        self._do_reopen()

    def on_comment(self, event: wx.CommandEvent) -> None:
        if self.view_mode == VIEW_DISCUSSIONS:
            self._comment_on_discussion()
            return
        self._do_comment()

    def on_open_repo(self, event: wx.CommandEvent) -> None:
        """Ctrl+Shift+O — open a repository, or anything in one, by its address.

        Takes OWNER/NAME or any github.com address. An issue, pull request,
        commit, release, workflow run or branch address opens the repository
        on the view that shows it, with it selected. A GitHub address already
        on the clipboard is offered, so pasting from an email is one Enter.
        """
        dlg = wx.TextEntryDialog(
            self,
            "Enter a GitHub address or OWNER/NAME.\n"
            "Repository, issue, pull request, commit, release, workflow run "
            "and branch addresses open in GHManage.",
            "Open Repository or Address",
            self._clipboard_github_url(),
        )
        try:
            if dlg.ShowModal() != wx.ID_OK:
                return
            value = dlg.GetValue().strip()
        finally:
            dlg.Destroy()
        if value:
            self._open_address(value)

    def _clipboard_github_url(self) -> str:
        """The first github.com address on the clipboard, or "".

        Quiet whatever the clipboard holds: another program may have it open,
        or it may hold a picture, and on Windows wx reports either with an
        error box of its own unless logging is suppressed.
        """
        try:
            with wx.LogNull():
                clip = wx.TheClipboard
                if not clip.Open():
                    return ""
                try:
                    if not clip.IsSupported(wx.DataFormat(wx.DF_UNICODETEXT)) and \
                            not clip.IsSupported(wx.DataFormat(wx.DF_TEXT)):
                        return ""
                    data = wx.TextDataObject()
                    if not clip.GetData(data):
                        return ""
                    text = data.GetText()
                finally:
                    clip.Close()
        except Exception:  # noqa: BLE001 — a convenience; never stop the dialog
            return ""
        return first_github_url(text)

    def _open_address(self, value: str) -> None:
        target = parse_github_url(value)
        if target is None:
            self._announce("Couldn't read that. Use a github.com address or OWNER/NAME.")
            return
        if target.kind == "user":
            self._announce(
                f"{target.ref} is a person or organisation, not a repository. "
                "GHManage can't show profiles yet."
            )
            return
        repo = target.repo
        if target.kind == "compare":
            self._select_repo(repo, VIEW_BRANCHES)
            self._select_in_repo_list(repo)
            self._open_compare_address(target.ref)
            return
        if target.kind == "inside":
            # A file, the wiki, a discussion: no view of its own here, so the
            # repository opens — without pinning, as for any link opened
            # from an email.
            self._select_repo(repo)
            self._select_in_repo_list(repo)
            wx.CallLater(150, self._announce,
                         f"GHManage has no view for that page, so {repo} is open on its issues.")
            return
        if target.kind == "repo":
            # Pin it so it shows in the left list across sessions. Only a
            # repository's own address does this: links to single issues,
            # opened from email, would otherwise fill the list.
            self._pinned_repos = add_pinned(repo)
            if repo.lower() in (h.lower() for h in self._hidden_repos):
                # Opening it by name says you want it back.
                self._hidden_repos = unhide_repos([repo])
            self._refresh_repo_list()
            self._select_repo(repo)
            return
        view = ADDRESS_VIEWS.get(target.kind, target.ref if target.kind == "view" else VIEW_ISSUES)
        if view == VIEW_COMMITS:
            # Set before the switch, which loads the commits of commit_branch:
            # the branch named, or the default branch for a commit address.
            self.commit_branch = target.ref if target.kind == "branch" else ""
        self._select_repo(repo, view)
        if target.kind in PENDING_KINDS:
            self._set_pending_target(view, target.kind, target.ref)
            self._speak_landing = True
            self._landing_files = target.kind == "item" and wants_changed_files(value)
        self._select_in_repo_list(repo)
        if target.kind in PENDING_KINDS:
            # A big repository's list takes seconds; say what is coming rather
            # than leave the old list to be heard meanwhile. Later than the
            # focus going back from the dialog, which would cut it off.
            wx.CallLater(150, self._tell,
                         f"Opening {opening_label(target.kind, target.ref)} in {repo}…")

    def _select_in_repo_list(self, repo: str) -> None:
        """Select ``repo`` in the repository list when it is there, else nothing.

        Not case-sensitive: GitHub isn't, and an address typed or pasted
        need not match the case the list shows.
        """
        self.repo_list.SetSelection(wx.NOT_FOUND)
        wanted = repo.lower()
        for i in range(self.repo_list.GetCount()):
            data = self.repo_list.GetClientData(i)
            if isinstance(data, str) and data.lower() == wanted:
                self.repo_list.SetSelection(i)
                break

    def on_remove_repo(self, event: wx.CommandEvent) -> None:
        """Delete or File ▸ Remove from List: take the selected repository or
        saved search out of the list."""
        idx = self.repo_list.GetSelection()
        if idx == wx.NOT_FOUND:
            self._announce("Select a repository in the list first.")
            return
        name = self.repo_list.GetClientData(idx)
        if not name:
            return
        if name == FAVORITES_ENTRY or name in ENTRY_VIEWS or (
                not name.startswith(SEARCH_ENTRY_PREFIX) and not is_repo_entry(name)):
            self._announce("That entry is always in the list.")
            return
        if name.startswith(SEARCH_ENTRY_PREFIX):
            label = name[len(SEARCH_ENTRY_PREFIX):]
            # Asked first: unlike a repository, a saved search can't be
            # brought back, and Delete is one stray keypress.
            if wx.MessageBox(f"Remove the saved search '{label}'?\n\n"
                             "It can't be brought back.", "Remove Saved Search",
                             wx.YES_NO | wx.ICON_QUESTION, self) != wx.YES:
                return
            self.saved_searches = remove_saved_search(label)
            self._refresh_repo_list()
            self._select_repo_row(idx)
            self._announce(f"Removed the saved search '{label}'.")
            return
        if not self._repos_known:
            # Until your repositories are in, there's no telling whether this
            # one is yours, and unpinning one that is would not last.
            if self._repos_failed:
                # Nothing else reloads the list short of switching account,
                # so try again now rather than send you looking.
                self._load_repos()
                self._announce("Your repositories couldn't be loaded, so nothing can be "
                               "removed yet. Loading them again; try once they are in.")
            else:
                self._announce("The repository list is still loading. "
                               "Try again when it has loaded.")
            return
        self._pinned_repos = remove_pinned(name)
        # One from your GitHub account would come straight back on the next
        # load, so it is hidden instead. A pinned one that is also yours
        # needs both, or it would only lose its pin.
        from_account = any(r.get("nameWithOwner", "").lower() == name.lower()
                           for r in self._all_repos)
        if from_account:
            self._hidden_repos = hide_repo(name)
        self._refresh_repo_list()
        self._select_repo_row(idx)
        if from_account:
            self._announce(f"Removed {name} from the list. "
                           "File, Hidden Repositories brings it back.")
        else:
            self._announce(f"Removed {name} from the list.")

    # ── Archiving and deleting on GitHub (#68) ──────────────────────────

    def _known_archived(self, repo: str) -> bool:
        """Whether one of your repositories is archived, as last loaded.
        False for a repository that isn't yours: it is checked when asked."""
        return any(r.get("nameWithOwner", "").lower() == repo.lower() and r.get("isArchived")
                   for r in self._all_repos)

    def _selected_repository(self) -> tuple[int, str] | None:
        """The repository row selected in the list, or None, said why. Not
        Favorites, the views, or a saved search: they aren't on GitHub."""
        idx = self.repo_list.GetSelection()
        if idx == wx.NOT_FOUND:
            self._announce("Select a repository in the list first.")
            return None
        name = self.repo_list.GetClientData(idx)
        if (not isinstance(name, str) or not name or name == FAVORITES_ENTRY
                or name in ENTRY_VIEWS or name.startswith(SEARCH_ENTRY_PREFIX)
                or not is_repo_entry(name)):
            self._announce("Select a repository in the list first.")
            return None
        return idx, name

    def _with_admin(self, repo: str, doing: str, then) -> None:
        """Check, off the UI thread, that you can ``doing`` ``repo`` (admin
        rights), then call ``then(admin_info)`` on the UI thread. One at a
        time: a second while one is under way would stack its question on
        top of the first."""
        if getattr(self, "_admin_pending", None):
            self._tell(f"Still working on {self._admin_pending}.")
            return
        self._admin_pending = repo
        self._announce(f"Checking your rights on {repo}…")

        def done(call, *args) -> None:
            self._admin_pending = None
            call(*args)

        def worker() -> None:
            try:
                info = repo_admin(repo)
            except GhError as exc:
                wx.CallAfter(done, self._tell, f"Couldn't check {repo}: {exc}")
                return
            if not info.admin:
                wx.CallAfter(done, self._tell, f"You need admin rights on {repo} to {doing} it.")
                return
            wx.CallAfter(done, then, info)

        threading.Thread(target=worker, daemon=True).start()

    def on_archive_repo(self) -> None:
        """File ▸ Archive or Unarchive Repository: read-only on GitHub, or
        back again. It can be undone, so a plain Yes or No is enough."""
        chosen = self._selected_repository()
        if chosen is None:
            return
        repo = chosen[1]

        def ask(info) -> None:
            archive = not info.archived
            if archive:
                question = (f"Archive {repo}?\n\nIt becomes read-only on GitHub: no new "
                            "issues, pull requests, comments or pushes. You can unarchive "
                            "it later.")
            else:
                question = (f"{repo} is archived. Unarchive it?\n\nIssues, pull requests, "
                            "comments and pushes are allowed again.")
            title = "Archive Repository" if archive else "Unarchive Repository"
            if wx.MessageBox(question, title, wx.YES_NO | wx.NO_DEFAULT | wx.ICON_QUESTION,
                             self) != wx.YES:
                return
            self._announce(f"{'Archiving' if archive else 'Unarchiving'} {repo}…")

            def worker() -> None:
                try:
                    set_archived(repo, archive)
                except GhError as exc:
                    wx.CallAfter(self._tell,
                                 f"Couldn't {'archive' if archive else 'unarchive'} {repo}: {exc}")
                    return
                wx.CallAfter(self._on_archived, repo, archive)

            threading.Thread(target=worker, daemon=True).start()

        self._with_admin(repo, "archive or unarchive", ask)

    # Lists of repositories, whose rows can say "archived" or be the one deleted.
    _REPO_LIST_VIEWS = (VIEW_STARRED, VIEW_WATCHED, VIEW_ORG, VIEW_SHARED, VIEW_SEARCH_REPOS)

    def _shows_repo(self, repo: str) -> bool:
        """Whether the right-hand list is ``repo``'s, or a list of repositories."""
        return ((self.repo or "").lower() == repo.lower()
                or self.view_mode in self._REPO_LIST_VIEWS)

    def _on_archived(self, repo: str, archived: bool) -> None:
        for r in self._all_repos:
            if r.get("nameWithOwner", "").lower() == repo.lower():
                r["isArchived"] = archived
        self._tell(f"Archived {repo}. It is read-only on GitHub now." if archived
                   else f"Unarchived {repo}.")
        if self._shows_repo(repo):
            self._load_items()  # so "Archived (read-only)" shows or goes

    def on_delete_repo(self) -> None:
        """File ▸ Delete Repository from GitHub: gone for good, with
        everything in it, once you have typed its name back."""
        chosen = self._selected_repository()
        if chosen is None:
            return
        row, repo = chosen

        def ask(info) -> None:
            dlg = DeleteRepoDialog(self, repo, info.archived)
            try:
                if dlg.ShowModal() != wx.ID_OK:
                    self._announce(f"{repo} was not deleted.")
                    return
            finally:
                dlg.Destroy()
            self._announce(f"Deleting {repo}…")

            def worker() -> None:
                try:
                    delete_repo(repo)
                except MissingScope as exc:
                    wx.CallAfter(self._on_delete_scope, exc)
                    return
                except GhError as exc:
                    wx.CallAfter(self._tell, f"Couldn't delete {repo}: {exc}")
                    return
                wx.CallAfter(self._on_repo_deleted, repo, row)

            threading.Thread(target=worker, daemon=True).start()

        self._with_admin(repo, "delete", ask)

    def _on_delete_scope(self, exc: MissingScope) -> None:
        self._permission_needed("Delete Repository from GitHub",
                                "Couldn't delete the repository", exc)

    def _on_repo_deleted(self, repo: str, row: int) -> None:
        """Take every trace of it out of GHManage. The list isn't fetched from
        GitHub again: for a few seconds GitHub can still list a repository
        it has just deleted."""
        key = repo.lower()
        self._all_repos = [r for r in self._all_repos
                           if r.get("nameWithOwner", "").lower() != key]
        if any(p.lower() == key for p in self._pinned_repos):
            self._pinned_repos = remove_pinned(repo)
        kept = [f for f in self.favorites if (f.repo or "").lower() != key]
        favorites_changed = len(kept) != len(self.favorites)
        if favorites_changed:
            self.favorites = kept
            save_favorites(kept)
        # Where you are now, unless that is the row deleted: you may have
        # moved on while gh was working, and the old row number may be
        # another entry by now.
        idx = self.repo_list.GetSelection()
        current = self.repo_list.GetClientData(idx) if idx != wx.NOT_FOUND else None
        self._refresh_repo_list()
        if not isinstance(current, str) or current.lower() == key:
            self._select_repo_row(row)
        self._tell(f"Deleted {repo} from GitHub.")
        if (self.repo or "").lower() == key:
            # Everything on the right would now fail against a repository
            # that isn't there: show your notifications instead, as after
            # switching account.
            self.repo = None
            self._return_to = None
            self._switch_view(VIEW_NOTIFICATIONS)
            self._update_title()
        elif self.view_mode == VIEW_FAVORITES and favorites_changed:
            self._load_favorites_view()
        elif self.view_mode in self._REPO_LIST_VIEWS:
            self._load_items()

    def _select_repo_row(self, row: int) -> None:
        """After a removal: the row that took the removed one's place, or the
        last, so you are where you were rather than somewhere else."""
        count = self.repo_list.GetCount()
        if count:
            self.repo_list.SetSelection(min(row, count - 1))

    def on_hidden_repos(self, event) -> None:
        """File ▸ Hidden Repositories: put removed repositories back."""
        if not self._hidden_repos:
            self._announce("No repositories are hidden.")
            return
        names = sorted(self._hidden_repos, key=str.lower)
        shown: list[str] = []

        def show_again(name: str) -> None:
            self._unhide([name])
            shown.append(name)

        dlg = HiddenReposDialog(self, names, show_again)
        try:
            dlg.ShowModal()
        finally:
            dlg.Destroy()
        if shown:
            n = len(shown)
            self._announce(f"Showing {n} {'repository' if n == 1 else 'repositories'} again.")

    def _unhide(self, names: list[str]) -> None:
        self._hidden_repos = unhide_repos(names)
        self._refresh_repo_list()

    def _refresh_repo_list(self) -> None:
        """Rebuild the repo list from cached gh results + current pinned repos."""
        self._on_repos_loaded(self._all_repos)

    def on_goto(self, event: wx.CommandEvent) -> None:
        """Ctrl+G — open a dialog to jump to a specific issue/PR by number."""
        if self.view_mode != VIEW_ISSUES:
            self._announce("Go To is only available in Issues & PRs view.")
            return
        if not self.items:
            self._announce("No items loaded. Load a repository first.")
            return
        dlg = wx.NumberEntryDialog(
            self,
            "Enter the issue or PR number:",
            "Go To Issue #",
            "Go To Issue",
            1,
            1,
            1000000,
        )
        if dlg.ShowModal() == wx.ID_OK:
            number = dlg.GetValue()
            self._goto_issue(number)
        dlg.Destroy()

    def on_filter(self, event: wx.CommandEvent) -> None:
        """Ctrl+F — quick filter the current list by text across all columns."""
        dlg = wx.TextEntryDialog(
            self,
            "Filter the current list (case-insensitive).\n"
            "Matches against all visible columns.\n"
            "Leave empty to clear the filter.",
            "Quick Filter",
            self.filter_text,
        )
        if dlg.ShowModal() == wx.ID_OK:
            self.filter_text = dlg.GetValue().strip()
            self._refresh_list_display()
            if self.filter_text:
                self._announce(f"Filter: '{self.filter_text}' applied")
            else:
                self._announce("Filter cleared")
        dlg.Destroy()

    def _clear_filter(self) -> None:
        """Clear the quick filter and refresh the display."""
        if not self.filter_text:
            self._announce("No filter active.")
            return
        self.filter_text = ""
        self._refresh_list_display()
        self._announce("Filter cleared")

    def _matches_filter(self, item) -> bool:
        """Return True if the item matches the current filter text (or no filter)."""
        if not self.filter_text:
            return True
        needle = self.filter_text.lower()
        if isinstance(item, FavoriteEntry):
            haystack = " ".join([
                item.item_type, item.repo, item.title, item.subtitle,
            ]).lower()
            return needle in haystack
        row = item.to_row(self.columns)
        haystack = " ".join(str(v) for v in row.values()).lower()
        return needle in haystack

    def _filtered_items(self) -> list:
        """Return the filtered list for the current view mode."""
        if self.view_mode in ITEM_VIEWS:
            return [it for it in self.items if self._matches_filter(it)]
        elif self.view_mode == VIEW_FAVORITES:
            return [fav for fav in self.favorites if self._matches_filter(fav)]
        else:
            return [it for it in self.git_items if self._matches_filter(it)]

    def _update_filter_status(self) -> None:
        """Show the filter state in the status bar, or take it off when none."""
        if not self.filter_text:
            self.status_bar.set_item("filter", "")
            return
        total = len(self.items) if self.view_mode in ITEM_VIEWS else (
            len(self.favorites) if self.view_mode == VIEW_FAVORITES else len(self.git_items)
        )
        shown = len(self._filtered_items())
        self.status_bar.set_item("filter", f"Filter: '{self.filter_text}' ({shown}/{total})")

    def _goto_issue(self, number: int) -> None:
        """Select the item with the given number and focus the details box.

        If the item isn't in the currently loaded list (e.g. it's closed, or
        beyond the fetch limit), it's fetched on-demand via ``gh`` and inserted
        into the list so the user can still view it.
        """
        for item in self.items:
            if item.number == number:
                row = self._row_of(item)
                if row < 0:
                    # Hidden by the quick filter: drop it rather than jump
                    # to a row that isn't there.
                    self.filter_text = ""
                    self._populate_filtered_list(self.items, use_favorite_prefix=True)
                    row = self._row_of(item)
                self.list_ctrl.SetFocus()
                self.list_ctrl.Select(row, on=True)
                self.list_ctrl.Focus(row)
                self._show_details(row)
                # Move focus to the details box so user can read/navigate comments
                wx.CallLater(100, self.details_text.SetFocus)
                self._say_landing(self._landed_on(item, number))
                return
        if self.view_mode != VIEW_ISSUES or not self.repo:
            return  # left the issues list before this ran (it may be scheduled)
        # Not in the current list — fetch it on-demand in the background
        self._say_landing(f"#{number} not in current list, fetching…", final=False)
        # Read here, on the UI thread: by the time the worker runs, another
        # repository may be open, and its #number is a different item.
        repo = self.repo

        def worker() -> None:
            try:
                item = fetch_item_by_number(number, repo)
            except GhError as exc:
                wx.CallAfter(self._goto_error, number, str(exc))
                return
            except Exception as exc:
                # Anything escaping here kills the thread silently and leaves
                # the status on "fetching…" for good. A bare str() of, say, a
                # KeyError is just "'number'", so name the kind of error too.
                wx.CallAfter(self._goto_error, number,
                             f"Unexpected error ({type(exc).__name__}: {exc})")
                return
            wx.CallAfter(self._on_goto_fetched, item, number, repo)

        threading.Thread(target=worker, daemon=True).start()

    def _goto_error(self, number: int, msg: str) -> None:
        """Show an error dialog when a Go To fetch fails."""
        self._say_landing(f"Error fetching #{number}: {msg}")
        wx.MessageBox(
            f"Could not fetch #{number}:\n{msg}",
            "Go To Error",
            wx.OK | wx.ICON_WARNING,
            self,
        )

    def _on_goto_fetched(self, item: Optional[Item], number: int,
                         repo: Optional[str] = None) -> None:
        """Called when an on-demand fetch for Go To completes."""
        # Go To inserts into the issues list. If the view or the repository
        # moved on while the fetch was running, that list is not what is on
        # screen any more.
        if self.view_mode != VIEW_ISSUES or (repo is not None and repo != self.repo):
            self._say_landing(f"Left the issues list before #{number} arrived.")
            return
        if item is None:
            self._say_landing(f"#{number} not found in {self.repo}.")
            wx.MessageBox(
                f"#{number} does not exist as an issue or PR in {self.repo}.",
                "Not Found",
                wx.OK | wx.ICON_INFORMATION,
                self,
            )
            return
        # Insert the fetched item into the list and select it
        self.items.append(item)
        self.items = sort_items(self.items, self.sort_order)
        idx = next((i for i, it in enumerate(self.items) if it.number == number), -1)
        if idx < 0:
            self._say_landing(f"#{number} could not be added to the list.")
            return
        # Rebuild the list ctrl to reflect the new sorted order. The filter
        # goes: the item asked for by number has to be in the list.
        self.filter_text = ""
        self._populate_filtered_list(self.items, use_favorite_prefix=True)
        row = self._row_of(self.items[idx])
        self.list_ctrl.SetFocus()
        self.list_ctrl.Select(row, on=True)
        self.list_ctrl.Focus(row)
        self._show_details(row)
        if getattr(self, "_landing_files", False) and item.is_pr:
            # …/pull/N/files: its changed files. The landing is said after
            # the switch, as _go_in does, so the move doesn't cut it off.
            self._landing_files = False
            msg = self._landed_on(item, number)
            self._show_changed_files()
            wx.CallLater(150, self._say_landing, msg)
            return
        wx.CallLater(100, self.details_text.SetFocus)
        self._say_landing(self._landed_on(item, number))

    def on_select_branch(self, event: wx.CommandEvent) -> None:
        """Ctrl+B — select which branch to view commits for; in Files, which
        branch or tag to look at."""
        if self.view_mode == VIEW_CODE and self.repo:
            self._choose_code_ref()
            return
        if self.view_mode != VIEW_COMMITS:
            self._tell("Select Branch is for the Commits and Files views.")
            return
        if not self.repo:
            self._announce("No repository loaded.")
            return
        # Fetch branch names in background, then show a selection dialog
        self._announce("Loading branches…")

        def worker() -> None:
            try:
                names = fetch_branch_names(self.repo, 200)
                wx.CallAfter(self._show_branch_picker, names)
            except GhError as exc:
                wx.CallAfter(self._on_items_error, str(exc))

        threading.Thread(target=worker, daemon=True).start()

    def _show_branch_picker(self, names: list[str]) -> None:
        """Show a dialog to pick a branch for the commits view."""
        if not names:
            self._announce("No branches found.")
            return
        current = self.commit_branch if self.commit_branch else names[0]
        if current == ALL_BRANCHES:
            current = ALL_BRANCHES_CHOICE
        # Every branch at once comes first. Git allows no spaces in a branch
        # name, so "All branches" can't be one.
        names = [ALL_BRANCHES_CHOICE] + names
        dlg = wx.SingleChoiceDialog(
            self,
            "Select a branch to view commits:",
            "Select Branch",
            names,
        )
        # Try to pre-select the current branch
        if current in names:
            dlg.SetSelection(names.index(current))
        if dlg.ShowModal() == wx.ID_OK:
            selected = dlg.GetStringSelection()
            dlg.Destroy()
            if selected == ALL_BRANCHES_CHOICE:
                selected = ALL_BRANCHES
            if selected and selected != self.commit_branch:
                self.commit_branch = selected
                self.current_limit = self.page_size
                self._load_items()
                if selected == ALL_BRANCHES:
                    self._announce("Showing commits on all branches")
                else:
                    self._announce(f"Showing commits on branch {selected}")
        else:
            dlg.Destroy()

    # ── Comparing ───────────────────────────────────────────────────────
    #
    # Two branches, tags or commits compared. What head changed shows in
    # Changed Files, with its lines and its keys; the commits each way in
    # VIEW_COMPARE, a list like File History's. L moves between them. All of
    # it is one visit: Backspace from any of them goes back where it began.

    def _comparison(self) -> CompareResult | None:
        """The comparison showing, or None."""
        src = getattr(self, "_files_of", None)
        if (getattr(self, "view_mode", None) in (VIEW_FILES, VIEW_COMPARE)
                and isinstance(src, CompareResult)):
            return src
        return None

    def _comparison_in_hand(self) -> CompareResult | None:
        """The comparison to name: the one showing, or the one a commit's files
        were opened from, which Backspace goes back to."""
        comparison = GhViewerFrame._comparison(self)
        if comparison is not None or getattr(self, "view_mode", None) != VIEW_FILES:
            return comparison
        back = getattr(self, "_files_back", None) or {}
        src = back.get("files_of") if back.get("view") == VIEW_COMPARE else None
        return src if isinstance(src, CompareResult) else None

    def _loaded_comparison(self) -> CompareResult | None:
        """The comparison showing, once GitHub has answered; else it says so."""
        r = self._comparison()
        if r is None:
            self._tell("This is for a comparison, and none is showing.")
        elif not r.loaded:
            self._tell(f"{compareview.name(r)} hasn't loaded.")
            return None
        return r

    def on_compare_branches(self, event: wx.CommandEvent) -> None:
        """Ctrl+Shift+B: choose two things to compare, starting from the row."""
        if not self.repo or self.view_mode in REPOLESS_VIEWS:
            self._tell("Select a repository first: Compare Branches compares two "
                       "branches of one.")
            return
        repo = self.repo
        base, head = self._compare_defaults()
        self._announce("Getting the branches and tags…")

        def worker() -> None:
            try:
                default = fetch_default_branch(repo)
                branches, tags = fetch_ref_names(repo)
            except GhError as exc:
                wx.CallAfter(self._tell, f"Couldn't get the branches: {exc}")
                return
            wx.CallAfter(self._show_compare_dialog, repo, default, branches, tags, base, head)

        threading.Thread(target=worker, daemon=True).start()

    def _compare_defaults(self) -> tuple[str, str]:
        """(base, head) to start the dialog on, from what you are on. Empty
        where it says nothing, for the dialog to fill in."""
        comparison = self._comparison()
        if comparison is not None:
            return comparison.base, comparison.head
        item = self._focused_item()
        if isinstance(item, Branch):
            return "", item.name
        if isinstance(item, (Tag, Release)):
            return self._previous_ref(item), self._ref_name(item)
        if isinstance(item, Commit) and self.view_mode in (VIEW_COMMITS, VIEW_HISTORY):
            return item.short_sha, self._commits_branch()
        if self.view_mode == VIEW_CODE:
            return "", self._code_ref or ""
        return "", ""

    @staticmethod
    def _ref_name(item) -> str:
        return item.tag if isinstance(item, Release) else item.name

    def _previous_ref(self, item) -> str:
        """The tag or release listed after ``item``: they are newest first. ""
        for the last, or one that isn't in the list."""
        source = self.git_items
        idx = next((i for i, it in enumerate(source) if it is item), -1)
        if idx < 0:
            return ""
        # A draft release's tag may not exist yet.
        return next((self._ref_name(it) for it in source[idx + 1:]
                     if not getattr(it, "draft", False)), "")

    def _commits_branch(self) -> str:
        """The branch the Commits view is on; "" for the default, or for every
        branch, where there is no one branch."""
        return "" if self.commit_branch == ALL_BRANCHES else (self.commit_branch or "")

    def _show_compare_dialog(self, repo: str, default: str, branches: list, tags: list,
                             base: str, head: str) -> None:
        if repo != self.repo:
            return  # moved to another repository while they were read
        refs = list(dict.fromkeys(([default] if default else []) + branches + tags))
        base = base or self._compare_last_base.get(repo, default)
        if head == base:
            head = ""  # on the branch it would be compared with: choose another
        dlg = CompareDialog(self, repo, refs, base, head or self._commit_head_default(default))
        try:
            if dlg.ShowModal() != wx.ID_OK:
                self._announce("Compare cancelled.")
                return
            base, head = dlg.values()
        finally:
            dlg.Destroy()
        self._compare_last_base[repo] = base
        self._open_compare(base, head)

    def _commit_head_default(self, default: str) -> str:
        """A commit's comparison with nothing else named runs up to the default branch."""
        if self.view_mode in (VIEW_COMMITS, VIEW_HISTORY) and isinstance(self._focused_item(), Commit):
            return default
        return ""

    def _compare_with(self) -> None:
        """C on a row: straight to the comparison it is most often wanted for."""
        item = self._focused_item()
        if isinstance(item, Branch):
            self._open_compare("", item.name)  # "": the default branch, once asked
        elif isinstance(item, (Tag, Release)):
            name = self._ref_name(item)
            previous = self._previous_ref(item)
            if previous:
                self._open_compare(previous, name)
            else:
                self._tell(f"{name} is the last one listed, so there is none before it "
                           "to compare with.")
        elif isinstance(item, Commit):
            self._open_compare(item.short_sha, self._commits_branch())
        else:
            self._tell("Select a branch, commit, tag or release first.")

    def _compare_back(self) -> dict:
        """Where Backspace from a new comparison goes: the list you are in as
        it is, or Branches from a list that couldn't be put back as it was.
        A comparison made from a comparison goes back where the first did."""
        if self._comparison() is not None and self._files_back:
            return self._files_back
        view = self.view_mode
        restorable = view == VIEW_ISSUES or view in COMPARE_BACK_KINDS
        # Still loading, or failed: what the list holds is the last view's, so
        # coming back reads it again rather than drawing those.
        landed = getattr(self, "_landed_token", None) == self._fetch_token
        return {
            "view": view if restorable else VIEW_BRANCHES,
            "items": list(self._view_source()) if restorable and landed else None,
            "item": self._focused_item() if restorable else None,
            "limit": self.current_limit,
            "filter_text": self.filter_text if restorable else "",
            "label_filter": self.label_filter if restorable else "",
            "milestone_filter": getattr(self, "milestone_filter", None) if restorable else None,
            "commit_branch": self.commit_branch if restorable else "",
            "branches_unread": self._branches_unread,
            "return_to": self._return_to if restorable else None,
            "return_view": getattr(self, "_return_view", VIEW_ISSUES),
        }

    def _open_compare(self, base: str, head: str, back: dict | None = None) -> None:
        """Compare ``head`` with ``base``; either may be "" for the default
        branch, which GitHub is asked for on the way."""
        back = back or self._compare_back()
        self._switch_view(VIEW_FILES, load=False)
        # Set after the switch, which clears them on the way in to anything else.
        self._files_of = CompareResult(base=base, head=head)
        self._files_back = back
        self._compare_list = compareview.FILES
        self.filter_text = ""
        # The way back has its copy. Left here, they would be drawn as files
        # if this fails and the list is redrawn.
        self.git_items, self.items = [], []
        self._update_title()
        self._tell(f"Comparing {head or 'the default branch'} with "
                   f"{base or 'the default branch'}…")
        self._load_items()

    def _open_compare_address(self, ref: str) -> None:
        """The comparison a GitHub address names, just after the repository
        has opened on Branches; back goes to Branches and on from there."""
        base, head = compare_refs(ref)
        self._open_compare(base, head, back={
            "view": VIEW_BRANCHES, "items": None, "item": None,
            "limit": self.current_limit, "filter_text": "", "label_filter": "",
            "milestone_filter": None, "commit_branch": "",
            "branches_unread": self._branches_unread,
            "return_to": self._return_to,
            "return_view": getattr(self, "_return_view", VIEW_ISSUES),
        })

    def _read_comparison(self, token: int, repo: str, src: CompareResult) -> None:
        """On the load's thread: the comparison from GitHub."""
        try:
            base, head = src.base, src.head
            if not base or not head:
                default = fetch_default_branch(repo)
                base, head = base or default, head or default
            result = fetch_compare(repo, base, head)
        except GhError as exc:
            wx.CallAfter(self._on_compare_failed, token, src, str(exc))
            return
        wx.CallAfter(self._on_compare_loaded, token, result)

    def _on_compare_failed(self, token: int, src: CompareResult, err: str) -> None:
        if not self._fetch_is_current(token):
            return
        said = (f"Couldn't compare {src.head or 'the default branch'} with "
                f"{src.base or 'the default branch'}. "
                + ("GitHub can't find one of them." if "Not Found" in err else err))
        self.details_text.SetValue(said)
        self._set_view_status(said, keys_hint("R=try again", "Backspace=back"))
        # Focus is on an empty list, which gives a screen reader nothing else.
        announce.announce(said, announce.RESULT)

    def _on_compare_loaded(self, token: int, result: CompareResult) -> None:
        if not self._fetch_is_current(token):
            return  # the user has moved on; this belongs to a view they left
        was = self._files_of
        self._files_of = result
        # R stays on the list it was on, if that still has anything in it.
        refreshed = isinstance(was, CompareResult) and was.loaded
        keep = refreshed and self._compare_list in compareview.lists_of(result)
        which = self._compare_list if keep else compareview.first_list(result)
        # Coming back to a row of it (from View User, say) isn't news.
        target = self._pending_target
        self._compare_summary_due = not (target and target[0] == token)
        self._show_compare_list(which, token)

    def _show_compare_list(self, which: str, token: int | None = None) -> None:
        """One of the comparison's lists, in the view that shows it. With the
        ``token`` of the load that just read it, what that load was waiting to
        land on and the filter stay; without, it is a new list and they go."""
        result, back = self._files_of, self._files_back
        filter_text = self.filter_text
        self._compare_list = which
        self._switch_view(VIEW_FILES if which == compareview.FILES else VIEW_COMPARE, load=False)
        # Set after the switch, as a switch to anything else clears them.
        self._files_of, self._files_back = result, back
        self.filter_text = filter_text if token is not None else ""
        token = self._begin_fetch() if token is None else token
        if which == compareview.FILES:
            self._on_files_loaded(token, result.files)
        else:
            self._on_compare_commits_loaded(token, compareview.commits_of(result, which))

    def _on_compare_commits_loaded(self, token: int, commits: list) -> None:
        if not self._fetch_is_current(token):
            return
        self.git_items = commits
        self.items = []
        filtered = self._populate_filtered_list(commits, use_favorite_prefix=True)
        row = self._take_pending_row(commits, token)
        self._compare_arrive(token, filtered, row)

    def _set_compare_status(self) -> None:
        r = self._files_of
        on_files = self.view_mode == VIEW_FILES
        has_rows = bool(self.git_items)
        self._set_view_status(
            f"{compareview.LIST_NAMES[self._compare_list]}: {compareview.summary(r)}",
            keys_hint(
                enter_hint(self.view_mode) if has_rows else "",
                ctrl_o_hint(self.view_mode) if has_rows else "",
                "L=next list  S=swap  P=pull request  I=summary",
                "W=whole file  Alt+N/Alt+P=next/previous change" if on_files and has_rows else "",
                "F=favorite  R=refresh  Ctrl+F=filter",
            ),
        )
        self._update_actions_menu()

    def _compare_arrive(self, token: int, filtered, row: int) -> None:
        """A list of the comparison is in place: its status, then focus on its
        row, then what it is, the whole summary if this is the first of it."""
        r = self._files_of
        said = (compareview.summary(r) if self._compare_summary_due
                else compareview.list_said(r, self._compare_list))
        self._compare_summary_due = False
        self._set_compare_status()
        self._update_title()
        if not self.git_items:
            self.details_text.SetValue(compareview.summary(r))

        def land() -> None:
            if not self._fetch_is_current(token):
                return
            if filtered:
                self._focus_list(row)
                # Later than the row focus lands on, whose reading would
                # otherwise cut this off; a status, so it waits for that.
                wx.CallLater(200, self._if_still_current, token, announce.announce,
                             said, announce.STATUS)
            else:
                # An empty list gives a screen reader nothing else to say.
                announce.announce(said, announce.RESULT)

        wx.CallLater(100, land)

    def _compare_next_list(self) -> None:
        """L: from what head changed, to the commits it has, to those it lacks."""
        r = self._loaded_comparison()
        if r is None:
            return
        which = compareview.next_list(r, self._compare_list)
        if which == self._compare_list:
            self._tell(f"{compareview.LIST_NAMES[which]} is the only list here. "
                       f"{compareview.relation(r)}")
            return
        self._show_compare_list(which)

    def _compare_swap(self) -> None:
        """S: the same two the other way round, from GitHub, since what each
        one changed differs."""
        r = self._loaded_comparison()
        if r is not None:
            self._open_compare(r.head, r.base, back=self._files_back)

    def _compare_say_summary(self) -> None:
        r = self._loaded_comparison()
        if r is not None:
            # The key exists only to say this.
            self._tell(compareview.summary(r), force=True)

    def _compare_open_web(self) -> None:
        r = self._loaded_comparison()
        if r is None:
            return
        if not r.url:
            self._tell(f"{compareview.name(r)} has no page to open.")
            return
        webbrowser.open(r.url)
        self._announce(f"Opened {compareview.name(r)} on GitHub")

    def _favorite_comparison(self, r: CompareResult) -> None:
        """F in a comparison's files: the comparison, for Enter in Favorites
        to open again."""
        if not r.url:
            self._tell("This comparison hasn't loaded, so it has no address to favorite.")
            return
        entry = FavoriteEntry(self.repo or "", "compare", r.url, f"{r.base}...{r.head}",
                              compareview.relation(r))
        self.favorites, added = toggle_favorite(entry, self.favorites)
        self._tell("Comparison added to favorites" if added
                   else "Comparison removed from favorites")
        self._refresh_repo_list_fav_count()

    def _compare_pull(self) -> None:
        """P: the open pull request of this comparison, or a new one."""
        r = self._loaded_comparison()
        if r is None:
            return
        if r.pull is not None:
            self._open_comparison_pull(r)
            return
        if not r.ahead_by:
            self._tell(f"{r.head} has no commits {r.base} lacks, so there is nothing "
                       "for a pull request to bring in.")
            return
        if self._pull_busy:
            self._tell("Already creating a pull request.")
            return
        if ":" in r.base:
            self._tell(f"A pull request can't go into {r.base}, which is in another "
                       "owner's repository, from here.")
            return
        repo = self.repo
        self._announce("Checking the branches…")

        def worker() -> None:
            # The head may be another owner's, which can't be looked up here.
            refs = [r.base] + ([] if ":" in r.head else [r.head])
            not_branch = next((ref for ref in refs if is_branch(repo, ref) is False), "")
            wx.CallAfter(self._show_pull_dialog, r, not_branch)

        threading.Thread(target=worker, daemon=True).start()

    def _show_pull_dialog(self, r: CompareResult, not_branch: str) -> None:
        if self._comparison() is not r or self._pull_busy:
            return  # moved on while GitHub was asked
        if not_branch:
            self._tell(f"{not_branch} isn't a branch, and a pull request needs a branch "
                       "at each end.")
            return
        key = (self.repo, r.base, r.head)
        title, body, draft = self._pull_drafts.get(key, (*compareview.pull_prefill(r), False))
        dlg = NewPullRequestDialog(self, self.repo, r.base, r.head, title, body, draft)
        try:
            if dlg.ShowModal() != wx.ID_OK:
                self._pull_drafts[key] = dlg.pull_values()
                self._announce("Pull request not created.")
                return
            title, body, draft = dlg.pull_values()
        finally:
            dlg.Destroy()
        self._pull_drafts[key] = (title, body, draft)
        self._pull_busy = True
        repo = self.repo
        self._announce("Creating the pull request…")

        def worker() -> None:
            try:
                number, url = create_pull_request(repo, r.base, r.head, title, body, draft)
            except IssueCreatedUnreadable:
                # It exists; keeping the draft would invite creating it twice.
                wx.CallAfter(self._on_pull_unreadable, key)
                return
            except GhError as exc:
                wx.CallAfter(self._on_pull_failed, str(exc))
                return
            except Exception as exc:  # noqa: BLE001 — never leave it busy for good
                wx.CallAfter(self._on_pull_failed, f"{type(exc).__name__}: {exc}")
                return
            wx.CallAfter(self._on_pull_created, key, r, ComparePull(number, title, url))

        threading.Thread(target=worker, daemon=True).start()

    def _on_pull_failed(self, err: str) -> None:
        self._pull_busy = False
        # What was typed is kept: P brings it back.
        self._tell(f"Couldn't create the pull request. {err}")

    def _on_pull_unreadable(self, key: tuple) -> None:
        self._pull_busy = False
        self._pull_drafts.pop(key, None)
        self._tell("The pull request was created, but GitHub didn't say its number. "
                   "Reading the comparison again will find it.")

    def _on_pull_created(self, key: tuple, r: CompareResult, pull: ComparePull) -> None:
        self._pull_busy = False
        self._pull_drafts.pop(key, None)
        r.pull = pull
        if self._comparison() is r:
            self._set_compare_status()
        self._tell(f"Created pull request #{pull.number} from {r.head} into {r.base}.")

    def _open_comparison_pull(self, r: CompareResult) -> None:
        """The comparison's pull request in Issues & PRs, with Backspace back
        here. Not on a fork, whose Issues view shows its upstream's."""
        repo, number = self.repo, r.pull.number
        self._tell(f"Opening #{number}…")

        def worker() -> None:
            wx.CallAfter(self._on_comparison_pull_checked, r, repo, number, parent_repo(repo))

        threading.Thread(target=worker, daemon=True).start()

    def _on_comparison_pull_checked(self, r: CompareResult, repo: str, number: int,
                                    parent: str | None) -> None:
        if self._comparison() is not r or self.repo != repo:
            return  # moved on while GitHub was asked
        if parent:
            self._tell(fork_said(number, repo, parent))
            return
        snap = {"files_of": r, "files_back": self._files_back,
                "compare_list": self._compare_list, "filter_text": self.filter_text}
        item = self._focused_item()
        view, items, limit = self.view_mode, list(self.git_items), self.current_limit
        self._open_repo_from_list(repo, item)
        # The list to come back to is a comparison, with more to it than a row.
        self._return_to = (view, items, snap, item, limit)
        self._set_pending_target(VIEW_ISSUES, "item", str(number))
        self._speak_landing = True

    # ── Branch counts ───────────────────────────────────────────────────

    def _on_branch_counts(self, token: int, branches: list, default: str, counts: dict) -> None:
        """Counts that came after the list. Still set if you have moved on:
        Backspace may bring these rows back."""
        apply_branch_counts(branches, default, counts)
        if not counts or not self._fetch_is_current(token) or self.view_mode != VIEW_BRANCHES:
            return
        for row, shown in enumerate(self._shown):
            self._redraw_row(row, shown)
        row = self.list_ctrl.GetFirstSelected()
        if row >= 0 and self._current_focus() is not self.details_text:
            self._show_details(row)

    def _show_text_dialog(self, title: str, text: str, start_line: int = 0) -> None:
        """Show read-only, focusable, scrollable text in a modal dialog.

        Used for content a screen reader needs to navigate line by line
        (e.g. a branch comparison). The text control receives focus so the
        user lands directly on the content.
        """
        dlg = wx.Dialog(
            self, title=title,
            style=wx.DEFAULT_DIALOG_STYLE | wx.RESIZE_BORDER,
            size=(680, 500),
        )
        sizer = wx.BoxSizer(wx.VERTICAL)
        txt = wx.TextCtrl(
            dlg, value=text,
            style=wx.TE_MULTILINE | wx.TE_READONLY | wx.TE_RICH2,
        )
        _name(txt, title)
        sizer.Add(txt, 1, wx.EXPAND | wx.ALL, 8)
        btn_sizer = dlg.CreateButtonSizer(wx.OK)
        if btn_sizer:
            sizer.Add(btn_sizer, 0, wx.EXPAND | wx.ALL, 8)
        dlg.SetSizer(sizer)
        wx.CallAfter(txt.SetFocus)
        # After focus, or some platforms put the caret back at the start. By
        # line, which the control converts in its own units.
        def place() -> None:
            pos = txt.XYToPosition(0, start_line) if start_line else 0
            pos = max(pos, 0)
            txt.SetInsertionPoint(pos)
            txt.ShowPosition(pos)
        wx.CallAfter(place)
        dlg.ShowModal()
        dlg.Destroy()

    def on_quit(self, event: wx.CommandEvent) -> None:
        # A downloaded update is left staged: updater.bootstrap() applies it on
        # the next launch, before any window appears. Applying here instead
        # would mean racing our own shutdown for a lock on the install dir.
        settings.flush()  # a choice a busy file kept from being written
        bugreport.end_run()  # a clean quit: nothing to offer next time
        self.Destroy()

    # ── View menu actions ───────────────────────────────────────────────

    def on_quick_mode(self, event: wx.CommandEvent) -> None:
        self.list_mode = "quick"
        settings.save_list_mode(self.list_mode)
        self._update_menu_checks()
        self._update_mode_status()
        self._announce("Quick mode: compact display")
        if self.items or self.git_items:
            self._refresh_list_display(focus=self._focused_item())

    def on_full_mode(self, event: wx.CommandEvent) -> None:
        self.list_mode = "full"
        settings.save_list_mode(self.list_mode)
        self._update_menu_checks()
        self._update_mode_status()
        self._announce("Full mode: field names included for screen reader")
        if self.items or self.git_items:
            self._refresh_list_display(focus=self._focused_item())

    def on_sort_selected(self, event: wx.CommandEvent) -> None:
        if self.view_mode in ACROSS_VIEWS:
            self.sort_order = self._sort_menu_items.get(event.GetId(), SORT_ORDERS[0])
            self._update_menu_checks()
            self._reorder_across()
            return
        if self.view_mode == VIEW_MY_WORK:
            self._update_menu_checks()
            self._announce("My Work is grouped by why it needs you, so it isn't sorted.")
            return
        if self.view_mode in SEARCH_VIEWS:
            self._update_menu_checks()
            self._announce("Search results are in GitHub's order, best match first. To sort, "
                           "add a qualifier such as sort:updated-desc to the search.")
            return
        if self.view_mode == VIEW_SECURITY:
            self._update_menu_checks()
            self._tell("Security alerts are listed most severe first, then newest, "
                       "so they aren't sorted.")
            return
        if self.view_mode == VIEW_DISCUSSIONS:
            self._update_menu_checks()
            self._tell("Discussions are listed most recently active first, "
                       "so they aren't sorted.")
            return
        if self.view_mode == VIEW_MILESTONES:
            self._update_menu_checks()
            self._tell("Milestones are listed in GitHub's order, nearest due date "
                       "first, so they aren't sorted.")
            return
        if self.view_mode == VIEW_INSIGHTS:
            self._update_menu_checks()
            self._tell("Insights are listed by section, most first within each, "
                       "so they aren't sorted.")
            return
        self.sort_order = self._sort_menu_items.get(event.GetId(), SORT_ORDERS[0])
        self._update_menu_checks()
        back = self._files_back if self.view_mode in (VIEW_FILES, VIEW_COMPARE) else None
        if back and back["view"] == VIEW_ISSUES and back["items"]:
            back["items"] = sort_items(back["items"], self.sort_order)
        if self.items:
            self.items = sort_items(self.items, self.sort_order)
            self._refresh_list_display()

    def on_choose_columns(self, event: wx.CommandEvent) -> None:
        """View ▸ Columns: every list's columns, their order, and
        whether their names are read, in one dialog (ColumnsDialog)."""
        current = _view_columns(self.view_mode)
        sets = COLUMN_SETS
        layouts = {cs.id: settings.load_columns(cs) for cs in sets}
        layouts[current.id] = list(self.columns)
        # The selected row, or the first, for the preview.
        item = self._focused_item() or self._row_item(0)
        sample = _row_values(item, current.ids) if item is not None else None
        dlg = ColumnsDialog(self, sets, current.id, layouts, self.list_mode == "full", sample,
                            say=self._tell)
        try:
            if dlg.ShowModal() != wx.ID_OK:
                return
            changed, speak = dlg.layouts(), dlg.speak_labels()
        finally:
            dlg.Destroy()
        self._apply_column_choices(changed, speak)

    def _apply_column_choices(self, changed: dict[str, list[str]], speak: bool) -> None:
        sets = {cs.id: cs for cs in COLUMN_SETS}
        # Before the columns are rebuilt, which empties the list.
        item = self._focused_item()
        for set_id, cols in changed.items():
            settings.save_columns(sets[set_id], cols)
        mode = "full" if speak else "quick"
        redraw = mode != self.list_mode
        if redraw:
            self.list_mode = mode
            settings.save_list_mode(mode)
            self._update_mode_status()
        current = _view_columns(self.view_mode)
        if current.id in changed:
            self.columns = list(changed[current.id])
            self._rebuild_columns()
            redraw = True
        self._update_menu_checks()
        if redraw and (self.items or self.git_items or self.view_mode == VIEW_FAVORITES):
            self._refresh_list_display(focus=item)
        if changed:
            self._announce("Columns saved.")
        elif redraw:
            self._announce("Column names on." if speak else "Column names off.")
        else:
            self._announce("No changes to the columns.")

    def on_state_open(self, event: wx.CommandEvent) -> None:
        self.state_filter = "open"
        self._update_menu_checks()
        self._reload_after_filter()

    def on_state_closed(self, event: wx.CommandEvent) -> None:
        self.state_filter = "closed"
        self._update_menu_checks()
        self._reload_after_filter()

    def on_state_all(self, event: wx.CommandEvent) -> None:
        self.state_filter = "all"
        self._update_menu_checks()
        self._reload_after_filter()

    def on_tab_issues(self, event: wx.CommandEvent) -> None:
        self.tab_filter = "issues"
        self._update_menu_checks()
        self._reload_after_filter()

    def on_tab_prs(self, event: wx.CommandEvent) -> None:
        self.tab_filter = "prs"
        self._update_menu_checks()
        self._reload_after_filter()

    def on_tab_both(self, event: wx.CommandEvent) -> None:
        self.tab_filter = "both"
        self._update_menu_checks()
        self._reload_after_filter()

    # View ▸ Filter: people and milestone (#122)

    def _set_item_filter(self, new: "ItemFilter") -> None:
        self.item_filter = new
        self._update_menu_checks()
        if self.view_mode not in (VIEW_ISSUES, VIEW_ACROSS_ISSUES):
            desc = new.describe()
            self._tell(f"Issues & PRs will be filtered: {desc}." if desc
                       else "Issues & PRs will not be filtered.")
            return
        self._reload_after_filter()

    def _filter_mine(self) -> None:
        """Assigned to Me: on, or off if it is on."""
        f = self.item_filter
        mine = f.assignee != "@me"
        self._set_item_filter(dataclass_replace(f, assignee="@me" if mine else "",
                                                no_assignee=f.no_assignee and not mine))

    def _filter_my_own(self) -> None:
        """Opened by Me: on, or off if it is on."""
        f = self.item_filter
        self._set_item_filter(dataclass_replace(f, author="" if f.author == "@me" else "@me"))

    def _filter_toggle(self, name: str) -> None:
        """No Assignee or No Milestone, on or off."""
        f = self.item_filter
        on = not getattr(f, name)
        changes = {name: on}
        if name == "no_assignee" and on:
            changes["assignee"] = ""  # nothing is both
        self._set_item_filter(dataclass_replace(f, **changes))

    _FILTER_PROMPTS = {
        "assignee": ("Assigned To", "Show issues and pull requests assigned to "
                     "(a GitHub login; leave it empty for anyone):"),
        "author": ("Opened By", "Show issues and pull requests opened by "
                   "(a GitHub login; leave it empty for anyone):"),
    }

    def _filter_ask(self, name: str) -> None:
        """Assigned To… or Opened By…: a login, or empty for anyone."""
        title, prompt = self._FILTER_PROMPTS[name]
        now = getattr(self.item_filter, name)
        dlg = wx.TextEntryDialog(self, prompt, title, "" if now == "@me" else now)
        try:
            if dlg.ShowModal() != wx.ID_OK:
                self._update_menu_checks()  # a check item flips itself when chosen
                return
            login = dlg.GetValue().strip().lstrip("@").strip()
        finally:
            dlg.Destroy()
        if login.lower() == "me":
            login = "@me"
        changes = {name: login}
        if name == "assignee" and login:
            changes["no_assignee"] = False  # nothing is both
        self._set_item_filter(dataclass_replace(self.item_filter, **changes))

    def _filter_clear(self) -> None:
        self._set_item_filter(ItemFilter())

    def _reload_after_filter(self) -> None:
        """After View ▸ State or Filter: the list again, with it. In Changed
        Files, the issues and pull requests are read again on the way back
        instead, rather than the files now."""
        if self.view_mode in (VIEW_FILES, VIEW_COMPARE):
            back = self._files_back
            if back and back["view"] == VIEW_ISSUES:
                back["items"] = None
            self._tell("Issues & PRs will show this when you go back to them.")
            return
        if self.repo or self.view_mode in ACROSS_VIEWS:
            self.current_limit = self.page_size
            self._load_items()

    # ── View mode switching (Show submenu) ──────────────────────────────

    def on_view_issues(self, event: wx.CommandEvent) -> None:
        # Asking for Issues & PRs by name means all of them: drop any label
        # drill-down, including when that leaves the view mode unchanged.
        if self.view_mode == VIEW_ISSUES:
            if self.label_filter or self.milestone_filter is not None:
                self.label_filter = ""
                self.milestone_filter = None
                self.current_limit = self.page_size
                self._load_items()
                self._announce("Showing all issues and PRs")
            return
        self.label_filter = ""
        self.milestone_filter = None
        self._switch_view(VIEW_ISSUES)

    def on_view_branches(self, event: wx.CommandEvent) -> None:
        self._switch_view(VIEW_BRANCHES)

    def on_view_commits(self, event: wx.CommandEvent) -> None:
        self._switch_view(VIEW_COMMITS)

    def on_view_tags(self, event: wx.CommandEvent) -> None:
        self._switch_view(VIEW_TAGS)

    def on_view_releases(self, event: wx.CommandEvent) -> None:
        self._switch_view(VIEW_RELEASES)

    def on_view_workflows(self, event: wx.CommandEvent) -> None:
        self._switch_view(VIEW_WORKFLOWS)

    def on_view_workflow(self, event: wx.CommandEvent) -> None:
        self._switch_view(VIEW_WORKFLOW)

    def on_view_labels(self, event: wx.CommandEvent) -> None:
        self._switch_view(VIEW_LABELS)

    def on_view_favorites(self, event: wx.CommandEvent) -> None:
        self._select_favorites()

    def on_view_pages(self, event: wx.CommandEvent) -> None:
        self._switch_view(VIEW_PAGES)

    def on_view_security(self, event: wx.CommandEvent) -> None:
        self._switch_view(VIEW_SECURITY)

    def on_view_discussions(self, event: wx.CommandEvent) -> None:
        self._switch_view(VIEW_DISCUSSIONS)

    def on_view_milestones(self, event: wx.CommandEvent) -> None:
        self._switch_view(VIEW_MILESTONES)

    def on_view_activity(self, event: wx.CommandEvent) -> None:
        self._select_category(VIEW_ACTIVITY)

    def on_view_notifications(self, event: wx.CommandEvent) -> None:
        self._select_category(VIEW_NOTIFICATIONS)

    def on_view_starred(self, event: wx.CommandEvent) -> None:
        self._select_category(VIEW_STARRED)

    def on_view_watched(self, event: wx.CommandEvent) -> None:
        self._select_category(VIEW_WATCHED)

    def on_view_shared(self, event: wx.CommandEvent) -> None:
        self._select_category(VIEW_SHARED)

    def on_view_orgs(self, event: wx.CommandEvent) -> None:
        self._select_category(VIEW_ORGS)

    # ── List display refresh ───────────────────────────────────────────

    def _refresh_list_display(self, focus=None) -> None:
        """Re-populate the list from current data without re-fetching.

        ``focus`` is the item to land on, so a change to how rows read (the
        columns, Quick or Full mode) leaves you where you were; the first
        row otherwise.
        """
        if self.view_mode == VIEW_FAVORITES:
            self._load_favorites_view(focus=focus)
            return
        items = self.items if self.view_mode in ITEM_VIEWS else self.git_items
        filtered = self._populate_filtered_list(items, use_favorite_prefix=True)
        if filtered:
            row = self._row_of(focus) if focus is not None else 0
            wx.CallLater(100, self._focus_list, max(row, 0))

    # ── Actions ─────────────────────────────────────────────────────────

    def _do_close(self) -> None:
        item = self._focused_item()
        if not item:
            return
        kind = "PR" if item.is_pr else "issue"
        confirm = wx.MessageBox(
            f"Close {kind} #{item.number}?\n\n{item.title}",
            "Confirm Close",
            wx.YES_NO | wx.ICON_QUESTION,
            self,
        )
        if confirm != wx.YES:
            return
        self._announce(f"Closing #{item.number}…")

        def worker() -> None:
            try:
                close_item(item, self.repo)
                wx.CallAfter(self._on_action_done, f"Closed #{item.number}")
            except GhError as exc:
                wx.CallAfter(self._on_action_error, f"Error closing #{item.number}: {exc}")

        threading.Thread(target=worker, daemon=True).start()

    def _do_reopen(self) -> None:
        item = self._focused_item()
        if not item:
            return
        kind = "PR" if item.is_pr else "issue"
        confirm = wx.MessageBox(
            f"Reopen {kind} #{item.number}?\n\n{item.title}",
            "Confirm Reopen",
            wx.YES_NO | wx.ICON_QUESTION,
            self,
        )
        if confirm != wx.YES:
            return
        self._announce(f"Reopening #{item.number}…")

        def worker() -> None:
            try:
                reopen_item(item, self.repo)
                wx.CallAfter(self._on_action_done, f"Reopened #{item.number}")
            except GhError as exc:
                wx.CallAfter(self._on_action_error, f"Error reopening #{item.number}: {exc}")

        threading.Thread(target=worker, daemon=True).start()

    # ── Categories mode: one kind of thing across repositories (#130) ──────
    #
    # View ▸ Navigate By switches the left-hand list between repositories and
    # categories. A category lists its kind from the repositories chosen with
    # Choose Repositories (settings "across_repos"), read side by side by
    # across.fetch, newest first or grouped by repository. Enter opens a row
    # in its own repository's view, on it, with Backspace back here.

    def _nav_title(self) -> str:
        """The left-hand list's name: what it shows now."""
        mode = getattr(self, "_nav_mode", settings.NAV_REPOSITORIES)
        return "Categories" if mode == settings.NAV_CATEGORIES else "Repositories"

    def _fill_categories(self) -> None:
        """The left-hand list in Categories mode: Choose Repositories, then
        each category, in the order Ctrl+1 to Ctrl+8 pick them."""
        old = self.repo_list.GetSelection()
        previous = self.repo_list.GetClientData(old) if old != wx.NOT_FOUND else None
        with _quiet_listbox(self.repo_list):
            self.repo_list.Clear()
            n = len(settings.load_across_repos())
            chosen = f" ({n} chosen)" if n else " (none chosen yet)"
            self.repo_list.Append(f"Choose Repositories…{chosen}", clientData=CHOOSE_REPOS_ENTRY)
            for kind, label, *_ in across.CATEGORIES:
                self.repo_list.Append(label, clientData=ACROSS_ENTRY_PREFIX + kind)
            self._restore_repo_selection(previous)
            if self.repo_list.GetSelection() == wx.NOT_FOUND:
                self.repo_list.SetSelection(0)  # never a list with nothing selected
        if not self._repos_loaded_once or self._current_focus() is self.repo_list:
            self.repo_list.SetFocus()
        self._repos_loaded_once = True

    def _set_nav_mode(self, mode: str) -> None:
        """View ▸ Navigate By: Repositories (Ctrl+Shift+1) or Categories
        (Ctrl+Shift+2). Remembered; says which it is now."""
        changed = mode != self._nav_mode
        self._nav_mode = mode
        settings.save_nav_mode(mode)
        self._update_menu_checks()
        title = self._nav_title()
        if changed:
            self._apply_nav_keys()
            self._repo_list_title.SetLabel(title)
            speech.set_label(self.repo_list, title)
            self._on_repos_loaded(self._all_repos)
        self.repo_list.SetFocus()
        n = self.repo_list.GetCount()
        self._tell(f"{title}, {n} {'entry' if n == 1 else 'entries'}.")

    def _select_across(self, kind: str) -> None:
        """A category: its list from the chosen repositories. With none
        chosen yet, Choose Repositories first, then the list."""
        if not settings.load_across_repos():
            self._choose_across_repos(then=kind)
            return
        view = ACROSS_VIEW_OF[kind]
        self.current_limit = self.page_size
        if self.view_mode != view:
            self._switch_view(view)
        else:
            self._load_items()

    def _across_shortcut(self, n: int) -> bool:
        """View ▸ Categories: the nth category (Ctrl+n in Categories mode,
        where those keys are on these items; see _apply_nav_keys)."""
        kind = across.KINDS[n - 1]
        for i in range(self.repo_list.GetCount()):
            if self.repo_list.GetClientData(i) == ACROSS_ENTRY_PREFIX + kind:
                self.repo_list.SetSelection(i)
        self._select_across(kind)
        return True

    # The View Mode items that give Ctrl+1 to Ctrl+8 to the categories in
    # Categories mode, with their names.
    _VIEW_KEYED = (("ISSUES", "Issues & PRs"), ("BRANCHES", "Branches"),
                   ("COMMITS", "Commits"), ("TAGS", "Tags"), ("RELEASES", "Releases"),
                   ("WORKFLOWS", "Workflows"), ("WORKFLOW", "Workflow Runs"),
                   ("LABELS", "Labels"))

    def _apply_nav_keys(self) -> None:
        """Ctrl+1 to Ctrl+8 belong to the View Mode items in Repositories mode
        and to the Categories items in Categories mode. Moved by relabelling,
        so each menu item shows its key only when the key does what it says."""
        menu_bar = self.GetMenuBar()
        if menu_bar is None:
            return
        cats = getattr(self, "_nav_mode", settings.NAV_REPOSITORIES) == settings.NAV_CATEGORIES
        for n, (name, label) in enumerate(GhViewerFrame._VIEW_KEYED, start=1):
            view_id = globals()[f"ID_VIEW_{name}"]
            kind_label = across.CATEGORIES[n - 1][1]
            menu_bar.SetLabel(view_id, label if cats else f"{label}\tCtrl+{n}")
            menu_bar.SetLabel(ID_ACROSS_KINDS[n - 1],
                              f"{kind_label}\tCtrl+{n}" if cats else kind_label)

    def _choose_across_repos(self, then: str = "") -> None:
        """Choose Repositories: which repositories Categories mode reads.
        The repositories are gathered off the UI thread (an organization's
        are asked for); ``then`` is a category to open once chosen."""
        self._tell("Getting your repositories…", announce.STATUS)
        pinned = list(self._pinned_repos)
        own = [r.get("nameWithOwner", "") for r in self._all_repos]
        orgs = [o.login for o in getattr(self, "_orgs", [])]
        hidden = {h.lower() for h in self._hidden_repos}
        known = bool(own) or getattr(self, "_repos_known", False)

        def worker() -> None:
            names, org_logins = list(pinned), list(orgs)
            try:
                if not known:  # not loaded yet (Categories mode at startup)
                    listing = list_repos(limit=100)
                    names += [r.get("nameWithOwner", "") for r in listing.repos]
                    org_logins = [o.login for o in listing.orgs]
                else:
                    names += own
                for login in org_logins:
                    try:
                        names += [r.name for r in fetch_org_repos(login)]
                    except GhError:
                        pass  # an organization that can't be listed: the rest still can
            except Exception as exc:  # noqa: BLE001 - the box opens anyway, with what there is
                wx.CallAfter(self._tell, f"Couldn't get all your repositories: {exc}")
            names = [n for n in names if n and n.lower() not in hidden]
            wx.CallAfter(self._ask_across_repos, names, then)

        threading.Thread(target=worker, daemon=True).start()

    @staticmethod
    def across_repo_name(typed: str) -> str:
        """OWNER/NAME from what was typed: itself, or a github.com address."""
        typed = typed.strip().strip("/")
        if typed.lower().startswith(("http://", "https://", "github.com/")):
            target = parse_github_url(typed if "://" in typed else "https://" + typed)
            return target.repo if target and target.repo else ""
        parts = typed.split("/")
        return typed if len(parts) == 2 and all(parts) and " " not in typed else ""

    def _ask_across_repos(self, names: list[str], then: str) -> None:
        seen, options = set(), []
        for name in sorted((n for n in names if n), key=str.lower):
            if name.lower() not in seen:
                seen.add(name.lower())
                options.append(name)
        # Chosen ones as the list spells them, so a different case isn't a second row.
        spelled = {o.lower(): o for o in options}
        chosen = [spelled.get(c.lower(), c) for c in settings.load_across_repos()]
        model = Checklist(options, chosen)
        picked, bad = [], []

        def keep_chosen() -> None:
            """Saved, and the left-hand list's count changed, before the box
            closes; changed after it, that row was read again."""
            for name in model.chosen():
                repo = self.across_repo_name(name)
                (picked if repo else bad).append(repo or name)
            settings.save_across_repos(picked)
            if self._nav_mode == settings.NAV_CATEGORIES:
                self._fill_categories()

        dlg = ChecklistDialog(
            self, "Choose Repositories", "Repositories that Categories mode reads", model,
            say=self._say_always, before_close=keep_chosen,
            say_later=lambda msg: self._tell_after_box(msg, force=True),
            new_label="&Add Repository…",
            new_prompt="Repository to add, as OWNER/NAME or its address:",
            note="" if options else "No repositories were found to offer; Add Repository adds one.")
        try:
            saved = dlg.ShowModal() == wx.ID_OK
        finally:
            dlg.Destroy()
        if not saved:
            self._tell_after_box("Repositories unchanged.")
            return
        said = f"{len(picked)} {'repository' if len(picked) == 1 else 'repositories'} chosen."
        if bad:
            said += f" Not repository names, so left out: {', '.join(bad)}."
        self._tell_after_box(said)
        if then and picked:
            self._select_across(then)
        elif self.view_mode in ACROSS_VIEWS and picked:
            self._load_items()

    def _across_progress(self, token: int, kind: str, done: int, total: int) -> None:
        if self._fetch_is_current(token) and done < total:
            self._announce(f"Reading {across.LABELS[kind].lower()}: {done} of {total} "
                           "repositories…")

    def _across_ordered(self, result) -> list:
        """The rows in View ▸ Sort Order's order, grouped by repository when
        that is checked. Number, Created and Updated all mean by date here."""
        order = self.sort_order or ""
        return across.order(result.rows, result.repos,
                            newest="oldest" not in order, by_name=order.startswith("Title"),
                            grouped=settings.load_flag("group_by_repo", False),
                            descending="Z-A" in order)

    def _on_across_loaded(self, token: int, result, focus=0) -> None:
        """A category's list has come in, or is shown again (Backspace)."""
        if not self._fetch_is_current(token):
            return
        self._across_result = result
        rows = self._across_ordered(result)
        if self.view_mode == VIEW_ACROSS_ISSUES:
            self.items, self.git_items = rows, []
        else:
            self.git_items, self.items = rows, []
        filtered = self._populate_filtered_list(rows, use_favorite_prefix=True)
        message = across.status(result, len(rows))
        if result.notes:
            message += " " + " ".join(f"{repo}: {why}." for repo, why in result.notes.items())
        if result.kind == "releases" and settings.load_flag("latest_release_only", True):
            message += " Latest release of each."
        if settings.load_flag("group_by_repo", False):
            message += " Grouped by repository."
        edits = ("I=milestone  L=labels  A=assignees  P=projects  E=edit  "
                 if self.view_mode == VIEW_ACROSS_ISSUES else "")
        self._set_view_status(message, keys_hint(
            "Enter=open in its repository", "]=next repository  [=previous repository",
            edits + "G=go to repository  F=favorite  R=refresh  Ctrl+F=filter"))
        self._update_title()
        if isinstance(focus, str):  # an address: the row showing it now
            row = next((i for i, it in enumerate(filtered) if getattr(it, "url", "") == focus), 0)
        else:
            row = focus if isinstance(focus, int) else max(self._row_of(focus), 0)
        if filtered:
            wx.CallLater(100, self._focus_list, row)
            if result.failed:
                # Said behind the row, so a repository that couldn't be read
                # is never only on the status bar.
                wx.CallLater(700, announce.announce, across.failed_text(result),
                             announce.STATUS, False, True)
        else:
            self.details_text.SetValue(message)
            announce.announce(message, announce.STATUS)

    def _across_matches(self, view: str) -> bool:
        """Whether the last Categories mode result is ``view``'s kind."""
        result = getattr(self, "_across_result", None)
        return result is not None and ACROSS_KIND_OF.get(view) == result.kind

    def _reorder_across(self) -> None:
        """Sort Order or Group by Repository changed: the list again, in the
        new order, on the row you were on."""
        if not self._across_matches(self.view_mode):
            return
        here = self._focused_item()
        self._on_across_loaded(self._fetch_token, self._across_result, here or 0)
        self._tell("Grouped by repository." if settings.load_flag("group_by_repo", False)
                   else f"{self.sort_order}.")

    def _toggle_across_flag(self, name: str) -> None:
        """View ▸ Latest Release Only, and Sort Order ▸ Group by Repository."""
        default = name == "latest_release_only"
        on = not settings.load_flag(name, default)
        settings.save_flag(name, on)
        self._update_menu_checks()
        if name == "group_by_repo":
            if self.view_mode in ACROSS_VIEWS:
                self._reorder_across()
            else:
                self._tell("Categories mode lists will be grouped by repository." if on
                           else "Categories mode lists won't be grouped.")
            return
        self._tell("Latest release of each repository only." if on else "Every release.")
        if self.view_mode == ACROSS_VIEW_OF["releases"]:
            self._load_items()

    def _show_across_details(self, row) -> None:
        """A row of Categories mode: its repository, then its own details."""
        if not isinstance(row, across.Row):
            self.details_text.Clear()
            return
        inner = row.item
        if isinstance(inner, Milestone):
            body = milestoneview.milestone_details(inner)
        elif isinstance(inner, Discussion):
            body = discussionview.discussion_details(inner)[0]
        elif isinstance(inner, SecurityAlert):
            body = alertview.alert_details(inner)
        else:
            body = "\n".join(GhViewerFrame._git_detail_lines(self, inner))
        self.details_text.SetValue(f"Repository: {row.repo}\n{body}")

    def _open_across_row(self, row) -> None:
        """Enter on a row: the item in its repository's own view, on it, with
        Backspace back to this list."""
        it = row.item
        target = None
        if isinstance(it, Release):
            target = GitHubTarget(row.repo, "release", it.tag)
        elif isinstance(it, WorkflowRun):
            target = GitHubTarget(row.repo, "run", str(it.run_id))
        elif isinstance(it, Commit):
            target = GitHubTarget(row.repo, "commit", it.sha)
        elif isinstance(it, Milestone):
            target = GitHubTarget(row.repo, "milestone", str(it.number))
        elif isinstance(it, Discussion):
            target = GitHubTarget(row.repo, "discussion", str(it.number))
        elif isinstance(it, (Tag, SecurityAlert)):
            view, kind, ref = ((VIEW_TAGS, "tag", it.name) if isinstance(it, Tag)
                               else (VIEW_SECURITY, "alert", it.url))
            self._open_repo_from_list(row.repo, row, view)
            self._set_pending_target(view, kind, ref)
            self._speak_landing = True
            return
        if target is None or not self._open_address_here(target, row):
            self._tell(NO_VIEW_SAID)

    def _across_jump(self, step: int) -> None:
        """] and [: the first row of the next or previous repository. From
        the details panel, it shows that row there and stays."""
        rows = self._shown
        if not rows:
            return
        here = max(self.list_ctrl.GetFirstSelected(), 0)
        there = across.next_repo(rows, here, step)
        if there < 0:
            self._tell("No more repositories after this one." if step > 0
                       else "No repositories before this one.")
            return
        repo = across.repo_of(rows[there])
        if self._current_focus() is self.details_text:
            self.list_ctrl.Select(here, on=False)
            self.list_ctrl.Select(there, on=True)
            self.list_ctrl.Focus(there)
            if hasattr(self.list_ctrl, "EnsureVisible"):
                self.list_ctrl.EnsureVisible(there)
            self._show_details(there)
            self.details_text.SetInsertionPoint(0)
            self._tell(f"{repo}: {self._row_said(there)}")
            return
        self._focus_list(there)
        # The screen reader reads the row it lands on; JAWS doesn't read a
        # move the app makes, so it is told (as in PR #107).
        if speech.jaws_running():
            self._tell(f"{repo}: {self._row_said(there)}")

    def _row_said(self, row: int) -> str:
        item = self._row_item(row)
        if item is None:
            return ""
        values = _row_values(item, self.columns)
        return ", ".join(v for c, v in values.items() if v and c != "repo")

    # ── GitHub permissions (#129) ─────────────────────────────────────────

    def _show_permissions(self) -> None:
        """Help ▸ GitHub Permissions. Which permissions gh has is asked off
        the UI thread; the box opens when the answer is in. Once at a time."""
        if getattr(self, "_permissions_busy", False):
            return
        self._permissions_busy = True
        self._tell("Checking gh's permissions…", announce.STATUS)

        def worker() -> None:
            state = permissions.fetch_state()
            wx.CallAfter(self._open_permissions, state)

        threading.Thread(target=worker, daemon=True).start()

    def _open_permissions(self, state) -> None:
        self._announce("")
        dlg = PermissionsDialog(self, state, say=self._tell, recheck=permissions.fetch_state)
        try:
            dlg.ShowModal()
        finally:
            dlg.Destroy()
            self._permissions_busy = False

    def _permission_needed(self, title: str, doing: str, exc) -> None:
        """A feature met a permission gh lacks: say which, and offer to copy
        the command that adds it, or to see them all (Help ▸ GitHub
        Permissions) so the rest needn't be met one box at a time. Where
        GitHub's answer may not be the permission (a 404 on following
        someone), what it said is shown instead of claiming it is."""
        stock = str(gh_data.MissingScope(exc.scope))
        detail = str(exc) if str(exc) != stock else ""
        token_var = permissions.env_token()
        self._announce(f"{doing}: it needs gh's \"{exc.scope}\" permission.")
        text = permissions.needed_text(doing, exc.scope, detail, token_var)
        if token_var:
            # No command can help: the token's permissions are set on GitHub.
            dlg = wx.MessageDialog(self, text, title, wx.YES_NO | wx.ICON_INFORMATION)
            dlg.SetYesNoLabels(PERMISSION_ALL, PERMISSION_CLOSE)
            yes, copy = wx.ID_YES, None
        else:
            dlg = wx.MessageDialog(self, text, title, wx.YES_NO | wx.CANCEL | wx.ICON_INFORMATION)
            dlg.SetYesNoCancelLabels(PERMISSION_COPY, PERMISSION_ALL, PERMISSION_CLOSE)
            yes, copy = wx.ID_NO, wx.ID_YES
        try:
            answer = dlg.ShowModal()
        finally:
            dlg.Destroy()
        if copy is not None and answer == copy:
            self._tell_after_box("Command copied." if copy_text(permissions.command([exc.scope]))
                                 else "Couldn't copy to the clipboard.")
        elif answer == yes:
            self._show_permissions()

    # ── Changing an issue or pull request (#120, #122) ───────────────────
    #
    # Milestone, labels, assignees, projects, title and description share one
    # shape: what can be chosen is fetched off the UI thread from the
    # repository the item is in (resolved once, upstream for a fork, so the
    # choices and the change go to the same place), a box asks, the change is
    # sent off the UI thread, and the row and details panel change in place.
    # One at a time: a second box over the first would decide from what the
    # item was before the first one changed it.

    NO_MILESTONE = "No milestone"

    def _start_item_edit(self, what: str, load, then, needs_access: str = "") -> None:
        """``what``: "milestones", said as "Getting the milestones for #5…".
        ``load(item, repo)`` runs off the UI thread; ``then(item, repo, data)``
        on it, with the box. ``load`` None: nothing to fetch.

        ``needs_access`` ("the milestone"): the change is one GitHub drops without an error
        when you can't triage the repository (milestone, labels, assignees),
        so that is asked first, and said in a box instead of a box of
        choices that would come to nothing."""
        item = self._focused_item()
        if self.view_mode not in ITEM_VIEWS or not isinstance(item, Item):
            self._tell("Select an issue or pull request first.")
            return
        if getattr(self, "_item_edit_busy", False):
            self._tell("Still saving the last change.")
            return
        repo = item.repo or self.repo
        if not repo:
            self._tell("Select a repository first.")
            return
        self._item_edit_busy = True
        self._item_edit_view = self.view_mode
        self._announce(f"Getting the {what} for #{item.number}…" if load
                       else f"Opening #{item.number}…")

        def worker() -> None:
            try:
                # An item from My Work or a search knows the very repository
                # it is in. Only Issues & PRs, which lists a fork's upstream
                # issues, needs the fork swapped for its upstream.
                where = item.repo or resolve_issue_repo(repo) or repo
                if needs_access and not can_change_items(where):
                    wx.CallAfter(self._nothing_to_choose, "Can't Change It",
                                 f"You can't change {needs_access} of #{item.number}: "
                                 f"that needs write or triage access to {where}.")
                    return
                data = load(item, where) if load else None
            except Exception as exc:  # noqa: BLE001 - any failure must free the next change
                wx.CallAfter(self._item_edit_failed, f"Couldn't get the {what} of {repo}", exc)
                return
            wx.CallAfter(self._item_edit_ask, then, item, where, data)

        threading.Thread(target=worker, daemon=True).start()

    def _item_edit_ask(self, then, item: Item, repo: str, data) -> None:
        """``then``, the box, on the UI thread. Dropped, freeing the next
        change, if the list it was started from is no longer showing; an
        unexpected error is said rather than leaving every later change
        refused."""
        if self.view_mode != getattr(self, "_item_edit_view", self.view_mode):
            self._item_edit_busy = False
            return
        try:
            then(item, repo, data)
        except Exception as exc:  # noqa: BLE001
            self._item_edit_failed(f"Couldn't change #{item.number}", exc)

    def _item_edit_done(self, msg: str) -> None:
        self._item_edit_busy = False
        self._tell_after_box(msg)

    # How long after a box closes its result is said. In an NVDA run a result
    # said as the box closed ("Milestone unchanged.") was lost: the screen
    # reader reads the row again as focus comes back, and that cancelled it.
    # This was the silence on TheIdeaPlace/AIChat#575.
    AFTER_BOX_MS = 300

    def _tell_after_box(self, msg: str, force: bool = False) -> None:
        """The status bar now; said a moment later, behind the row the
        screen reader reads as focus returns rather than over it."""
        self._announce(msg)
        wx.CallLater(self.AFTER_BOX_MS, announce.announce, msg, announce.RESULT, force, True)

    def _item_edit_failed(self, msg: str, exc: Exception) -> None:
        """In a box as well as the status bar: it answers a key pressed or a
        box closed a moment ago, and a passing announcement is easily talked
        over by the screen reader reading the list again."""
        self._item_edit_busy = False
        if isinstance(exc, MissingScope):
            self._permission_needed("Permission Needed", msg, exc)
            return
        detail = str(exc) if isinstance(exc, GhError) else f"{type(exc).__name__}: {exc}"
        self._announce(f"{msg}: {detail}")
        wx.MessageBox(f"{msg}.\n\n{detail}", "Couldn't Do It",
                      wx.OK | wx.ICON_WARNING, self)

    def _save_item_edit(self, item: Item, call, update, said: str | None) -> None:
        """Run ``call`` off the UI thread; then ``update(item)``, show the
        change where the item is and say ``said``, or, with ``said`` None,
        what ``call`` returned (when only the change itself knows)."""
        self._announce(f"Saving #{item.number}…")

        def worker() -> None:
            try:
                result = call()
            except Exception as exc:  # noqa: BLE001 - any failure must free the next change
                wx.CallAfter(self._item_edit_failed, f"Couldn't change #{item.number}", exc)
                return
            wx.CallAfter(self._item_edited, item, update, said if said is not None else result)

        threading.Thread(target=worker, daemon=True).start()

    def _item_edited(self, item: Item, update, said: str) -> None:
        """Show the change where the item is, without reloading the list,
        so the place in it is kept; in the details panel, the caret stays on
        what was being read. The list may have been reloaded meanwhile, so
        the row is found by its number, and the copy in it changed too."""
        try:
            update(item)
            row = -1
            if self.view_mode in ITEM_VIEWS:
                row = next((i for i, it in enumerate(self._shown)
                            if isinstance(it, Item) and it.number == item.number
                            and it.repo == item.repo), -1)
            if row >= 0:
                shown = self._shown[row]
                if shown is not item:
                    update(shown)
                self._redraw_row(row, shown)
                if row == self.list_ctrl.GetFirstSelected():
                    self._refresh_details_keeping_caret(row)
        finally:
            # Saved on GitHub whatever happened to the row here.
            self._item_edit_done(said)

    def _refresh_details_keeping_caret(self, row: int) -> None:
        """Show ``row`` in the details panel again. When the panel has focus,
        the caret stays on the same text, moved past a line added or removed
        above it."""
        if self._current_focus() is not self.details_text:
            self._show_details(row)
            return
        old = self.details_text.GetValue()
        caret = _text_index(old, self.details_text.GetInsertionPoint())
        self._show_details(row)
        new = self.details_text.GetValue()
        self.details_text.SetInsertionPoint(_ctrl_pos(new, moved_caret(old, new, caret)))

    def _ask_checklist(self, title: str, prompt: str, model: Checklist,
                       new_label: str = "", new_prompt: str = "", note: str = "",
                       same_as=None) -> bool:
        """The checklist box; True if saved with something changed. Says
        "unchanged" otherwise, and lets the next change start. ``note``: why
        the list is empty. ``same_as(typed)``: the rows a typed new name
        means already."""
        dlg = ChecklistDialog(self, title, prompt, model, say=self._say_always,
                              say_later=lambda msg: self._tell_after_box(msg, force=True),
                              new_label=new_label, new_prompt=new_prompt, note=note,
                              same_as=same_as)
        try:
            saved = dlg.ShowModal() == wx.ID_OK
        finally:
            dlg.Destroy()
        if not saved or not model.changed:
            self._item_edit_done(f"{title.replace('Set ', '')} unchanged.")
            return False
        return True

    # Milestone (#120)

    def _set_milestone_flow(self) -> None:
        """Actions ▸ Set Milestone (I): put the selected issue or pull
        request in one of its repository's open milestones, or take it out."""
        self._start_item_edit(
            "milestones",
            lambda item, where: fetch_milestones(where, "open", resolved=True),
            self._choose_milestone, needs_access="the milestone")

    @classmethod
    def milestone_choices(cls, current: str, milestones: list) -> tuple[list[str], int]:
        """What Set Milestone lists, and which is selected: "No milestone",
        then the open milestones with their due dates, with the one the item
        is in selected. A closed milestone it is still in is listed too, so
        the selection never claims it is in none."""
        labels = [cls.NO_MILESTONE]
        for m in milestones:
            due = f", due {m.due_on[:10]}" if m.due_on else ""
            labels.append(f"{m.title}{due}")
        titles = [m.title for m in milestones]
        selected = 0
        if current in titles:
            selected = titles.index(current) + 1
        elif current:
            labels.append(f"{current}, closed")
            selected = len(labels) - 1
        # Last, always: so a repository with no milestones yet still gets
        # somewhere, rather than a box with nothing to choose.
        labels.append(cls.NEW_MILESTONE)
        return labels, selected

    NEW_MILESTONE = "New milestone…"

    def _choose_milestone(self, item: Item, repo: str, milestones: list) -> None:
        labels, current = self.milestone_choices(item.milestone, milestones)
        prompt = f"Milestone for #{item.number} {item.title}:"
        if not milestones:
            prompt = f"{repo} has no open milestones.\n{prompt}"
        dlg = wx.SingleChoiceDialog(self, prompt, "Set Milestone", labels)
        dlg.SetSelection(current)
        try:
            if dlg.ShowModal() != wx.ID_OK:
                self._item_edit_done("Milestone unchanged.")
                return
            choice = dlg.GetSelection()
        finally:
            dlg.Destroy()
        if choice == len(labels) - 1:
            self._new_milestone(item, repo)
            return
        if choice == current:
            self._item_edit_done(f"#{item.number} is already in milestone {item.milestone}."
                                 if item.milestone
                                 else f"#{item.number} already has no milestone.")
            return
        # choice is 0 (none) or an open milestone: the closed one, if listed,
        # is the item's own, which is `current`.
        target = milestones[choice - 1] if choice else None
        self._save_item_edit(
            item, lambda: set_item_milestone(item, repo, target),
            lambda it: setattr(it, "milestone", target.title if target is not None else ""),
            f"#{item.number} is in milestone {target.title}." if target is not None
            else f"#{item.number} has no milestone.")

    def _new_milestone(self, item: Item, repo: str) -> None:
        """New milestone…: its title, then it is created in ``repo`` and the
        item put in it."""
        dlg = wx.TextEntryDialog(self, f"Title of the new milestone in {repo}:", "New Milestone")
        try:
            ok = dlg.ShowModal() == wx.ID_OK
            title = dlg.GetValue().strip()
        finally:
            dlg.Destroy()
        if not ok or not title:
            self._item_edit_done("Milestone unchanged.")
            return
        found: list = []

        def call() -> str:
            # GitHub keeps milestone titles unique, closed ones included: one
            # with this title is used rather than refused.
            existing = next((m for m in fetch_milestones(repo, "all", 500, resolved=True)
                             if m.title.lower() == title.lower()), None)
            milestone = existing or create_milestone(repo, title)
            found.append(milestone)
            set_item_milestone(item, repo, milestone)
            if existing is None:
                return f"Created milestone {milestone.title}. #{item.number} is in it."
            closed = ", which is closed" if existing.state == "closed" else ""
            return (f"{existing.title} already exists{closed}. "
                    f"#{item.number} is in milestone {existing.title}.")

        self._save_item_edit(item, call,
                             lambda it: setattr(it, "milestone", found[0].title), None)

    def _nothing_to_choose(self, title: str, msg: str) -> None:
        """Said in a box, not only announced: it answers the key pressed a
        moment ago, and a passing announcement is easily talked over by the
        screen reader reading the list again."""
        self._item_edit_busy = False
        self._announce(msg)
        wx.MessageBox(msg, title, wx.OK | wx.ICON_INFORMATION, self)

    # Labels (#122). The box starts from the item as it is on GitHub now,
    # and only what was checked or unchecked is sent, so a label someone
    # added since the list loaded is neither hidden nor undone.

    def _set_labels_flow(self) -> None:
        """Actions ▸ Set Labels (L): check the labels the issue or pull
        request should have."""
        self._start_item_edit(
            "labels", lambda item, where: (fetch_label_names(where, 500),
                                           fetch_item_now(item, where)),
            self._choose_labels, needs_access="the labels")

    def _choose_labels(self, item: Item, repo: str, data) -> None:
        names, now = data
        # Opens with no labels too: New Label… makes the first.
        model = Checklist(names, now.labels)
        prompt = f"Labels for #{item.number} {item.title}"
        note = f"{repo} has no labels yet." if not names else ""
        if not self._ask_checklist("Set Labels", prompt, model, "&New Label…",
                                   f"Name of the new label in {repo}:", note):
            return
        chosen, added, removed = model.chosen(), model.added(), model.removed()
        create = model.to_create()

        def call() -> None:
            for name in create:
                create_label_in(repo, name)
            change_item_labels(item, repo, added, removed)

        said = change_said(item.number, "Labels", added, removed, chosen)
        if create:
            said = f"Created {', '.join(create)}. {said}"
        self._save_item_edit(item, call, lambda it: setattr(it, "labels", list(chosen)), said)

    # Assignees (#122), the same way.

    def _set_assignees_flow(self) -> None:
        """Actions ▸ Set Assignees (A): check who the issue or pull request
        is assigned to."""
        self._start_item_edit(
            "people who can be assigned",
            lambda item, where: (fetch_assignable_users(where), fetch_item_now(item, where)),
            self._choose_assignees, needs_access="the assignees")

    def _choose_assignees(self, item: Item, repo: str, data) -> None:
        logins, now = data
        if not logins and not now.assignees:
            self._nothing_to_choose("Set Assignees", f"No one can be assigned in {repo}.")
            return
        model = Checklist(logins, now.assignees)
        if not self._ask_checklist("Set Assignees",
                                   f"Assignees for #{item.number} {item.title}", model):
            return
        chosen, added, removed = model.chosen(), model.added(), model.removed()
        self._save_item_edit(
            item, lambda: change_item_assignees(item, repo, added, removed),
            lambda it: setattr(it, "assignees", list(chosen)),
            change_said(item.number, "Assignees", added, removed, chosen))

    # Projects (#122)

    def _set_projects_flow(self) -> None:
        """Actions ▸ Set Projects (P): check the projects (the new kind) the
        issue or pull request is in: the repository's and its owner's."""
        self._start_item_edit("projects", fetch_item_projects, self._choose_projects)

    @staticmethod
    def project_rows(available: list, current: list) -> list:
        """(name, project) for each row of Set Projects, every name unique and
        every project once, by id: the open projects, then any the item is in
        that aren't among them (closed, another owner's, or past the first
        hundred). Where titles clash, the owner and number tell them apart;
        "(closed)" marks a closed one."""
        projects = list(available)
        known = {p.id for p in projects}
        projects += [p for p in current if p.id not in known]
        titles = [p.title for p in projects]
        rows, used = [], set()
        for p in projects:
            name = p.title
            if titles.count(p.title) > 1:
                name = f"{p.title} ({p.owner}, #{p.number})" if p.owner else f"{p.title} (#{p.number})"
            if p.closed:
                name += " (closed)"
            base, n = name, 2
            while name in used:  # the same title, owner and number twice
                name, n = f"{base} {n}", n + 1
            used.add(name)
            rows.append((name, p))
        return rows

    def _choose_projects(self, item: Item, repo: str, data) -> None:
        # Opens with no projects too: New Project… makes the first, for the
        # repository's owner and linked to the repository.
        rows = self.project_rows(data.available, data.current)
        by_name = dict(rows)
        entry = {p.id: p.item_id for p in data.current}
        model = Checklist([name for name, _ in rows],
                          [name for name, p in rows if p.id in entry])
        prompt = f"Projects for #{item.number} {item.title}"
        note = (f"{repo} and {data.owner or 'its owner'} have no open projects."
                if not rows else "")
        owner = data.owner or "the repository's owner"
        # A typed title that is an existing project's is that project, not a
        # second one of the same name (GitHub allows those).
        titles = {}
        for name, proj in rows:
            titles.setdefault(proj.title.lower(), []).append(name)
        if not self._ask_checklist("Set Projects", prompt, model, "&New Project…",
                                   f"Title of the new project, for {owner}:", note,
                                   lambda typed: titles.get(typed.strip().lower(), [])):
            return
        create = model.to_create()
        adds = [by_name[n].id for n in model.added() if n not in create]
        removes = [(by_name[n].id, entry[by_name[n].id]) for n in model.removed()
                   if n in by_name]

        def call() -> None:
            made: list[str] = []
            try:
                for title in create:
                    project_id = create_project(data.owner_id, data.repo_id, title)
                    made.append(title)
                    add_to_project(project_id, data.content_id)
                for project_id in adds:
                    add_to_project(project_id, data.content_id)
                for project_id, item_entry in removes:
                    remove_from_project(project_id, item_entry)
            except GhError as exc:
                if not made:
                    raise
                # Say what did happen: the project exists now either way.
                raise GhError(f"Created {', '.join(made)}, then: {exc}") from exc

        said = change_said(item.number, "Projects", model.added(), model.removed(),
                           model.chosen())
        if create:
            said = f"Created {', '.join(create)}. {said}"
        # The row's Projects column and the details: the titles now, each
        # keeping the status it had; a new one has none yet.
        had = {}
        for shown in item.projects:
            title = shown.rsplit(" (", 1)[0] if shown.endswith(")") else shown
            had[title] = shown
        now = [had.get(by_name[n].title if n in by_name else n,
                       by_name[n].title if n in by_name else n) for n in model.chosen()]

        def update(it: Item) -> None:
            it.projects = list(now)
            it.projects_known = True

        self._save_item_edit(item, call, update, said)

    # Title and description (#122)

    def _edit_item_flow(self) -> None:
        """Actions ▸ Edit Title and Description (E)."""
        self._start_item_edit("title and description", fetch_item_now, self._edit_item)

    def _edit_item(self, item: Item, repo: str, now) -> None:
        """The form starts from the item as it is on GitHub now; only a
        field that was changed is sent."""
        dlg = EditItemDialog(self, repo, item, now.title, now.body)
        try:
            if dlg.ShowModal() != wx.ID_OK:
                self._item_edit_done("Not changed.")
                return
            title, body = dlg.values()
        finally:
            dlg.Destroy()
        new_title = title if title != now.title else None
        new_body = body if body != now.body.rstrip() else None
        if new_title is None and new_body is None:
            self._item_edit_done("Not changed.")
            return

        def update(it: Item) -> None:
            it.title = title
            if new_body is not None:
                it.body = body

        self._save_item_edit(item, lambda: edit_item(item, repo, new_title, new_body), update,
                             f"#{item.number} saved.")

    def _do_comment(self) -> None:
        item = self._focused_item()
        if not item:
            return
        dlg = wx.TextEntryDialog(
            self,
            f"Add a comment to #{item.number}:\n{item.title}",
            "Add Comment",
            "",
            style=wx.TE_MULTILINE | wx.OK | wx.CANCEL,
        )
        if dlg.ShowModal() == wx.ID_OK:
            comment = dlg.GetValue().strip()
            if not comment:
                return
            self._announce(f"Adding comment to #{item.number}…")

            def worker() -> None:
                try:
                    add_comment(item, comment, self.repo)
                    wx.CallAfter(self._on_action_done, f"Comment added to #{item.number}")
                except GhError as exc:
                    wx.CallAfter(self._on_action_error, f"Error commenting #{item.number}: {exc}")

            threading.Thread(target=worker, daemon=True).start()
        dlg.Destroy()

    def on_new_issue(self, event: wx.CommandEvent) -> None:
        self._new_issue_in_front()

    def _new_issue_in_front(self) -> None:
        """Actions ▸ New Issue (Ctrl+N), for the repository in front of you.

        Already on that repository's issues, or in another of its views, the
        issue is created there, as before. Anywhere else the repository is
        opened on its issues first, so the new issue lands in a list you can
        see: from a row of Notifications, My Work, Activity, search results,
        Starred or Watched by the same path as Enter, so Backspace comes back;
        from the repository list or Favorites, as choosing it there would.
        """
        if self._issue_busy:
            # Before any switching: moving away would also cost the issue
            # being created its landing in the list.
            self._announce("Already creating an issue — wait for it to finish.")
            return
        repo, source = self._repo_in_front_from()
        if not repo:
            self._announce("Select a repository first: New Issue needs one.")
            return
        here = repo == self.repo and self.view_mode not in REPOLESS_VIEWS
        if here and (source == "open" or self.view_mode == VIEW_ISSUES):
            self._do_new_issue()
            return
        if source == "row" and self.view_mode != VIEW_FAVORITES:
            self._open_repo_from_list(repo, self._focused_item())
        else:
            self._select_repo(repo)
        self._do_new_issue()

    def _do_new_issue(self) -> None:
        """New Issue (Ctrl+N, or N in the issues list).

        The dialog names the repo the issue will go to, which on a fork is the
        upstream — that takes a gh call, so it is made first, off the UI thread.
        """
        if not self.repo or self.view_mode in REPOLESS_VIEWS:
            self._announce("Select a repository first.")
            return
        if self._issue_busy:
            self._announce("Already creating an issue — wait for it to finish.")
            return
        self._issue_busy = True
        repo = self.repo
        self._announce("Preparing a new issue…")

        def worker() -> None:
            try:
                target = parent_repo(repo) or repo
            except Exception:  # noqa: BLE001 — never leave Ctrl+N stuck "busy"
                target = repo
            wx.CallAfter(self._show_new_issue_dialog, repo, target)

        threading.Thread(target=worker, daemon=True).start()

    def _show_new_issue_dialog(self, repo: str, target: str) -> None:
        if self.repo != repo:
            self._issue_busy = False
            return  # moved to another repository while it was looked up
        title, body = self._issue_drafts.get(repo, ("", ""))
        submitted_from = self.view_mode
        try:
            dlg = NewIssueDialog(self, target, title, body)
            try:
                ok = dlg.ShowModal() == wx.ID_OK
                title, body = dlg.values()
            finally:
                dlg.Destroy()
        except Exception:
            self._issue_busy = False
            raise
        if not ok:
            self._issue_busy = False
            if title or body:
                self._issue_drafts[repo] = (title, body)
                self._announce("New issue cancelled. What you typed is kept for next time.")
            else:
                self._issue_drafts.pop(repo, None)
                self._announce("New issue cancelled.")
            return
        self._issue_drafts[repo] = (title, body)  # until GitHub has it
        self._announce(f"Creating issue in {target}…")

        def worker() -> None:
            try:
                number, _url = create_issue(repo, title, body, effective=target)
            except IssueCreatedUnreadable:
                # It exists; only its number is unknown. Treat as created —
                # keeping the draft would invite filing it a second time.
                wx.CallAfter(self._on_issue_created, repo, 0, title, submitted_from)
                return
            except GhError as exc:
                wx.CallAfter(self._on_issue_error, str(exc))
                return
            except Exception as exc:  # noqa: BLE001 — never leave "Creating…" hanging
                wx.CallAfter(self._on_issue_error, f"{type(exc).__name__}: {exc}")
                return
            wx.CallAfter(self._on_issue_created, repo, number, title, submitted_from)

        threading.Thread(target=worker, daemon=True).start()

    def _on_issue_error(self, msg: str) -> None:
        self._issue_busy = False
        kept = bool(self._issue_drafts)  # gone if the account was switched meanwhile
        tail = " What you typed is kept; Ctrl+N opens it again." if kept else ""
        self._announce(f"Couldn't create the issue: {msg}{tail}")
        wx.MessageBox(
            f"The issue was not created.\n\n{msg}"
            + ("\n\nWhat you typed is kept. Press Ctrl+N to try again." if kept else ""),
            "New Issue", wx.OK | wx.ICON_WARNING, self,
        )

    def _on_issue_created(self, repo: str, number: int, title: str,
                          submitted_from: str = VIEW_ISSUES) -> None:
        self._issue_busy = False
        self._issue_drafts.pop(repo, None)
        said = f"Created issue #{number} — {title}" if number else f"Created issue: {title}"
        # Show it — the issues list, reloaded, landing on the new one — but
        # only if you are where you were when you made it. Having moved on
        # since, you are left there.
        if self.repo != repo or self.view_mode != submitted_from:
            self._announce(said)
            return
        self.filter_text = ""  # the new issue must not be hidden by it
        if self.view_mode != VIEW_ISSUES:
            self._switch_view(VIEW_ISSUES)
        else:
            self.current_limit = self.page_size
            self._load_items()
        if number:
            self._set_pending_target(VIEW_ISSUES, "item", str(number))
        self._announce(said)

    def _on_action_done(self, msg: str) -> None:
        self._announce(f"{msg}. Refreshing…")
        self._load_items()

    def _on_action_error(self, msg: str) -> None:
        self._announce(msg)

    # ── Notifications ───────────────────────────────────────────────────

    def _focused_notification(self) -> Notification | None:
        item = self._focused_item()
        if self.view_mode == VIEW_NOTIFICATIONS and isinstance(item, Notification):
            return item
        self._announce("Select a notification first.")
        return None

    def _open_notification(self, note: Notification, in_browser: bool = False) -> None:
        """Enter: what the notification is about, here, in its view, with
        Backspace back to it; said aloud where GHManage has no view for it.
        Ctrl+O (``in_browser``): its page on GitHub.

        Either way it is marked read, as reading it on github.com would.
        """
        if note.unread:
            self._run_notification_change(note, "read")
        if note.subject_type == "Release" and note.api_url:
            # Its own page needs its tag, which only GitHub can tell us.
            if in_browser:
                self._announce(f"Opening {note.title}…")
            else:
                self._tell(f"Opening {note.title}…")

            def worker() -> None:
                url = release_page(note.api_url)
                wx.CallAfter(self._on_release_page, note, url, in_browser)

            threading.Thread(target=worker, daemon=True).start()
            return
        if in_browser:
            if note.url:
                webbrowser.open(note.url)
                self._announce(f"Opened {note.title} on GitHub")
            else:
                self._tell("No address for this notification.")
            return
        if note.is_item:
            self._open_item_here(note)
            return
        if note.subject_type == "Discussion" and note.repo:
            self._open_discussion_here(note)
            return
        view = NOTIFICATION_VIEWS.get(note.subject_type)
        if view and note.repo:
            # Security alerts: no one alert to land on, but their list.
            self._open_repo_from_list(note.repo, note, view)
            return
        target = parse_github_url(note.url) if note.url else None
        if not self._open_address_here(target, note):
            self._tell(NO_VIEW_SAID)

    def _on_release_page(self, note: Notification, url: str, in_browser: bool) -> None:
        """A release notification's page has been asked for: open it on
        GitHub (Ctrl+O), or the release here, in Releases (Enter)."""
        if in_browser:
            webbrowser.open(url or note.url)
            self._announce(f"Opened {note.title} on GitHub")
            return
        here = self._focused_item()
        if (self.view_mode != VIEW_NOTIFICATIONS or not isinstance(here, Notification)
                or here.id != note.id):
            return  # you moved on while GitHub was asked
        target = parse_github_url(url) if url else None
        if target is None or target.kind != "release":
            # Not told which: the repository's releases, newest first.
            target = GitHubTarget(note.repo, "view", VIEW_RELEASES)
        self._open_address_here(target, note)

    def _open_discussion_here(self, note: Notification) -> None:
        """A discussion's notification: its repository's Discussions, on it,
        with Backspace back to the notifications. GitHub doesn't always give
        a discussion's number here; then it is found by its title."""
        target = parse_github_url(note.url) if note.own_page else None
        self._open_repo_from_list(note.repo, note, VIEW_DISCUSSIONS)
        if target is not None and target.kind == "discussion":
            self._set_pending_target(VIEW_DISCUSSIONS, "discussion", target.ref)
        elif note.title:
            self._set_pending_target(VIEW_DISCUSSIONS, "discussion_title", note.title)
        # Into it once found, and said, like any other Enter from a list of many.
        # Set after _open_repo_from_list, whose load clears it.
        self._speak_landing = True

    def _mark_notification_read(self) -> None:
        note = self._focused_notification()
        if note is None:
            return
        if not note.unread:
            self._announce("Already read.")
            return
        self._run_notification_change(note, "read", announce=True)

    def _mark_notification_done(self) -> None:
        note = self._focused_notification()
        if note is not None:
            self._run_notification_change(note, "done", announce=True)

    def _unsubscribe_notification(self) -> None:
        note = self._focused_notification()
        if note is not None:
            self._run_notification_change(note, "unsubscribe", announce=True)

    # By name, looked up when used: holding the functions themselves here
    # would bind them at import, past the reach of anything that patches them.
    _NOTIFICATION_CHANGES = {
        "read": ("mark_notification_read", "Marked read"),
        "done": ("mark_notification_done", "Done"),
        "unsubscribe": ("unsubscribe_notification",
                        "Unsubscribed — no more notifications for this thread "
                        "unless you comment or are mentioned"),
    }

    def _run_notification_change(self, note: Notification, change: str,
                                 announce: bool = False) -> None:
        """Mark read, done or unsubscribe, in the background, then show it."""
        name, said = self._NOTIFICATION_CHANGES[change]
        call = globals()[name]
        gen = getattr(self, "_account_gen", 0)

        def worker() -> None:
            try:
                call(note.id)
            except Exception as exc:  # noqa: BLE001 — GhError, or anything else
                wx.CallAfter(self._announce, f"Couldn't update the notification: {exc}")
                return
            wx.CallAfter(self._on_notification_changed, note, change,
                         f"{said}: {note.title}" if announce else "", gen)

        threading.Thread(target=worker, daemon=True).start()

    def _on_notification_changed(self, note: Notification, change: str, said: str,
                                 gen: int | None = None) -> None:
        """Show a change GitHub has accepted, wherever that thread is listed.

        Matched by id, not by object: a reload while the request was out
        brings new objects for the same threads, and the list you left to
        open one (kept for Backspace) has its own copy too.
        """
        if gen is not None and gen != getattr(self, "_account_gen", 0):
            return  # made as an account you have since switched away from
        copies = [n for n in self.git_items if isinstance(n, Notification) and n.id == note.id]
        if self._return_to and self._return_to[0] == VIEW_NOTIFICATIONS:
            copies += [n for n in self._return_to[1] if n.id == note.id]
        copies.append(note)
        if change in ("read", "done"):
            was_unread = any(n.unread for n in copies)
            for n in copies:
                n.unread = False
            if was_unread:
                self._adjust_unread_count(-1)
        if change == "done" and self._return_to and self._return_to[0] == VIEW_NOTIFICATIONS:
            view, items, *rest = self._return_to
            self._return_to = (view, [n for n in items if n.id != note.id], *rest)
        if said:
            self._announce(said)
        if self.view_mode != VIEW_NOTIFICATIONS:
            return
        row = self._row_of_id(note)
        if change == "done":
            # Gone from the inbox, so gone from the list; stay at the same place.
            self.git_items = [n for n in self.git_items if n.id != note.id]
            if row >= 0:
                selected = self.list_ctrl.GetFirstSelected()
                keep_focus = self._pane_index(self._current_focus()) != 1
                self._populate_filtered_list(self.git_items, use_favorite_prefix=True)
                if self._shown:
                    # Where you are now, moved up one if the row went from above.
                    target = selected - 1 if 0 <= row < selected else selected
                    target = min(max(target, 0), len(self._shown) - 1)
                    if keep_focus:
                        # Done from the details panel: stay in it.
                        self.list_ctrl.Select(target, on=True)
                        self.list_ctrl.Focus(target)
                        self._show_details(target)
                    else:
                        self._focus_list(target)
                else:
                    self.details_text.Clear()
        elif row >= 0:
            self._redraw_row(row, self._shown[row])
            if row == self.list_ctrl.GetFirstSelected():
                self._show_details(row)
        self._set_notifications_status()
        if said:
            self._announce(said)  # the status line above replaced it

    def _redraw_row(self, row: int, item) -> None:
        for j, col in enumerate(self.columns):
            text = self._item_label(item, col)
            if j == 0:
                text = self._favorite_prefix(item) + text
            self.list_ctrl.SetItem(row, j, text)

    def _adjust_unread_count(self, delta: int) -> None:
        n = self._category_counts.get(NOTIFICATIONS_ENTRY)
        if n is not None:
            self._category_counts[NOTIFICATIONS_ENTRY] = max(0, n + delta)
            self._refresh_category_labels()

    def _mark_all_read(self) -> None:
        if self.view_mode != VIEW_NOTIFICATIONS:
            self._announce("Switch to Notifications first (Ctrl+Shift+N).")
            return
        confirm = wx.MessageBox(
            "Mark every notification as read?\n\n"
            "This covers all of them on GitHub, not just those listed here.",
            "Mark All as Read",
            wx.YES_NO | wx.ICON_QUESTION,
            self,
        )
        if confirm != wx.YES:
            return
        self._announce("Marking all notifications read…")

        since = self._notif_loaded_at
        gen = self._account_gen

        def worker() -> None:
            try:
                mark_all_notifications_read(since)
            except GhError as exc:
                wx.CallAfter(self._announce, f"Couldn't mark them read: {exc}")
                return
            wx.CallAfter(self._on_all_read, gen)

        threading.Thread(target=worker, daemon=True).start()

    def _on_all_read(self, gen: int | None = None) -> None:
        """Show everything read, without asking GitHub again straight away.

        A large inbox is marked in the background (HTTP 202), so a reload
        now could bring back unread ones and contradict what was just said.
        """
        if gen is not None and gen != self._account_gen:
            return
        self._category_counts[NOTIFICATIONS_ENTRY] = 0
        self._refresh_category_labels()
        lists = [self.git_items if self.view_mode == VIEW_NOTIFICATIONS else []]
        if self._return_to and self._return_to[0] == VIEW_NOTIFICATIONS:
            lists.append(self._return_to[1])
        for notes in lists:
            for n in notes:
                if isinstance(n, Notification):
                    n.unread = False
        if self.view_mode == VIEW_NOTIFICATIONS:
            for row, item in enumerate(self._shown):
                self._redraw_row(row, item)
            self._set_notifications_status()
        self._announce("Marked all read. GitHub may take a moment to catch up.")

    def _toggle_include_read(self) -> None:
        """I, or View ▸ Include Read Notifications."""
        self._include_read = not self._include_read
        self.GetMenuBar().Check(ID_SHOW_READ, self._include_read)
        if self.view_mode == VIEW_NOTIFICATIONS:
            self.current_limit = self.page_size
            self._load_items()
        self._announce("Including read notifications." if self._include_read
                       else "Unread notifications only.")

    def _toggle_speak_results(self) -> None:
        """View ▸ Speak Results."""
        a = announce.announcer
        a.categories[announce.RESULT] = not a.categories[announce.RESULT]
        settings.save_announcements(a.enabled, a.categories)
        self.GetMenuBar().Check(ID_SPEAK_RESULTS, a.categories[announce.RESULT])
        # Said whatever the setting, or turning it off would be silent.
        self._tell("Results will be spoken." if a.categories[announce.RESULT]
                   else "Results won't be spoken.", force=True)

    def _tell(self, msg: str, category: str = announce.RESULT, force: bool = False) -> bool:
        """The status bar, and the screen reader if this kind of message is
        spoken. True if it was handed to a screen reader. From a worker
        thread it is passed to the UI thread, and returns False."""
        if not wx.IsMainThread():
            wx.CallAfter(self._tell, msg, category, force)
            return False
        self._announce(msg)
        return announce.announce(msg, category, force)

    def _say_always(self, msg: str) -> bool:
        """``_tell`` whatever Speak Results is: for words that are the only
        answer to a key, such as Space in a checklist."""
        return self._tell(msg, force=True)

    # ── Changed files ───────────────────────────────────────────────────
    #
    # A pull request's or a commit's files, one row each, and the selected
    # file's changed lines in the details panel, marked as chosen under
    # View ▸ Mark Changed Lines With (app-kit's difftext, via diffview).

    def _show_changed_files(self) -> None:
        """H, or Actions ▸ Changed Files: the files the selected pull
        request or commit changed. Backspace comes back to it."""
        item = self._focused_item()
        if self.view_mode == VIEW_ISSUES and isinstance(item, Item):
            if not item.is_pr:
                self._tell(f"#{item.number} is an issue. Only pull requests "
                           "and commits have changed files.")
                return
        elif not (self.view_mode in (VIEW_COMMITS, VIEW_HISTORY, VIEW_COMPARE)
                  and isinstance(item, Commit)):
            self._tell("Select a pull request or a commit first.")
            return
        back = {
            "view": self.view_mode,
            "items": list(self._view_source()),
            "item": item,
            "limit": self.current_limit,
            "filter_text": self.filter_text,
            "label_filter": self.label_filter,
            "milestone_filter": getattr(self, "milestone_filter", None),
            "commit_branch": self.commit_branch,
            "branches_unread": self._branches_unread,
            "return_to": self._return_to,
            "return_view": getattr(self, "_return_view", VIEW_ISSUES),
            # From File History: the file, and the Files view behind it.
            "history_of": getattr(self, "_history_of", None),
            "history_back": getattr(self, "_history_back", None),
            # From a comparison's commits: the comparison, and where it goes back to.
            "files_of": getattr(self, "_files_of", None),
            "files_back": getattr(self, "_files_back", None),
            "compare_list": getattr(self, "_compare_list", compareview.FILES),
        }
        self._switch_view(VIEW_FILES, load=False)
        # Set after the switch, which clears them on the way in to anything else.
        self._files_of = item
        self._files_back = back
        self._update_title()
        self._load_items()

    def _files_of_label(self) -> str:
        """What the Changed Files view is showing the files of."""
        src = self._files_of
        if isinstance(src, Item):
            return f"PR #{src.number} {src.title}"
        if isinstance(src, Commit):
            return f"commit {src.short_sha} {_first_line(src.message)}".strip()
        if isinstance(src, CompareResult):
            return compareview.name(src)
        return ""

    @staticmethod
    def _attach_comments(files: list, comments: list) -> None:
        """Give each of a pull request's files its review comments."""
        by_path = comments_by_path(comments)
        for f in files:
            f.comments = by_path.get(f.filename, [])

    def _on_files_loaded(self, token: int, files: list, note: str = "",
                         head: str | None = None) -> None:
        if not self._fetch_is_current(token):
            return  # the user has moved on; these belong to a view they left
        if head is not None:
            # None when the files come back from Files (W) as they were.
            self._files_head = head
        self.git_items = files
        self.items = []
        filtered = self._populate_filtered_list(files)
        # Back from Files (W): on the file you opened whole.
        row = self._take_pending_row(files, token)
        if isinstance(self._files_of, CompareResult):
            self._compare_arrive(token, filtered, row)
            return
        totals = diffview.totals_message(files)
        if len(files) >= MAX_CHANGED_FILES:
            totals += f" GitHub lists only the first {MAX_CHANGED_FILES:,}."
        pr = isinstance(self._files_of, Item)
        if pr and files and not note:
            n = sum(len(f.comments or []) for f in files)
            if n:
                totals += f" {diffview.comment_count(n).capitalize()}."
        if note:
            totals += f" {note}"
        back = self._files_back["view"] if self._files_back else VIEW_ISSUES
        nav = ("Alt+N/Alt+P=next/previous change or comment  M=comment on the line  " if pr
               else "Alt+N/Alt+P=next/previous change  ")
        self._set_view_status(
            f"{self._files_of_label()} — {totals}",
            keys_hint(enter_hint(VIEW_FILES), ctrl_o_hint(VIEW_FILES), nav, "W=whole file",
                      "Ctrl+F=filter", f"Backspace=back to {self._view_label(back, lower=True)}"),
        )
        self._update_title()

        def land() -> None:
            if not self._fetch_is_current(token):
                return
            if filtered:
                self._focus_list(row)
            # A status, so it waits for the row focus lands on to be read.
            announce.announce(totals, announce.STATUS)

        wx.CallLater(100, land)

    def _show_file_details(self, idx: int) -> None:
        """A changed file's lines, marked in the chosen style."""
        if idx < 0 or idx >= len(self.git_items):
            self._file_view = None
            self.details_text.Clear()
            return
        f = self.git_items[idx]
        view = diffview.file_view(f, self._diff_style, f.comments)
        comparison = GhViewerFrame._comparison_in_hand(self)
        if comparison is not None:
            view = diffview.with_first_line(view, compareview.naming(comparison))
        self._file_view = view
        self.details_text.SetValue(view.text)
        # Alt+N and Alt+P move between runs of changes the way they move
        # between comments: each is its "Lines 10 to 15:" line. A pull
        # request's review comments are stops too, each counted on its own.
        self._comment_positions = list(view.stops)
        self._current_comment = -1

    def _read_item(self) -> None:
        """Enter where it reads (READ_VIEWS): into the details panel, at the
        top, where the item's text, comments or lines are. Backspace there
        comes back to the row."""
        self._read_changes()

    def _read_changes(self) -> None:
        """Enter on a changed file, or Read README: into the details panel's
        lines, from the top. The caret goes first, so the screen reader reads
        line 1 as focus arrives, not the line the caret was on."""
        self.details_text.SetInsertionPoint(0)
        self.details_text.SetFocus()

    def _back_from_files(self) -> None:
        """Backspace in Changed Files: the list it was opened from, as it
        was, on the pull request or commit it was opened on."""
        back = self._files_back
        if not back:
            self._switch_view(VIEW_ISSUES)
            return
        view = back["view"]
        # The switch keeps these only in their own views; set them first.
        self.commit_branch = back["commit_branch"]
        self.label_filter = back["label_filter"]
        self.milestone_filter = back.get("milestone_filter")
        self._switch_view(view, load=False)
        self.filter_text = back["filter_text"]
        self.current_limit = back["limit"]
        self._branches_unread = back["branches_unread"]
        self._return_to = back["return_to"]
        self._return_view = back["return_view"]
        if view == VIEW_HISTORY:
            self._history_of = back.get("history_of")
            self._history_back = back.get("history_back")
        if view == VIEW_COMPARE:
            # Set after the switch, which keeps them only through a comparison.
            self._files_of = back["files_of"]
            self._files_back = back["files_back"]
            self._compare_list = back["compare_list"]
        items = back["items"]
        if items is None:
            # A filter changed while you were away, or the comparison came from
            # an address and there is no list yet: read the list, and land on
            # the pull request again if it is still in it.
            self._load_items()
            if isinstance(back["item"], Item):
                self._set_pending_target(view, "item", str(back["item"].number))
            return
        token = self._begin_fetch()
        self._pending_target = (token, view, "same", back["item"])
        if view == VIEW_ISSUES:
            prs = sum(1 for it in items if isinstance(it, Item) and it.is_pr)
            self._on_items_loaded(token, items, len(items) - prs, prs)
        elif view == VIEW_HISTORY:
            self._on_history_loaded(token, items)
        elif view == VIEW_COMPARE:
            self._on_compare_commits_loaded(token, items)
        else:
            self._on_git_items_loaded(token, items, COMPARE_BACK_KINDS.get(view, "commits"))
        self._announce(f"Back to {self._view_label(view, lower=True)}")

    def _set_diff_style(self, style: str) -> None:
        """View ▸ Mark Changed Lines With."""
        was = self._diff_style
        self._diff_style = style
        settings.save_diff_style(style)
        self._update_menu_checks()
        if self.view_mode in (VIEW_FILES, VIEW_HISTORY):
            row = self.list_ctrl.GetFirstSelected()
            if row >= 0:
                # Every style gives one line for each line of the diff, so
                # the caret's line and the change Alt+N is on still match.
                caret = self.details_text.GetInsertionPoint()
                line = self.details_text.GetValue().count("\n", 0, caret)
                current = self._current_comment
                self._show_details(row)
                self.details_text.SetInsertionPoint(_ctrl_pos(self.details_text.GetValue(), self._line_to_position(line)))
                self._current_comment = current
        msg = f"Changed lines marked with {diffview.LABELS[style]}."
        # Once, on the way from words to symbols, not between the two
        # symbol styles: as The Chat Place does.
        if diffview.is_symbol_style(style) and not diffview.is_symbol_style(was):
            msg += " " + diffview.SYMBOLS_NOTE
        self._tell(msg)

    def _diff_action(self, action: str) -> None:
        """Copy ▸ Copy Diff ("copy") and Actions ▸ Open Diff in Default App
        ("open"): the selected pull request's or commit's whole diff, or in
        Changed Files the selected file's."""
        item = self._focused_item()
        if self.view_mode == VIEW_FILES and isinstance(item, ChangedFile):
            text = file_diff(item)
            if not text:
                self._tell(f"GitHub doesn't show the lines of {item.filename}, "
                           "so there is no diff.")
                return
            stem = f"{self._diff_stem(self._files_of)}-{item.filename.rsplit('/', 1)[-1]}"
            self._diff_ready(action, text, item.filename, stem)
            return
        if self.view_mode == VIEW_ISSUES and isinstance(item, Item) and item.is_pr:
            what = f"pull request #{item.number}"
            fetch = lambda url=item.url: fetch_pr_diff(url)  # noqa: E731
        elif (self.view_mode in (VIEW_COMMITS, VIEW_HISTORY, VIEW_COMPARE)
              and isinstance(item, Commit)):
            what = f"commit {item.short_sha}"
            fetch = lambda repo=self.repo, sha=item.sha: fetch_commit_diff(repo, sha)  # noqa: E731
        elif isinstance(item, Item) and not item.is_pr:
            self._tell(f"#{item.number} is an issue. Only pull requests and commits have a diff.")
            return
        else:
            self._tell("Select a pull request or a commit first.")
            return
        if self._diff_busy:
            self._tell("Still getting the last diff.")
            return
        self._diff_busy = True
        self._announce(f"Getting the diff of {what}…")
        stem = self._diff_stem(item)

        def worker() -> None:
            try:
                text = fetch()
            except Exception as exc:  # noqa: BLE001 — never leave _diff_busy set
                wx.CallAfter(self._diff_failed, str(exc))
                return
            wx.CallAfter(self._diff_ready, action, text, what, stem)

        threading.Thread(target=worker, daemon=True).start()

    def _diff_stem(self, item) -> str:
        """A file name, without .diff, for an item's diff."""
        repo = (self.repo or "").replace("/", "-")
        if isinstance(item, Item):
            return f"{repo}-pr-{item.number}"
        if isinstance(item, Commit):
            return f"{repo}-{item.short_sha}"
        if isinstance(item, CompareResult):
            return f"{repo}-{item.base}-{item.head}".replace("/", "-").replace(":", "-")
        return repo or "changes"

    def _diff_failed(self, msg: str) -> None:
        self._diff_busy = False
        self._tell(f"Couldn't get the diff: {msg}")

    def _diff_ready(self, action: str, text: str, what: str, stem: str) -> None:
        self._diff_busy = False
        if not text.strip():
            self._tell(f"{what} has no changes to show.")
            return
        n = text.count("\n") + (0 if text.endswith("\n") else 1)
        if action == "copy":
            if self._set_clipboard(text):
                self._tell(f"Copied the diff of {what}, {n:,} line{'s' if n != 1 else ''}.")
            else:
                self._tell("Couldn't open the clipboard. Try again.")
            return
        try:
            path = write_diff_file(stem, text)
        except OSError as exc:
            self._tell(f"Couldn't save the diff: {exc}")
            return
        opened = open_in_default_app(path)
        self._tell(f"Opened the diff of {what}." if opened
                   else f"Saved the diff of {what} as {path}, but couldn't open it.")

    # ── Files: a repository's code ──────────────────────────────────────
    #
    # The repository's folders and files at a branch, tag or commit; the
    # selected file's text in the details panel, or its blame (B); and a
    # file's history (H), each commit read the way Changed Files reads it.
    # W in Changed Files opens a changed file here, whole.

    def _reset_code(self) -> None:
        """Files as it starts: the top of the default branch, nowhere to
        go back to."""
        self._code_ref = ""          # branch, tag or SHA; "" until the default is known
        self._code_at = ""           # "on main", "at tag v1.0", "at commit abc12345"
        self._code_path = ""         # the folder showing; "" for the top
        self._code_stack: list[str] = []  # the folders Enter went in from
        self._code_land = ""         # the path to select when the folder arrives
        self._code_back: dict | None = None  # Changed Files, when W opened this
        self._code_blame: RepoFile | None = None  # the file whose blame is showing
        self._code_folders: dict = {}  # (repo, ref, path) -> (entries, cut), this visit
        self._blame_cache: dict = {}   # (repo, ref, path) -> ranges
        self._readme_focus: RepoFile | None = None  # Read README: into it when it arrives

    def _code_where(self) -> str:
        """``src/ on main``: the folder and the branch, tag or commit."""
        folder = codeview.folder_label(self.repo or "", getattr(self, "_code_path", ""))
        return f"{folder} {getattr(self, '_code_at', '')}".strip()

    def _nav_noun(self) -> str:
        """What Alt+N and Alt+P move between in the details panel here."""
        view = getattr(self, "view_mode", None)
        if view == VIEW_FILES and isinstance(getattr(self, "_files_of", None), Item):
            return "change or comment"  # a pull request's review comments too
        if view in (VIEW_FILES, VIEW_HISTORY):
            return "change"
        if view == VIEW_CODE:
            return "run" if getattr(self, "_code_blame", None) is not None else "heading"
        if view == VIEW_GISTS:
            return "file"
        return "comment"

    def _load_code(self) -> None:
        """The folder ``_code_path`` at ``_code_ref``: from what this visit
        has read already, or from GitHub."""
        cached = self._code_folders.get((self.repo, self._code_ref, self._code_path))
        if cached is None or not self._code_ref:
            self._load_items()
            return
        token = self._begin_fetch()
        self._on_code_loaded(token, self._code_ref, self._code_path, *cached, "")

    def _on_code_loaded(self, token: int, ref: str, path: str, entries: list,
                        cut: bool, note: str, readme: str = "") -> None:
        """A folder of Files has arrived. ``readme``: the README's path, when
        Read README opened it, to land on and read."""
        if not self._fetch_is_current(token):
            return  # the user has moved on; these belong to a view they left
        self._code_ref = ref
        if not self._code_at:
            self._code_at = f"on {ref}"
        if path != self._code_path:
            # The folder isn't on this branch or tag: the top instead.
            self._code_path, self._code_stack = path, []
        self._code_folders[(self.repo, ref, path)] = (entries, cut)
        self._code_blame = None
        self.git_items = entries
        self.items = []
        filtered = self._populate_filtered_list(entries, use_favorite_prefix=True)
        summary = codeview.folder_summary(entries, cut)
        where = self._code_where()
        back = GhViewerFrame._back_label(self, lower=True)
        self._set_view_status(
            f"{where} — {summary}{' ' + note if note else ''}",
            keys_hint(enter_hint(VIEW_CODE), ctrl_o_hint(VIEW_CODE),
                      "H=history  B=blame  Alt+N/Alt+P=next/previous heading  "
                      "Ctrl+B=branch or tag  Ctrl+F=filter",
                      f"Backspace={back}" if back else ""),
        )
        self._update_title()
        self._update_actions_menu()
        land, self._code_land = self._code_land, ""
        land = readme or land
        row = next((i for i, f in enumerate(self._shown) if land and f.path == land), 0)

        def arrive() -> None:
            if not self._fetch_is_current(token):
                return
            if filtered:
                self._focus_list(row)
            if note:
                self._tell(note)
            if readme and filtered and self._shown[row].path == readme:
                self._read_readme_text(self._shown[row])
                return
            # A status, so it waits for the row focus lands on to be read.
            announce.announce(f"{codeview.folder_label(self.repo or '', path)} {summary}",
                              announce.STATUS)

        wx.CallLater(100, arrive)

    def _code_open_folder(self, item: RepoFile) -> None:
        """Enter on a folder: into it. Backspace comes back out to it."""
        self._code_stack.append(self._code_path)
        self._code_path = item.path
        self._code_land = ""
        self.filter_text = ""
        self._load_code()

    def _code_up(self) -> None:
        """Backspace in Files: up a folder, onto the one you were in; or back
        to Changed Files, when W opened this folder from there."""
        if self._code_stack:
            left = self._code_path
            self._code_path = self._code_stack.pop()
        elif self._code_back:
            self._back_from_code()
            return
        elif self._code_path:
            left = self._code_path
            self._code_path = left.rpartition("/")[0]
        elif (getattr(self, "_return_to", None)
              and getattr(self, "_return_view", None) == VIEW_CODE):
            # Opened here from a list of repositories (Go To ▸ Files).
            self._return_to_list()
            return
        else:
            self._tell("This is the top of the repository.")
            return
        self.filter_text = ""  # a filter typed for one folder means nothing in the next
        self._code_land = left
        self._load_code()

    def _open_tag_files(self, tag: Tag) -> None:
        """Enter on a tag: Files at that tag, from the top. Backspace there
        comes back to Tags, on the tag."""
        snap = {
            "view": VIEW_TAGS, "items": list(self.git_items), "item": tag,
            "filter_text": self.filter_text, "limit": self.current_limit,
            "return_to": getattr(self, "_return_to", None),
            "return_view": getattr(self, "_return_view", VIEW_ISSUES),
        }
        self._switch_view(VIEW_CODE, load=False)
        # Set after the switch, which starts Files afresh.
        self._code_ref, self._code_at = tag.name, f"at tag {tag.name}"
        self._code_path, self._code_stack, self._code_land = "", [], ""
        self._code_back = snap
        self._update_title()
        self._load_items()

    def _back_from_code(self) -> None:
        """Backspace from the top of what Enter on a tag, or W, opened:
        Tags or Changed Files as they were, on the tag or the file."""
        snap = self._code_back
        if snap.get("view") == VIEW_TAGS:
            self._switch_view(VIEW_TAGS, load=False)
            # Set after the switch, which clears the way back to a list.
            self.filter_text = snap["filter_text"]
            self.current_limit = snap["limit"]
            self._return_to, self._return_view = snap["return_to"], snap["return_view"]
            token = self._begin_fetch()
            self._pending_target = (token, VIEW_TAGS, "same", snap["item"])
            self._on_git_items_loaded(token, snap["items"], "tags")
            self._announce("Back to tags")
            return
        self._switch_view(VIEW_FILES, load=False)
        # Set after the switch, which clears them on the way in to anything else.
        self._files_of = snap["files_of"]
        self._files_back = snap["files_back"]
        self.filter_text = snap["filter_text"]
        token = self._begin_fetch()
        self._pending_target = (token, VIEW_FILES, "same", snap["item"])
        self._on_files_loaded(token, snap["items"])
        self._announce("Back to changed files")

    def _code_snapshot(self, item) -> dict:
        """Files as it is, to come back to from File History."""
        return {
            "ref": self._code_ref, "at": self._code_at, "path": self._code_path,
            "stack": list(self._code_stack), "back": self._code_back,
            "folders": self._code_folders, "blames": self._blame_cache,
            "items": list(self.git_items), "item": item, "filter_text": self.filter_text,
            # Go To ▸ Files from a list of repositories: Backspace at the top
            # goes back to it, after History as before.
            "return_to": getattr(self, "_return_to", None),
            "return_view": getattr(self, "_return_view", VIEW_ISSUES),
        }

    def _restore_code(self, snap: dict) -> None:
        self._switch_view(VIEW_CODE, load=False)
        self._return_to = snap.get("return_to")
        self._return_view = snap.get("return_view", VIEW_ISSUES)
        self._code_ref, self._code_at = snap["ref"], snap["at"]
        self._code_path, self._code_stack = snap["path"], snap["stack"]
        self._code_back = snap["back"]
        self._code_folders, self._blame_cache = snap["folders"], snap["blames"]
        self.filter_text = snap["filter_text"]
        self._code_land = snap["item"].path if snap["item"] is not None else ""
        cut = self._code_folders.get((self.repo, self._code_ref, self._code_path), ([], False))[1]
        token = self._begin_fetch()
        self._on_code_loaded(token, self._code_ref, self._code_path, snap["items"], cut, "")

    def _show_code_details(self, idx: int) -> None:
        """A row of Files in the details panel: a file's text (fetched when
        it is first selected), its blame when B asked for it, or what a
        folder, link or submodule is."""
        if idx < 0 or idx >= len(self.git_items):
            self.details_text.Clear()
            return
        item = self.git_items[idx]
        if getattr(self, "_readme_focus", None) is not item:
            self._readme_focus = None  # moved off the README: stay in the list
        if self._code_blame is not None and self._code_blame is not item:
            self._code_blame = None
            self._update_actions_menu()  # Alt+N is "Next Heading" again
        self._render_code(item)

    def _render_code(self, item: RepoFile) -> None:
        positions: list[int] = []
        if item.kind in ("dir", "submodule") or codeview.too_big(item):
            text = codeview.entry_text(item)
        elif item.sha not in self._blob_cache:
            text = f"{item.path}: getting the text…"
            self._fetch_later(item, self._detail_gen)
        elif item.kind == "link":
            text = codeview.entry_text(item, self._blob_cache[item.sha])
        elif self._code_blame is item:
            key = (self.repo, self._code_ref, item.path, item.sha)
            text, positions = codeview.blame_text(item.path, self._blob_cache[item.sha],
                                                  self._blame_cache.get(key, []))
        else:
            text, positions = codeview.file_text(item, self._blob_cache[item.sha])
        self.details_text.SetValue(text)
        self._comment_positions = [(line, 1) for line in positions]
        self._current_comment = -1

    def _fetch_later(self, item: RepoFile, gen: int) -> None:
        """Fetch a file's text once the selection has rested on it a moment,
        so arrowing down a folder doesn't fetch every file passed."""
        repo = self.repo

        def worker() -> None:
            try:
                text, err = fetch_blob_text(repo, item.sha), ""
            except GhError as exc:
                text, err = None, str(exc)
            wx.CallAfter(self._on_blob_fetched, gen, item, text, err)

        def start() -> None:
            if gen == self._detail_gen:
                threading.Thread(target=worker, daemon=True).start()

        wx.CallLater(250, start)

    def _shows(self, view: str, item, gen: int) -> bool:
        """Whether the details panel is still for ``item`` in ``view``."""
        return (gen == self._detail_gen and self.view_mode == view
                and self._focused_item() is item)

    def _keep_blob(self, sha: str, text: str) -> None:
        if len(self._blob_cache) >= 200 or sum(map(len, self._blob_cache.values())) > 20_000_000:
            self._blob_cache.clear()  # a long session's worth; start again
        self._blob_cache[sha] = text

    def _on_blob_fetched(self, gen: int, item: RepoFile, text: str | None, err: str) -> None:
        if text is not None:
            self._keep_blob(item.sha, text)
        if not self._shows(VIEW_CODE, item, gen):
            return
        # Read README waiting on this text: one go only.
        readme = getattr(self, "_readme_focus", None) is item
        self._readme_focus = None
        if text is None:
            self.details_text.SetValue(f"{item.path}: couldn't get the text. {err}")
            if readme:
                self._tell(f"Couldn't get the text of {item.path}: {err}")
            return
        focus = self.FindFocus()
        reading = focus is self.details_text
        self._render_code(item)
        if readme and focus is self.list_ctrl:
            # Still on the row Read README landed on: into the text. Not when
            # focus went into the text already (read below) or to another pane.
            self._read_changes()
        elif reading:
            # Enter went into the panel while it was on its way: the top,
            # and say it is here, as a focused text box's new value isn't read.
            self.details_text.SetInsertionPoint(0)
            first = self.details_text.GetValue().split("\n", 1)[0]
            announce.announce(first, announce.STATUS)

    def _read_readme_text(self, item: RepoFile) -> None:
        """Read README has landed on ``item``: into its text, at the top,
        now if it is here, else when it arrives (``_on_blob_fetched``)."""
        if item.sha in self._blob_cache or codeview.too_big(item):
            self._read_changes()
        else:
            self._readme_focus = item

    def _read_readme(self) -> None:
        """Actions ▸ Read README (Ctrl+Shift+R): the README of the repository
        in front of you, in Files on its default branch, read from the top
        in the details panel. Alt+N and Alt+P move between its headings;
        Backspace goes to the list of files around it."""
        repo, source = self._repo_in_front_from()
        if not repo:
            self._tell("Select a repository first: Read README needs one.")
            return
        self._readme_focus = None
        self._code_readme = repo  # taken by the load of Files below
        self._announce(f"Getting the README of {repo}…")
        if source == "row":
            self._open_repo_from_list(repo, self._focused_item(), VIEW_CODE)
            return
        # Already in Files of a repository opened from a list (Starred): keep
        # the way back to it, which choosing the repository again would drop.
        back = None
        if (repo == self.repo and getattr(self, "view_mode", None) == VIEW_CODE
                and getattr(self, "_return_view", None) == VIEW_CODE):
            back = getattr(self, "_return_to", None)
        self._select_repo(repo, VIEW_CODE)
        if back:
            self._return_to, self._return_view = back, VIEW_CODE
        self._select_in_repo_list(repo)

    def _code_file(self, doing: str) -> RepoFile | None:
        """The file selected in Files, or None having said why not."""
        item = self._focused_item()
        if self.view_mode != VIEW_CODE:
            self._tell(f"{doing} is for a file in the Files view.")
            return None
        if not isinstance(item, RepoFile):
            self._tell("Select a file first.")
            return None
        if item.kind != "file":
            self._tell(f"{doing} is for a file. {item.name} is a {item.kind_display.lower()}.")
            return None
        return item

    def _toggle_blame(self) -> None:
        """B, or Actions ▸ Blame: who last changed each line of the
        selected file, in the details panel. B again shows the file."""
        item = self._code_file("Blame")
        if item is None:
            return
        if self._code_blame is item:
            self._code_blame = None
            self._render_code(item)
            self._update_actions_menu()
            self._tell(f"Showing {item.name} again.")
            return
        text = self._blob_cache.get(item.sha)
        if codeview.too_big(item) or (text is not None and codeview.is_binary(text)):
            self._tell(f"{item.name} isn't text to blame line by line.")
            return
        key = (self.repo, self._code_ref, item.path, item.sha)
        gen = self._detail_gen
        if key in self._blame_cache and text is not None:
            self._on_blame_fetched(gen, item, key, self._blame_cache[key], text, "")
            return
        if getattr(self, "_blame_busy", False):
            self._tell("Still getting the blame.")
            return
        self._blame_busy = True
        said = f"Getting the blame of {item.name}. A big file takes a few seconds…"
        self._announce(said)
        announce.announce(said, announce.STATUS)
        repo = self.repo

        def worker() -> None:
            try:
                ranges = fetch_blame(repo, key[1], item.path)
                body = text if text is not None else fetch_blob_text(repo, item.sha)
            except GhError as exc:
                wx.CallAfter(self._on_blame_fetched, gen, item, key, None, None, str(exc))
                return
            wx.CallAfter(self._on_blame_fetched, gen, item, key, ranges, body, "")

        threading.Thread(target=worker, daemon=True).start()

    def _on_blame_fetched(self, gen: int, item: RepoFile, key: tuple, ranges, text, err) -> None:
        self._blame_busy = False
        if ranges is not None:
            self._blame_cache[key] = ranges
            self._keep_blob(item.sha, text)
        if not self._shows(VIEW_CODE, item, gen):
            return
        if ranges is None:
            self._tell(f"Couldn't get the blame of {item.name}: {err}")
            return
        if codeview.is_binary(text):
            self._tell(f"{item.name} isn't text to blame line by line.")
            return
        self._code_blame = item
        self._render_code(item)
        self._update_actions_menu()
        runs = len(self._comment_positions)
        self._tell(f"Blame of {item.name}: {runs} run{'s' if runs != 1 else ''} of lines.")

    def _choose_code_ref(self) -> None:
        """Ctrl+B in Files: which branch or tag to look at."""
        self._announce("Getting the branches and tags…")
        repo = self.repo

        def worker() -> None:
            try:
                branches, tags = fetch_ref_names(repo)
            except GhError as exc:
                wx.CallAfter(self._tell, f"Couldn't get the branches: {exc}")
                return
            wx.CallAfter(self._show_code_ref_picker, repo, branches, tags)

        threading.Thread(target=worker, daemon=True).start()

    def _show_code_ref_picker(self, repo: str, branches: list, tags: list) -> None:
        if repo != self.repo or self.view_mode != VIEW_CODE:
            return
        refs = [(b, "branch") for b in branches] + [(t, "tag") for t in tags]
        if not refs:
            self._tell("No branches or tags found.")
            return
        names = [name if kind == "branch" else f"{name} (tag)" for name, kind in refs]
        dlg = wx.SingleChoiceDialog(self, "Choose a branch or tag to look at:",
                                    "Select Branch or Tag", names)
        current = next((i for i, (name, _) in enumerate(refs) if name == self._code_ref), -1)
        if current >= 0:
            dlg.SetSelection(current)
        try:
            if dlg.ShowModal() != wx.ID_OK:
                return
            name, kind = refs[dlg.GetSelection()]
        finally:
            dlg.Destroy()
        if name == self._code_ref:
            return
        self._set_code_ref(name, f"on {name}" if kind == "branch" else f"at tag {name}")

    def _set_code_ref(self, ref: str, at: str) -> None:
        """Look at another branch or tag: the same folder there, on the same
        entry, or the top when it has no such folder."""
        item = self._focused_item()
        self._code_ref, self._code_at = ref, at
        self._code_land = item.path if isinstance(item, RepoFile) else ""
        self._load_items()
        self._tell(f"Files {at}.")

    def _show_file_history(self) -> None:
        """H, or Actions ▸ File History: the commits that changed the
        selected file. Backspace comes back to it."""
        item = self._code_file("File History")
        if item is None:
            return
        snap = self._code_snapshot(item)
        ref, at = self._code_ref, self._code_at
        self._switch_view(VIEW_HISTORY, load=False)
        # Set after the switch, which clears them on the way in to anything else.
        self._history_of = (ref, item.path, at)
        self._history_back = snap
        self._update_title()
        self._load_items()

    def _on_history_loaded(self, token: int, commits: list) -> None:
        if not self._fetch_is_current(token):
            return  # the user has moved on; these belong to a view they left
        self.git_items = commits
        self.items = []
        filtered = self._populate_filtered_list(commits, use_favorite_prefix=True)
        _, path, at = self._history_of or ("", "", "")
        n = len(commits)
        said = (f"{n} commit{'s' if n != 1 else ''} changed {path}." if n
                else f"No commits changed {path} {at}.")
        self._set_view_status(
            f"History of {path} {at} — {n} commit{'s' if n != 1 else ''}. "
            f"Showing up to {self.current_limit}.",
            keys_hint(enter_hint(VIEW_HISTORY), ctrl_o_hint(VIEW_HISTORY), "H=changed files",
                      "Alt+N/Alt+P=next/previous change  Ctrl++=view more  Ctrl+F=filter",
                      "Backspace=back to files"),
        )
        self._update_title()
        row = self._take_pending_row(commits, token)

        def arrive() -> None:
            if not self._fetch_is_current(token):
                return
            if filtered:
                self._focus_list(row)
            announce.announce(said, announce.STATUS)

        wx.CallLater(100, arrive)

    def _show_history_details(self, idx: int) -> None:
        """One commit of a file's history: what it did to the file."""
        if idx < 0 or idx >= len(self.git_items) or not self._history_of:
            self.details_text.Clear()
            return
        self._render_history(self.git_items[idx])

    def _render_history(self, commit: Commit) -> None:
        path = self._history_of[1]
        key = (commit.sha, path)
        loading = key not in self._patch_cache
        text, starts = codeview.history_text(commit, path, self._patch_cache.get(key),
                                             self._diff_style, loading=loading)
        self.details_text.SetValue(text)
        self._comment_positions = [(line, 1) for line in starts]
        self._current_comment = -1
        if not loading:
            return
        gen, repo = self._detail_gen, self.repo

        def worker() -> None:
            try:
                f, err = fetch_commit_file(repo, commit.sha, path), ""
            except GhError as exc:
                f, err = None, str(exc)
            wx.CallAfter(self._on_patch_fetched, gen, commit, key, f, err)

        def start() -> None:
            if gen == self._detail_gen:
                threading.Thread(target=worker, daemon=True).start()

        wx.CallLater(250, start)

    def _on_patch_fetched(self, gen: int, commit: Commit, key: tuple, f, err: str) -> None:
        if not err:
            if len(self._patch_cache) >= 500:
                self._patch_cache.clear()
            self._patch_cache[key] = f
        if not self._shows(VIEW_HISTORY, commit, gen):
            return
        if err:
            self.details_text.SetValue(
                f"{codeview.commit_heading(commit)}\n\nCouldn't get the changes. {err}")
            return
        self._render_history(commit)

    def _back_from_history(self) -> None:
        """Backspace in File History: Files as it was, on the file."""
        snap = self._history_back
        if not snap:
            self._switch_view(VIEW_CODE)
            return
        self._restore_code(snap)
        self._announce("Back to files")

    def _open_whole_file(self) -> None:
        """W in Changed Files: the selected file, whole, in Files, at the
        pull request's latest commit or at the commit. Backspace comes back."""
        item = self._focused_item()
        if self.view_mode != VIEW_FILES:
            self._tell("Open Whole File is for a file in Changed Files.")
            return
        if not isinstance(item, ChangedFile):
            self._tell("Select a file first.")
            return
        if item.status == "removed":
            self._tell(f"{item.filename} is deleted by this change, so there is "
                       "no whole file to open.")
            return
        src = self._files_of
        if isinstance(src, Commit):
            self._open_code_at(item, src.sha, f"at commit {src.short_sha}")
            return
        if isinstance(src, CompareResult):
            if ":" in src.head:
                self._tell(f"{item.filename} is in another owner's repository, "
                           f"{src.head.split(':', 1)[0]}'s, so it can't be opened whole here.")
                return
            self._open_code_at(item, src.head, f"at {src.head}")
            return
        if not isinstance(src, Item):
            self._tell("Select a file first.")
            return
        if self._whole_file_busy:
            self._tell("Still finding the pull request's latest commit.")
            return
        self._whole_file_busy = True
        self._announce(f"Finding the latest commit of PR #{src.number}…")

        def worker() -> None:
            try:
                sha, err = fetch_pr_head_sha(src.url), ""
            except GhError as exc:
                sha, err = "", str(exc)
            wx.CallAfter(self._on_head_sha, item, src, sha, err)

        threading.Thread(target=worker, daemon=True).start()

    def _on_head_sha(self, item: ChangedFile, pr: Item, sha: str, err: str) -> None:
        self._whole_file_busy = False
        if (self.view_mode != VIEW_FILES or self._files_of is not pr
                or self._focused_item() is not item):
            return  # moved on meanwhile
        if not sha:
            self._tell(f"Couldn't find the pull request's latest commit. {err}".strip())
            return
        self._open_code_at(item, sha, f"at PR #{pr.number}, {sha[:8]}")

    def _caret_line(self) -> int:
        """The line (from 0) of the details panel the caret is on."""
        caret = self.details_text.GetInsertionPoint()
        return self.details_text.GetValue().count("\n", 0, caret)

    def _comment_on_line(self) -> None:
        """M in a pull request's changed file, or Actions ▸ Comment on This
        Line: a review comment on the line the caret is on, posted on the
        pull request's latest commit."""
        src = self._files_of if self.view_mode == VIEW_FILES else None
        if not isinstance(src, Item):
            self._tell("Line comments are for a pull request's changed files, "
                       "not a commit's." if isinstance(src, Commit) else
                       "Comment on This Line is for a pull request's file in Changed Files.")
            return
        item = self._focused_item()
        view = getattr(self, "_file_view", None)
        if not isinstance(item, ChangedFile) or view is None:
            self._tell("Select a file first.")
            return
        if self._line_comment_busy:
            self._tell("Still adding the last comment.")
            return
        line = self._caret_line()
        target = view.target(line)
        if isinstance(target, str):
            self._tell(target)
            return
        side, number = target
        where = f"line {number}" if side == "RIGHT" else f"removed line {number}"
        shown = view.text.split("\n")[line]
        if len(shown) > 200:
            shown = shown[:200] + "…"  # the prompt names the box: keep it short
        dlg = wx.TextEntryDialog(
            self, f"Comment on {where} of {item.filename}:\n{shown}",
            "Comment on This Line", "", style=wx.TE_MULTILINE | wx.OK | wx.CANCEL)
        try:
            if dlg.ShowModal() != wx.ID_OK:
                return
            body = dlg.GetValue().strip()
        finally:
            dlg.Destroy()
        if not body:
            return
        self._line_comment_busy = True
        self._announce(f"Adding a comment on {where}…")
        path = item.filename
        shown_head = getattr(self, "_files_head", "")

        def worker() -> None:
            # Any failure, not only gh's, comes back to clear the busy flag.
            try:
                sha = fetch_pr_head_sha(src.url)
                if shown_head and sha != shown_head:
                    # GitHub would read the line number in the new diff,
                    # where it may be another line, or none.
                    raise GhError("The pull request has new commits since these lines "
                                  "were read. Press R in the list of files to read them "
                                  "again, then comment.")
                add_review_comment(src.url, sha, path, number, side, body)
            except Exception as exc:  # noqa: BLE001
                wx.CallAfter(self._on_line_comment_done, src, item, line, where,
                             False, None, str(exc))
                return
            try:
                comments, err = fetch_pr_review_comments(src.url), ""
            except Exception as exc:  # noqa: BLE001
                comments, err = None, str(exc)
            wx.CallAfter(self._on_line_comment_done, src, item, line, where,
                         True, comments, err)

        threading.Thread(target=worker, daemon=True).start()

    def _on_line_comment_done(self, pr: Item, item: ChangedFile, line: int, where: str,
                              posted: bool, comments: list | None, err: str) -> None:
        """The comment is in (or isn't): the file's lines read again with it,
        the caret kept on the line, and the Comments column brought up to date."""
        self._line_comment_busy = False
        if not posted:
            self._tell(f"Couldn't add the comment. {err}".strip())
            return
        msg = f"Comment added on {where}."
        if comments is None:
            msg += f" Couldn't read the comments again: {err}"
        elif self.view_mode == VIEW_FILES and self._files_of is pr:
            GhViewerFrame._attach_comments(self.git_items, comments)
            for row, shown in enumerate(self._shown):
                self._redraw_row(row, shown)
            shown = self._focused_item()
            if isinstance(shown, ChangedFile) and shown.filename == item.filename:
                self._show_details(self.list_ctrl.GetFirstSelected())
                self.details_text.SetInsertionPoint(_ctrl_pos(self.details_text.GetValue(), self._line_to_position(line)))
                # Alt+N from here goes on to the comments on the line.
                self._current_comment = sum(
                    1 for p in self._comment_positions if p[0] <= line) - 1
        self._tell(msg)

    def _open_code_at(self, item: ChangedFile, ref: str, at: str) -> None:
        """Files at ``ref``, in the folder of ``item``, on it."""
        snap = {
            "files_of": self._files_of, "files_back": self._files_back,
            "items": list(self.git_items), "item": item, "filter_text": self.filter_text,
        }
        self._switch_view(VIEW_CODE, load=False)
        self._code_ref, self._code_at = ref, at
        self._code_path = item.filename.rpartition("/")[0]
        self._code_stack = []
        self._code_land = item.filename
        self._code_back = snap
        self._update_title()
        self._load_items()

    # ── Search ──────────────────────────────────────────────────────────

    def _open_item_here(self, item, repo: str = "", number: int = 0) -> None:
        """An issue or PR from a list across repos (``item``, or #``number``
        in ``repo`` when the row is a favorite or an event), opened in its
        repo's issues, with Backspace back to the row.

        Not when its repository is a fork: the Issues view of a fork shows
        its upstream's issues (forks usually have none of their own), where
        #N is something else entirely. That is said aloud, with the way to
        it on GitHub. Whether a repo is a fork costs a gh call the first time;
        gh_data remembers the answer for the session.
        """
        repo = repo or getattr(item, "repo", "")
        number = number or getattr(item, "number", 0)
        if not repo or not number:
            self._tell("No repository for this item.")
            return
        known, parent = known_parent(repo)
        if known:
            self._open_item_checked(item, parent, repo, number)
            return
        # Where Enter was pressed: the answer opens it only if you are still
        # there, and a second Enter meanwhile asks nothing more.
        where = (getattr(self, "_fetch_token", 0), self.view_mode, repo, number)
        if getattr(self, "_fork_asking", None) == where:
            return
        self._fork_asking = where
        self._tell(f"Opening #{number} in {repo}…")

        def worker() -> None:
            wx.CallAfter(self._on_fork_checked, item, parent_repo(repo), repo, number, where)

        threading.Thread(target=worker, daemon=True).start()

    def _on_fork_checked(self, item, parent, repo: str = "", number: int = 0,
                         where: tuple | None = None) -> None:
        repo = repo or item.repo
        if where is not None:
            if getattr(self, "_fork_asking", None) == where:
                self._fork_asking = None
            here = (getattr(self, "_fetch_token", 0), self.view_mode)
            if here != where[:2] or self._focused_item() is not item:
                return  # you moved on while GitHub was asked
        self._open_item_checked(item, parent, repo, number)

    def _open_item_checked(self, item, parent, repo: str = "", number: int = 0) -> None:
        repo, number = repo or item.repo, number or item.number
        if parent:
            self._tell(fork_said(number, repo, parent))
            return
        self._open_repo_from_list(repo, item)
        self._set_pending_target(VIEW_ISSUES, "item", str(number))
        self._speak_landing = True

    def _open_address_here(self, target: "GitHubTarget | None", item) -> bool:
        """Open what a GitHub address points at in its view here, from the
        row ``item`` of a list across repositories (Favorites, Notifications,
        Activity), landing on it, with Backspace back to the row. False when
        GHManage has no view for it."""
        view = address_view(target)
        if view is None:
            return False
        if target.kind == "item":
            self._open_item_here(item, target.repo, int(target.ref))
            return True
        if target.kind == "compare":
            self._open_repo_from_list(target.repo, item, view)
            self._open_compare_address(target.ref)
            return True
        branch = target.ref if target.kind == "branch" else ""
        self._open_repo_from_list(target.repo, item, view, branch=branch)
        if target.kind in PENDING_KINDS:
            self._set_pending_target(view, target.kind, target.ref)
            self._speak_landing = True
        return True

    def _open_favorite(self, fav: FavoriteEntry) -> None:
        """Enter in Favorites: the favorite in its own view here, landing on
        it, with Backspace back to Favorites; said aloud where GHManage has no
        view for it."""
        if fav.item_type == "repository" and fav.repo:
            self._open_repo_from_list(fav.repo, fav)
            return
        named = FAVORITE_BY_NAME.get(fav.item_type)
        if named and fav.repo and fav.title:
            # A tag, label or workflow: its list, on it by name.
            view, kind = named
            self._open_repo_from_list(fav.repo, fav, view)
            self._set_pending_target(view, kind, fav.title)
            self._speak_landing = True
            return
        if fav.item_type == "security alert" and fav.repo and fav.url:
            # Security Alerts, on it by its address.
            self._open_repo_from_list(fav.repo, fav, VIEW_SECURITY)
            self._set_pending_target(VIEW_SECURITY, "alert", fav.url)
            self._speak_landing = True
            return
        target = parse_github_url(fav.url) if fav.url else None
        if self._open_address_here(target, fav):
            return
        self._tell(no_view_said(fav.url))

    def _saved_search(self, name: str) -> SavedSearch | None:
        return next((s for s in self.saved_searches if s.name == name), None)

    def _search_flow(self, prefill: tuple[str, str] | None = None) -> None:
        """File ▸ Search GitHub (Ctrl+Shift+F)."""
        kind, query = prefill or self._search or (KIND_ISSUES, "")
        dlg = SearchDialog(self, kind, query, select=prefill is None)
        try:
            if dlg.ShowModal() != wx.ID_OK:
                return
            kind, query = dlg.values()
        finally:
            dlg.Destroy()
        self._run_search(kind, query)

    def _search_from_view_menu(self) -> None:
        # The radio item has checked itself; put it right if the search is
        # cancelled, by re-checking whatever is actually showing.
        self._search_flow()
        self._update_menu_checks()

    def _run_search(self, kind: str, query: str) -> None:
        self._search = (kind, query)
        self._search_total = 0
        self._search_more = None
        self._return_to = None
        if self.view_mode in SEARCH_VIEWS:
            # Nothing from the last search may be acted on while this one loads.
            self.items, self.git_items = [], []
        view = VIEW_SEARCH_REPOS if kind == KIND_REPOS else VIEW_SEARCH_ISSUES
        if self.view_mode == view:
            self.current_limit = self.page_size
            self.filter_text = ""
            self._load_items()
        else:
            self._switch_view(view)
        self._restore_repo_selection(None)

    def _save_search(self) -> None:
        """Actions ▸ Save Search (Ctrl+S): keep this search in the repo list."""
        if self.view_mode not in SEARCH_VIEWS or not self._search:
            self._announce("Run a search first (Ctrl+Shift+F).")
            return
        kind, query = self._search
        dlg = wx.TextEntryDialog(
            self, f"Name this search. It goes in the repository list, where Enter runs it.\n\n"
            f"{query}", "Save Search", query[:60],
        )
        try:
            if dlg.ShowModal() != wx.ID_OK:
                return
            name = dlg.GetValue().strip()
        finally:
            dlg.Destroy()
        if not name:
            self._announce("A saved search needs a name.")
            return
        self.saved_searches = add_saved_search(SavedSearch(name, query, kind))
        self._refresh_repo_list()
        self._announce(f"Saved '{name}'. It is in the repository list, after My Work.")

    # ── Pull requests ───────────────────────────────────────────────────

    def _focused_pr(self) -> Item | None:
        item = self._focused_item()
        if self.view_mode == VIEW_ISSUES and isinstance(item, Item) and item.is_pr:
            return item
        self._announce("Select a pull request in Issues & PRs first.")
        return None

    @staticmethod
    def _pr_label(pr: Item) -> str:
        return f"#{pr.number} {pr.title}"

    def _pr_in_background(self, call, done, error: str) -> None:
        """Run ``call`` off the UI thread, then reload. ``done`` is what to
        say, or a function of ``call``'s result giving it."""
        def worker() -> None:
            try:
                result = call()
            except GhError as exc:
                wx.CallAfter(self._on_action_error, f"{error}: {exc}")
                return
            except Exception as exc:  # noqa: BLE001
                wx.CallAfter(self._on_action_error, f"{error}: {type(exc).__name__}: {exc}")
                return
            wx.CallAfter(self._on_action_done, done(result) if callable(done) else done)

        threading.Thread(target=worker, daemon=True).start()

    def _open_pr(self) -> Item | None:
        """The selected pull request, if it is still open; else say why not."""
        pr = self._focused_pr()
        if pr is not None and pr.state != "OPEN":
            self._announce(f"#{pr.number} is {pr.state_display.lower()}.")
            return None
        return pr

    def _pr_checks(self) -> None:
        """K: the checks on a pull request, failures first."""
        pr = self._focused_pr()
        if pr is None:
            return
        repo, label = self.repo, self._pr_label(pr)
        self._announce(f"Loading the checks on #{pr.number}…")

        def worker() -> None:
            try:
                checks = fetch_pr_checks(pr.url)
            except GhError as exc:
                wx.CallAfter(self._announce, f"Couldn't load the checks: {exc}")
                return
            wx.CallAfter(self._on_checks_ready, repo, label, checks)

        threading.Thread(target=worker, daemon=True).start()

    def _on_checks_ready(self, repo: str, label: str, checks: list) -> None:
        if self.repo != repo:
            return
        text = format_checks(label, checks)
        self._announce(text.splitlines()[1])
        self._show_text_dialog(f"Checks — {label}", text)

    def _pr_review(self) -> None:
        """V: approve, request changes, or comment."""
        pr = self._open_pr()
        if pr is None:
            return
        dlg = ReviewDialog(self, self._pr_label(pr))
        try:
            if dlg.ShowModal() != wx.ID_OK:
                self._announce("Review cancelled.")
                return
            kind, body = dlg.values()
        finally:
            dlg.Destroy()
        said = {"approve": "Approved", "request-changes": "Requested changes on",
                "comment": "Commented on"}[kind]
        self._announce(f"Submitting your review of #{pr.number}…")
        url = pr.url
        self._pr_in_background(lambda: review_pr(url, kind, body),
                               f"{said} #{pr.number}", f"Couldn't review #{pr.number}")

    def _pr_merge(self) -> None:
        """Actions ▸ Pull Request ▸ Merge: how, from what the repo allows."""
        pr = self._open_pr()
        if pr is None:
            return
        if pr.is_draft:
            self._announce(f"#{pr.number} is a draft; mark it ready for review first (D).")
            return
        repo = self.repo
        self._announce("Checking how this repository lets pull requests merge…")

        def worker() -> None:
            try:
                methods = allowed_merge_methods(pr.url)
            except GhError as exc:
                wx.CallAfter(self._announce, f"Couldn't check the merge settings: {exc}")
                return
            wx.CallAfter(self._choose_merge, repo, pr, methods)

        threading.Thread(target=worker, daemon=True).start()

    _MERGE_OUTCOMES = {
        "merged": "Merged #{n}",
        "auto": "#{n} will merge by itself once its required checks pass — "
                "GitHub turned on auto-merge",
        "queued": "GitHub took the merge of #{n} but hasn't merged it yet; it may be "
                  "in a merge queue. Refresh to see",
    }

    def _choose_merge(self, repo: str, pr: Item, methods: list[str]) -> None:
        if self.repo != repo:
            return
        if not methods:
            self._announce("This repository allows no way of merging.")
            return
        dlg = MergeDialog(self, f"{self._pr_label(pr)} into {pr.base_branch or 'its base'}",
                          methods)
        try:
            if dlg.ShowModal() != wx.ID_OK:
                self._announce("Merge cancelled.")
                return
            method, delete = dlg.values()
        finally:
            dlg.Destroy()
        self._announce(f"Merging #{pr.number}…")
        url, n = pr.url, pr.number
        self._pr_in_background(lambda: merge_pr(url, method, delete),
                               lambda outcome: self._MERGE_OUTCOMES[outcome].format(n=n),
                               f"Couldn't merge #{n}")

    def _pr_toggle_draft(self) -> None:
        """D: a draft becomes ready for review; an open PR goes back to draft.

        Asks first: others see the change, and D is one stray key away.
        """
        pr = self._open_pr()
        if pr is None:
            return
        ready = pr.is_draft
        what = "ready for review" if ready else "back to a draft"
        confirm = wx.MessageBox(
            f"Mark {self._pr_label(pr)} {what}?", "Pull Request",
            wx.YES_NO | wx.ICON_QUESTION, self,
        )
        if confirm != wx.YES:
            return
        self._announce(f"Marking #{pr.number} {what}…")
        url = pr.url
        self._pr_in_background(lambda: set_pr_ready(url, ready),
                               f"#{pr.number} is {what}", f"Couldn't change #{pr.number}")

    def _pr_request_reviewers(self) -> None:
        pr = self._open_pr()
        if pr is None:
            return
        dlg = wx.TextEntryDialog(
            self, f"Request reviews on {self._pr_label(pr)} from (GitHub logins, "
            "separated by commas; a team as org/team-name):", "Request Reviewers", "",
        )
        try:
            if dlg.ShowModal() != wx.ID_OK:
                return
            logins = [x.strip().lstrip("@") for x in dlg.GetValue().split(",") if x.strip()]
        finally:
            dlg.Destroy()
        if not logins:
            self._announce("No reviewers named.")
            return
        self._announce(f"Requesting reviews from {', '.join(logins)}…")
        url = pr.url
        self._pr_in_background(lambda: request_reviewers(url, logins),
                               f"Requested reviews on #{pr.number} from {', '.join(logins)}",
                               f"Couldn't request reviewers on #{pr.number}")

    def _pr_update_branch(self) -> None:
        pr = self._open_pr()
        if pr is None:
            return
        confirm = wx.MessageBox(
            f"Bring {self._pr_label(pr)} up to date with {pr.base_branch or 'its base'}?\n\n"
            "GitHub merges the base branch into the pull request's branch.",
            "Update Branch", wx.YES_NO | wx.ICON_QUESTION, self,
        )
        if confirm != wx.YES:
            return
        self._announce(f"Updating the branch of #{pr.number}…")
        url = pr.url
        self._pr_in_background(lambda: update_pr_branch(url),
                               f"Updated the branch of #{pr.number}",
                               f"Couldn't update the branch of #{pr.number}")

    # ── Workflow runs: jobs, logs, rerun, cancel ────────────────────────

    def _focused_run(self) -> WorkflowRun | None:
        """The run J, L, E and X act on: the selected one, or the one whose
        jobs are listed."""
        if self.view_mode == VIEW_JOBS and self.jobs_run:
            return self.jobs_run
        item = self._focused_item()
        if self.view_mode == VIEW_WORKFLOW and isinstance(item, WorkflowRun):
            return item
        self._announce("Select a workflow run first.")
        return None

    def _show_run_jobs(self) -> None:
        """J: the run's jobs, as a list to drill into (Backspace returns)."""
        if self.view_mode != VIEW_WORKFLOW:
            return
        run = self._focused_run()
        if run is None:
            return
        self.jobs_run = run
        self._switch_view(VIEW_JOBS)
        self._announce(f"Showing jobs for run #{run.run_number} {run.name}")

    def _show_what_failed(self) -> None:
        """L: GitHub's errors and the end of each failed step's log, in one text."""
        run = self._focused_run()
        if run is None or not self.repo:
            return
        if run.status != "completed":
            self._announce(f"Run #{run.run_number} is still {run.status.replace('_', ' ')}.")
            return
        if run.conclusion == "success":
            self._announce(f"Nothing failed in run #{run.run_number} — it succeeded.")
            return
        if getattr(self, "_report_busy", False):
            self._announce("Still putting the last report together.")
            return
        repo = self.repo
        self._report_busy = True
        self._announce(f"Finding what failed in run #{run.run_number}…")

        def worker() -> None:
            from concurrent.futures import ThreadPoolExecutor
            try:
                jobs = fetch_run_jobs(repo, run.run_id)
                failed = [j for j in jobs if j.conclusion in FAILED_CONCLUSIONS]
                with ThreadPoolExecutor(max_workers=6) as pool:
                    found = list(pool.map(lambda j: fetch_job_annotations(repo, j.id), failed))
                annotations = {j.id: a for j, a in zip(failed, found)}
                log = fetch_failed_log(repo, run.run_id) if failed else []
            except GhError as exc:
                wx.CallAfter(self._report_failed, f"Couldn't read run #{run.run_number}: {exc}")
                return
            text = format_failure_report(run, jobs, annotations, log)
            wx.CallAfter(self._on_report_ready, repo,
                         f"What failed — run #{run.run_number} {run.name}", text, 0)

        threading.Thread(target=worker, daemon=True).start()

    def _show_job_log(self, job: WorkflowJob) -> None:
        """Enter on a job: its whole log, opening at the first error."""
        run = self.jobs_run
        if not run or not self.repo:
            return
        if job.conclusion == "skipped":
            self._tell(f"{job.name} was skipped, so it has no log.")
            return
        if job.status != "completed":
            self._tell(f"{job.name} is still {job.status.replace('_', ' ')}; its log "
                       "is ready when it finishes.")
            return
        if getattr(self, "_report_busy", False):
            self._tell("Still putting the last report together.")
            return
        repo = self.repo
        self._report_busy = True
        self._announce(f"Loading the log of {job.name}…")

        def worker() -> None:
            try:
                log = fetch_job_log(repo, run.run_id, job.id)
            except GhError as exc:
                wx.CallAfter(self._report_failed, f"Couldn't load the log of {job.name}: {exc}")
                return
            text, start = format_job_log(job, log)
            wx.CallAfter(self._on_report_ready, repo, f"Log — {job.name}", text, start)

        threading.Thread(target=worker, daemon=True).start()

    def _report_failed(self, msg: str) -> None:
        self._report_busy = False
        self._announce(msg)

    def _on_report_ready(self, repo: str, title: str, text: str, start: int) -> None:
        self._report_busy = False
        if self.repo != repo or self.view_mode not in (VIEW_WORKFLOW, VIEW_JOBS):
            self._announce(f"{title} is ready, but you have moved on; ask again there.")
            return
        self._announce(title + (" — at the first error." if start else "."))
        self._show_text_dialog(title, text, start)

    def _rerun_run(self) -> None:
        """E: run it again — every job, or only those that failed."""
        run = self._focused_run()
        if run is None or not self.repo:
            return
        if run.status != "completed":
            self._announce(f"Run #{run.run_number} hasn't finished; cancel it (X) or wait.")
            return
        choices = ["Rerun all jobs"]
        if run.conclusion in ("failure", "cancelled", "timed_out", "startup_failure"):
            choices.insert(0, "Rerun failed jobs only")
        dlg = wx.SingleChoiceDialog(
            self, f"Rerun #{run.run_number} {run.name} on {run.branch}?", "Rerun", choices,
        )
        dlg.SetSelection(0)
        try:
            if dlg.ShowModal() != wx.ID_OK:
                self._announce("Rerun cancelled.")
                return
            failed_only = dlg.GetStringSelection() == "Rerun failed jobs only"
        finally:
            dlg.Destroy()
        repo = self.repo
        self._run_change(run, lambda: rerun_workflow_run(repo, run.run_id, failed_only),
                         f"Rerunning {'the failed jobs of ' if failed_only else ''}"
                         f"#{run.run_number} {run.name}")

    def _cancel_run(self) -> None:
        """X: stop a run that is queued or in progress."""
        run = self._focused_run()
        if run is None or not self.repo:
            return
        if run.status == "completed":
            self._announce(f"Run #{run.run_number} has already finished.")
            return
        confirm = wx.MessageBox(
            f"Cancel run #{run.run_number} {run.name} on {run.branch}?",
            "Cancel Run", wx.YES_NO | wx.ICON_QUESTION, self,
        )
        if confirm != wx.YES:
            return
        repo = self.repo
        self._run_change(run, lambda: cancel_workflow_run(repo, run.run_id),
                         f"Cancelling #{run.run_number} {run.name}")

    def _run_change(self, run: WorkflowRun, call, said: str) -> None:
        self._announce(f"{said}…")
        repo = self.repo

        def worker() -> None:
            try:
                call()
            except GhError as exc:
                wx.CallAfter(self._announce, f"Couldn't do that to run #{run.run_number}: {exc}")
                return
            wx.CallAfter(self._on_run_changed, repo, said)

        threading.Thread(target=worker, daemon=True).start()

    def _on_run_changed(self, repo: str, said: str) -> None:
        if self.repo == repo and self.view_mode in (VIEW_WORKFLOW, VIEW_JOBS):
            # GitHub takes a moment to show the new state; refresh after it.
            wx.CallLater(3000, self._refresh_if_runs, repo)
        self._announce(f"{said}. The list refreshes in a moment.")

    def _refresh_if_runs(self, repo: str) -> None:
        if self.repo == repo and self.view_mode in (VIEW_WORKFLOW, VIEW_JOBS):
            self._load_items()

    # ── Watching ────────────────────────────────────────────────────────

    _WATCH_CHOICES = [
        (WATCH_PARTICIPATING, "Participating and @mentions — only what you take part in"),
        (WATCH_ALL, "All Activity — every issue, pull request, release and discussion"),
        (WATCH_IGNORE, "Ignore — nothing, not even @mentions"),
    ]

    def _repo_in_front(self) -> str | None:
        """The repository the repository actions (New Issue, Search This
        Repository, Watch Settings) are about — the one in front of you:

        - the repository selected in the repository list, when that has focus;
        - in a list across repositories (Notifications, My Work, Activity,
          search results, Starred, Watched), the selected row's repository;
        - otherwise the repository open.
        """
        return self._repo_in_front_from()[0]

    def _repo_in_front_from(self) -> tuple[str | None, str]:
        """``_repo_in_front`` and where it came from: "list" (the repository
        list), "row" (the selected row of a list across repositories) or
        "open" (the repository open). Opening it differs by source: from a
        row, Backspace should come back to that row."""
        if self._pane_index(self._current_focus()) == 0:
            idx = self.repo_list.GetSelection()
            name = self.repo_list.GetClientData(idx) if idx != wx.NOT_FOUND else None
            if is_repo_entry(name):
                return name, "list"
        item = self._focused_item()
        if self.view_mode in REPOLESS_VIEWS:
            if isinstance(item, RepoEntry):
                return item.name, "row"
            people = getattr(self, "_people", ("following", ""))
            if self.view_mode == VIEW_PEOPLE and people[0] in gh_data.REPO_PEOPLE:
                # Its stargazers or watchers: the repository they are of.
                return people[1], "row"
            if isinstance(item, FavoriteEntry):
                return (item.repo or None), "row"
            return (getattr(item, "repo", "") or None), "row"
        return self.repo, "open"

    def _watch_target(self) -> str | None:
        return self._repo_in_front()

    def _watch_settings_flow(self) -> None:
        """Actions ▸ Watch Settings (Ctrl+Shift+U): how GitHub notifies you
        about a repository."""
        repo = self._watch_target()
        if not repo:
            self._announce("Select a repository first.")
            return
        self._announce(f"Checking how you watch {repo}…")

        def worker() -> None:
            try:
                level = get_watch_level(repo)
            except GhError as exc:
                wx.CallAfter(self._on_watch_error, repo, exc)
                return
            wx.CallAfter(self._choose_watch_level, repo, level)

        threading.Thread(target=worker, daemon=True).start()

    def _on_watch_error(self, repo: str, exc: GhError, verb: str = "check") -> None:
        if isinstance(exc, MissingScope):
            self._permission_needed("Watch Settings",
                                    f"Couldn't {verb} how you watch {repo}", exc)
        else:
            self._announce(f"Couldn't check how you watch {repo}: {exc}")

    def _choose_watch_level(self, repo: str, level: str) -> None:
        labels = [label for _, label in self._WATCH_CHOICES]
        current = next(i for i, (lv, _) in enumerate(self._WATCH_CHOICES) if lv == level)
        dlg = wx.SingleChoiceDialog(
            self,
            f"How should GitHub notify you about {repo}?\n"
            f"Now: {labels[current].split(' — ')[0]}.\n"
            "For only some kinds of activity (Custom), use github.com.",
            "Watch Settings",
            labels,
        )
        dlg.SetSelection(current)
        try:
            if dlg.ShowModal() != wx.ID_OK:
                self._announce("Watch settings unchanged.")
                return
            choice = dlg.GetSelection()
        finally:
            dlg.Destroy()
        new_level, label = self._WATCH_CHOICES[choice]
        name = label.split(" — ")[0]
        if new_level == level:
            self._announce(f"Already {name} for {repo}.")
            return
        self._announce(f"Setting {repo} to {name}…")

        def worker() -> None:
            try:
                set_watch_level(repo, new_level)
            except GhError as exc:
                wx.CallAfter(self._on_watch_error, repo, exc, "change")
                return
            wx.CallAfter(self._on_watch_set, repo, name)

        threading.Thread(target=worker, daemon=True).start()

    def _on_watch_set(self, repo: str, name: str) -> None:
        self._announce(f"{repo} is now {name}.")
        # Watching or not changes how many Watched holds; ask again.
        threading.Thread(target=self._recount_watched, args=(self._account_gen,),
                         daemon=True).start()

    def _recount_watched(self, gen: int) -> None:
        try:
            n = COUNTED_ENTRIES[WATCHED_ENTRY]()
        except GhError:
            return
        wx.CallAfter(self._on_watched_recounted, n, gen)

    def _on_watched_recounted(self, n: int, gen: int) -> None:
        if gen == self._account_gen:
            self._on_category_counts({WATCHED_ENTRY: n})

    # ── Accounts ────────────────────────────────────────────────────────

    def _switch_account_flow(self) -> None:
        """File ▸ Switch GitHub Account (Ctrl+Shift+K): another account gh
        is signed in to. gh keeps the accounts; this only chooses."""
        self._announce("Asking gh which accounts it has…")

        def worker() -> None:
            try:
                accounts = list_accounts()
            except GhError as exc:
                wx.CallAfter(self._announce, f"Couldn't list gh's accounts: {exc}")
                return
            wx.CallAfter(self._choose_account, accounts)

        threading.Thread(target=worker, daemon=True).start()

    def _choose_account(self, accounts: list) -> None:
        if not accounts:
            self._announce("gh isn't signed in to github.com. Run gh auth login in a terminal.")
            return
        if len(accounts) == 1:
            msg = (f"gh is signed in to one github.com account, {accounts[0].login}.\n\n"
                   "To add another, run this in a terminal, then come back here:\n\n"
                   "gh auth login")
            self._announce(f"Only one account: {accounts[0].login}.")
            wx.MessageBox(msg, "Switch GitHub Account", wx.OK | wx.ICON_INFORMATION, self)
            return
        labels = [f"{a.login}{' — in use' if a.active else ''}" for a in accounts]
        dlg = wx.SingleChoiceDialog(
            self, "Use which github.com account?\n"
            "gh in your terminal switches to it too.",
            "Switch GitHub Account", labels,
        )
        dlg.SetSelection(0)
        try:
            if dlg.ShowModal() != wx.ID_OK:
                self._announce("Account unchanged.")
                return
            chosen = accounts[dlg.GetSelection()]
        finally:
            dlg.Destroy()
        if chosen.active:
            self._announce(f"Already using {chosen.login}.")
            return
        self._announce(f"Switching to {chosen.login}…")

        def worker() -> None:
            try:
                switch_account(chosen.login, chosen.host)
            except GhError as exc:
                wx.CallAfter(self._announce, f"Couldn't switch account: {exc}")
                return
            wx.CallAfter(self._on_account_switched, chosen.login)

        threading.Thread(target=worker, daemon=True).start()

    def _on_account_switched(self, login: str) -> None:
        """Start again as the new account: its repositories, counts and inbox.

        Favorites and pinned repositories stay — they are this computer's,
        not the account's.
        """
        self._account_gen += 1
        self._search = None
        self._search_total = 0
        self.repo = None
        self._return_to = None
        self._pending_target = None
        self._issue_drafts.clear()
        self._category_counts.clear()
        # The old account's people are not the new one's.
        self._people_trail = []
        self._people, self._user_repos = ("following", ""), ("repos", "")
        self._activity_of, self._activity_org = "", False
        self._load_repos()
        if self.view_mode == VIEW_NOTIFICATIONS:
            self.current_limit = self.page_size
            self._load_items()
        else:
            self._switch_view(VIEW_NOTIFICATIONS)
        self._update_title()
        wx.CallLater(200, self._announce, f"Now using {login}. Showing their notifications.")

    # ── Labels ──────────────────────────────────────────────────────────

    def _browse_milestone(self, milestone: Milestone) -> None:
        """Enter in Milestones: the issues and PRs in ``milestone``, in
        Issues & PRs, as Enter on a label does; Backspace comes back."""
        self.label_filter = ""
        self.current_limit = self.page_size
        # The way back from Milestones to a list it was opened from (Starred,
        # Activity), which the switch to Issues & PRs would otherwise drop.
        self._milestone_return = (getattr(self, "_return_to", None),
                                  getattr(self, "_return_view", VIEW_ISSUES))
        self._switch_view(VIEW_ISSUES, load=False)
        # Set after the switch, which clears it everywhere but Issues & PRs.
        self.milestone_filter = milestone
        self._update_title()
        self._load_items()
        said = f"Showing issues and PRs in milestone '{milestone.title}'."
        self._announce(said)
        # Said when the list lands, behind its first row (_on_items_loaded).
        self._say_milestone = True

    def _back_to_milestones(self) -> None:
        """Backspace from a milestone's issues: the milestones, on it."""
        milestone = self.milestone_filter
        self.milestone_filter = None
        self._say_milestone = False  # left before its issues arrived
        self._switch_view(VIEW_MILESTONES)
        if milestone is not None:
            self._set_pending_target(VIEW_MILESTONES, "milestone", str(milestone.number))
        saved = getattr(self, "_milestone_return", None)
        self._milestone_return = None
        if saved and saved[0] and saved[1] == VIEW_MILESTONES:
            self._return_to, self._return_view = saved
        self._announce("Back to milestones")

    def _browse_label(self, label: "Label") -> None:
        """Show the issues and PRs carrying ``label``.

        This reuses the Issues & PRs view rather than inventing a new one, so
        the state filter, columns, sorting, and every issue action still work.
        The restriction is applied by `gh`, not by the quick filter, so it
        finds items that were never on the current page.
        """
        self.label_filter = label.name
        self.milestone_filter = None
        self.current_limit = self.page_size
        if self.view_mode == VIEW_ISSUES:
            self._load_items()
        else:
            self._switch_view(VIEW_ISSUES)
        self._announce(
            f"Showing issues and PRs labelled '{label.name}'."
        )

    def on_new_label(self, event: wx.CommandEvent) -> None:
        self._do_new_label()

    def on_delete_label(self, event: wx.CommandEvent) -> None:
        self._do_delete_label()

    def on_delete_item(self, event: wx.CommandEvent) -> None:
        """Actions ▸ Delete (Ctrl+D) — deletes whatever this view can delete."""
        self._delete_focused_item()

    def _delete_focused_item(self) -> None:
        """Route Delete/Ctrl+D to the deletion this view supports.

        One entry point for the key and the menu item, so the two can never
        disagree about what Delete means in a given view. Never from the
        repository list, where Delete reads as "remove this repository" —
        the bare key is kept out of it in on_char_hook, Ctrl+D here.
        """
        if self._pane_index(self._current_focus()) == 0:
            self._announce("Move to the list to delete or mark done (F6).")
            return
        if self.view_mode == VIEW_LABELS:
            self._do_delete_label()
        elif self.view_mode == VIEW_WORKFLOW:
            self._do_delete_run()
        elif self.view_mode == VIEW_NOTIFICATIONS:
            self._mark_notification_done()
        else:
            self._announce(
                "Nothing here can be deleted. Labels and workflow runs can."
            )

    def _do_new_label(self) -> None:
        """Create a label (Insert in the Labels view, or the File menu)."""
        if not self.repo:
            self._announce("Select a repository first.")
            return
        dlg = NewLabelDialog(self, self.repo)
        if dlg.ShowModal() != wx.ID_OK:
            dlg.Destroy()
            self._announce("New label cancelled.")
            return
        name, color, description = dlg.values()
        dlg.Destroy()
        self._announce(f"Creating label '{name}'…")

        def worker() -> None:
            try:
                create_label(self.repo, name, color, description)
                wx.CallAfter(self._on_label_action_done, f"Created label '{name}'")
            except GhError as exc:
                wx.CallAfter(
                    self._on_action_error, f"Error creating label '{name}': {exc}"
                )

        threading.Thread(target=worker, daemon=True).start()

    def _do_delete_label(self) -> None:
        """Delete the focused label (Delete in the Labels view, or the File menu)."""
        if self.view_mode != VIEW_LABELS:
            self._announce("Switch to the Labels view to delete a label (Ctrl+8).")
            return
        item = self._focused_item()
        if not isinstance(item, Label):
            self._announce("Select a label first.")
            return
        confirm = wx.MessageBox(
            f"Delete the label '{item.name}'?\n\n"
            f"{item.description or '(no description)'}\n\n"
            "It will be removed from every issue and pull request that carries "
            "it. This cannot be undone.",
            "Confirm Delete Label",
            wx.YES_NO | wx.ICON_WARNING,
            self,
        )
        if confirm != wx.YES:
            return
        name = item.name
        self._announce(f"Deleting label '{name}'…")

        def worker() -> None:
            try:
                delete_label(self.repo, name)
                wx.CallAfter(self._on_label_action_done, f"Deleted label '{name}'")
            except GhError as exc:
                wx.CallAfter(
                    self._on_action_error, f"Error deleting label '{name}': {exc}"
                )

        threading.Thread(target=worker, daemon=True).start()

    def _on_label_action_done(self, msg: str) -> None:
        """Refresh the labels list after a create/delete.

        Separate from ``_on_action_done`` because that one refreshes whatever
        view is current, and a label can be created from anywhere via the File
        menu — refreshing the Releases list after creating a label would be a
        surprise, and would hide the label that was just made.
        """
        self._announce(f"{msg}. Refreshing labels…")
        if self.view_mode == VIEW_LABELS:
            self._load_items()
        else:
            self._switch_view(VIEW_LABELS)

    def _do_delete_run(self) -> None:
        """Delete the focused workflow run (Delete key in Workflow view)."""
        item = self._focused_item()
        if not item or not isinstance(item, WorkflowRun):
            return
        confirm = wx.MessageBox(
            f"Delete workflow run #{item.run_number}?\n\n{item.name} "
            f"({item.conclusion or item.status} on {item.branch})\n\n"
            "This cannot be undone.",
            "Confirm Delete Run",
            wx.YES_NO | wx.ICON_WARNING,
            self,
        )
        if confirm != wx.YES:
            return
        self._announce(f"Deleting run #{item.run_number}…")

        run_id = item.run_id
        run_number = item.run_number

        def worker() -> None:
            try:
                delete_workflow_run(self.repo, run_id)
                wx.CallAfter(self._on_action_done, f"Deleted run #{run_number}")
            except GhError as exc:
                wx.CallAfter(self._on_action_error, f"Error deleting run #{run_number}: {exc}")

        threading.Thread(target=worker, daemon=True).start()


# ── Entry point ────────────────────────────────────────────────────────


def auto_update_setting() -> bool:
    """Help > Automatic Updates, read before Velopack's hooks run. Anything
    going wrong reading it (no settings folder yet, one that can't be
    written) means on: the install and uninstall hooks must never fail here."""
    try:
        return settings.load_auto_update()
    except Exception:  # noqa: BLE001
        return True


def main() -> None:
    # The update log first, so a failure in Velopack's hooks is written down.
    updater.configure_logging(debug="--debug" in sys.argv[1:])
    # Whatever stops GHManage, in the log as well as in the packaged build's
    # "Unhandled exception in script" box (#142); launch.py logs a failure
    # before this, while the modules are imported.
    try:
        app = _start()
    except BaseException as exc:
        bugreport.record_fatal(exc, "starting GHManage")
        raise
    try:
        app.MainLoop()
    except BaseException as exc:
        bugreport.record_fatal(exc, "running GHManage")
        raise


def _start() -> "wx.App":
    """Everything up to the window being open; main() runs the app."""
    # Must run before argparse: Velopack relaunches the app with its own hook
    # arguments during install/update/uninstall, and this handles and exits.
    updater.bootstrap(auto_apply=auto_update_setting())

    parser = argparse.ArgumentParser(
        description="GUI viewer and manager for GitHub issues and pull requests.",
        # No shortened options: --debug is read whole in main(), before this.
        allow_abbrev=False,
    )
    parser.add_argument(
        "--repo",
        metavar="OWNER/NAME",
        default=None,
        help="GitHub repository (owner/name). Skips the repo chooser.",
    )
    parser.add_argument(
        "--update-feed",
        metavar="DIR",
        default=None,
        help="Check this local folder of vpk output for updates instead of "
             "GitHub Releases (for testing the update cycle offline).",
    )
    parser.add_argument(
        "--version",
        action="version",
        version=f"GHManage {APP_VERSION}",
    )
    parser.add_argument(
        "--debug",
        action="store_true",
        help="Write verbose update logging to the update log.",
    )
    args = parser.parse_args()  # --debug was read before bootstrap, in main

    service = updater.UpdateService(APP_VERSION, feed=args.update_feed)

    # The last run's log is read before this run writes to it, so a crash
    # report carries the lines that led up to the crash.
    crashed = bugreport.begin_run()
    crash_attachments = (bugreport.crash_attachment() + bugreport.log_attachment()
                         if crashed else [])
    bugreport.configure_log()
    bugreport.install_handlers()
    bugreport.log.info("GHManage %s started", APP_VERSION)

    app = wx.App(False)
    frame = GhViewerFrame(repo=args.repo, update_service=service)
    if crashed:
        wx.CallAfter(frame.offer_crash_report, crash_attachments)
    return app


if __name__ == "__main__":
    main()