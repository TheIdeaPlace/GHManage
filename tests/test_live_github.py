"""Checks against the real GitHub API, for what fakes can't settle.

Skipped unless GHMANAGE_LIVE_GITHUB=1, and then gh must be signed in (in CI,
GH_TOKEN set to the workflow's token). The live-github workflow runs these.
They only read public repositories.

Every other test fakes gh, so a query GitHub would reject, or a field it
fills differently from what the fakes assume, passes there. These ask
GitHub itself.
"""

from __future__ import annotations

import os
import time

import pytest

import gh_data
import gh_http

pytestmark = pytest.mark.skipif(
    os.environ.get("GHMANAGE_LIVE_GITHUB") != "1",
    reason="talks to GitHub; set GHMANAGE_LIVE_GITHUB=1 to run",
)

# Busy, public, and with plenty of branches.
BUSY_REPO = os.environ.get("GHMANAGE_LIVE_REPO", "cli/cli")


@pytest.fixture(autouse=True)
def real_gh(monkeypatch, real_run_gh, real_graphql, real_transport, real_read_token):
    """Undo conftest's fakes: these tests are about the real thing, sent
    the way the app sends it (gh_http directly, gh for the rest)."""
    monkeypatch.setattr(gh_data, "_run_gh", real_run_gh)
    monkeypatch.setattr(gh_data, "_graphql", real_graphql)
    monkeypatch.setattr(gh_http, "_transport", real_transport)
    monkeypatch.setattr(gh_http, "_read_token", real_read_token)
    monkeypatch.delenv("GHMANAGE_TRANSPORT", raising=False)


def _through_gh(monkeypatch, fn):
    """``fn()`` with every call sent through gh instead."""
    monkeypatch.setenv("GHMANAGE_TRANSPORT", "gh")
    try:
        return fn()
    finally:
        monkeypatch.delenv("GHMANAGE_TRANSPORT", raising=False)


def _error_of(fn) -> str:
    try:
        fn()
    except gh_data.GhError as exc:
        return str(exc)
    raise AssertionError("expected an error")


# Direct and through gh must agree: callers read gh's output and error text.
_SAME_CALLS = [
    ["api", f"repos/{BUSY_REPO}", "--silent"],
    ["api", f"repos/{BUSY_REPO}/releases?per_page=3"],
    ["api", "-X", "GET", "search/issues", "-f", f"q=repo:{BUSY_REPO} is:issue",
     "-f", "per_page=2"],
]


@pytest.mark.parametrize("args", _SAME_CALLS, ids=lambda a: a[-1][:40])
def test_direct_reply_matches_gh(monkeypatch, args):
    import json
    direct = gh_data._run_gh(args)
    via_gh = _through_gh(monkeypatch, lambda: gh_data._run_gh(args))
    if not direct.strip():
        assert not via_gh.strip()
        return
    a, b = json.loads(direct), json.loads(via_gh)
    if isinstance(a, dict) and "total_count" in a:     # search: counts drift by the second
        assert a.keys() == b.keys() and len(a["items"]) == len(b["items"])
    else:
        assert type(a) is type(b) and len(a) == len(b)
        if isinstance(a, list):
            assert [r.get("id") for r in a] == [r.get("id") for r in b]


@pytest.mark.parametrize("args", [
    ["api", "repos/kellylford/this-repository-does-not-exist-146"],
    ["api", "-X", "GET", "search/issues", "-f", "q="],
], ids=["404", "422"])
def test_direct_error_text_matches_gh(monkeypatch, args):
    direct = _error_of(lambda: gh_data._run_gh(args))
    via_gh = _through_gh(monkeypatch, lambda: _error_of(lambda: gh_data._run_gh(args)))
    assert direct == via_gh


def test_direct_include_headers_read_like_gh(monkeypatch):
    # `-i` output is split on the first blank line and read for Link.
    args = ["api", "-i", f"repos/{BUSY_REPO}/commits?per_page=1"]
    for raw in (gh_data._run_gh(args), _through_gh(monkeypatch, lambda: gh_data._run_gh(args))):
        head, blank, body = raw.replace("\r\n", "\n").partition("\n\n")
        assert blank and head.startswith("HTTP/")
        assert any(l.lower().startswith("link:") and 'rel="next"' in l for l in head.splitlines())
        assert body.lstrip().startswith("[")


def test_direct_graphql_matches_gh(monkeypatch):
    query = "query($o: String!, $n: String!) { repository(owner: $o, name: $n) { nameWithOwner } }"
    owner, name = BUSY_REPO.split("/")
    direct = gh_data._graphql(query, {"o": owner, "n": name})
    via_gh = _through_gh(monkeypatch, lambda: gh_data._graphql(query, {"o": owner, "n": name}))
    assert direct == via_gh
    # A partial reply: data for what resolved, errors for what didn't.
    bad = "{ a: repository(owner: \"cli\", name: \"cli\") { name } b: repository(owner: \"cli\", name: \"no-such-repo-146\") { name } }"
    direct = gh_data._graphql(bad)
    via_gh = _through_gh(monkeypatch, lambda: gh_data._graphql(bad))
    assert direct["data"]["a"] == via_gh["data"]["a"] == {"name": "cli"}
    assert direct["errors"] and via_gh["errors"]


def _graphql_default_branch(repo: str) -> str:
    owner, name = repo.split("/", 1)
    node = gh_data._graphql_repository(gh_data._graphql(
        f'{{ repository(owner: "{owner}", name: "{name}") {{ defaultBranchRef {{ name }} }} }}'
    ))
    return node["defaultBranchRef"]["name"]


def test_default_branch_matches_graphql():
    rest = gh_data.fetch_default_branch(BUSY_REPO)
    assert rest and rest == _graphql_default_branch(BUSY_REPO)


def test_one_branch_commits_name_the_default_branch():
    commits = gh_data.fetch_commits(BUSY_REPO, limit=5)
    assert len(commits) == 5
    default = gh_data.fetch_default_branch(BUSY_REPO)
    assert all(c.branches == [default] for c in commits)


def test_tag_commit_date_does_not_order_branches():
    """Why fetch_all_branch_commits sorts branches itself: ordering refs by
    TAG_COMMIT_DATE, documented only for tags, leaves branches unsorted.
    Reported, not asserted: whether a page happens to come out sorted
    depends on the repository, and a GitHub fix shouldn't turn a PR red."""
    owner, name = "cli", "cli"   # where it was seen, whatever repo is being checked
    node = gh_data._graphql_repository(gh_data._graphql(
        f'{{ repository(owner: "{owner}", name: "{name}") {{ '
        'refs(refPrefix: "refs/heads/", first: 30, '
        "orderBy: {field: TAG_COMMIT_DATE, direction: DESC}) "
        "{ nodes { name target { ... on Commit { committedDate } } } } } }"
    ))
    dates = [r["target"]["committedDate"] for r in node["refs"]["nodes"]]
    assert len(dates) > 1
    if dates == sorted(dates, reverse=True):
        print("\nTAG_COMMIT_DATE now sorts branches: GitHub could order them for us")
    else:
        print("\nTAG_COMMIT_DATE still leaves branches unsorted")


def test_all_branches_reaches_the_newest_work():
    """The newest commit on any branch is at least as new as the default
    branch's, and the list draws on recently active branches."""
    commits, _ = gh_data.fetch_all_branch_commits(BUSY_REPO, limit=100)
    newest_default = gh_data.fetch_commits(BUSY_REPO, limit=1)[0].date
    assert commits[0].date >= newest_default
    print(f"\nnewest anywhere {commits[0].date} on {commits[0].branches}, "
          f"newest on the default branch {newest_default}")


def test_all_branches_against_github():
    started = time.monotonic()
    commits, unread = gh_data.fetch_all_branch_commits(BUSY_REPO, limit=100)
    took = time.monotonic() - started
    branches = {b for c in commits for b in c.branches}
    print(f"\n{len(commits)} commits from {len(branches)} branches in {took:.1f}s, "
          f"{unread} branches unread")
    assert unread == 0
    assert len(commits) == 100
    assert [c.date for c in commits] == sorted((c.date for c in commits), reverse=True)
    assert all(c.date.endswith("Z") and len(c.date) == 20 for c in commits)
    assert all(c.message and c.author and c.url and len(c.sha) == 40 for c in commits)
    assert all(c.branches for c in commits)
    assert len(commits) == len({c.sha for c in commits})
    default = gh_data.fetch_default_branch(BUSY_REPO)
    # The default branch leads any commit's list it is in
    assert all(c.branches[0] == default for c in commits if default in c.branches)
    assert len(branches) > 1
    assert took < 60


def test_all_branches_reads_a_second_page():
    commits, unread = gh_data.fetch_all_branch_commits(BUSY_REPO, limit=200)
    print(f"\nView More: {len(commits)} commits, {unread} branches unread")
    assert unread == 0 and len(commits) == 200


def test_how_many_one_branch_returns_past_100():
    """Not a pass/fail on this change: records whether View More on a single
    branch can get past 100, which REST's per_page may cap."""
    commits = gh_data.fetch_commits(BUSY_REPO, limit=200)
    print(f"\nOne branch, asked for 200: got {len(commits)}")
    assert commits


# ── Replies shaped in Python, not by jq (#146): every field arrives ─────
#
# The fakes give GitHub's shape as the tests' authors understood it; these
# check GitHub's actual replies fill every field the views show.


def test_commits_are_shaped_from_real_replies():
    commits = gh_data.fetch_commits(BUSY_REPO, limit=5)
    assert len(commits) == 5
    assert all(c.message and c.author and c.date and c.url and len(c.sha) == 40 for c in commits)
    detail = gh_data.fetch_commit_detail(BUSY_REPO, commits[0].sha)
    assert detail.sha == commits[0].sha and detail.message and detail.author
    assert isinstance(detail.additions, int) and isinstance(detail.files, list)
    assert all(set(f) == {"filename", "status", "additions", "deletions"} for f in detail.files)


def test_releases_and_assets_are_shaped_from_real_replies():
    releases = gh_data.fetch_releases(BUSY_REPO, limit=3)
    assert releases and all(r.tag and r.url and r.created_at and r.id for r in releases)
    with_assets = [r for r in releases if r.assets]
    assert with_assets, "cli/cli releases carry assets"
    a = with_assets[0].assets[0]
    assert a.name and a.url and a.size_bytes > 0 and a.download_count >= 0
    again = gh_data.fetch_release_assets(BUSY_REPO, with_assets[0].id, with_assets[0].tag)
    assert {x.name for x in again} == {x.name for x in with_assets[0].assets}


def test_tags_runs_and_workflows_are_shaped_from_real_replies():
    tags = gh_data.fetch_tags(BUSY_REPO, limit=3)
    assert tags and all(t.name and len(t.commit_sha) == 8 for t in tags)
    runs = gh_data.fetch_workflow_runs(BUSY_REPO, limit=5)
    assert runs and all(r.name and r.status and r.created_at and r.url and r.run_id for r in runs)
    workflows = gh_data.fetch_workflows(BUSY_REPO)
    # An old workflow GitHub still lists can have no path (cli/cli's disabled "Go").
    assert workflows and all(w.id and w.name and w.url for w in workflows)
    assert any((w.path or "").startswith(".github/workflows/") for w in workflows)


def test_readme_and_who_is_signed_in_from_real_replies(monkeypatch):
    assert gh_data.fetch_readme_path(BUSY_REPO)
    monkeypatch.setattr(gh_data, "_login", None)
    if os.environ.get("GITHUB_ACTIONS"):
        # The workflow's own token is no user: GitHub refuses `user` (403
        # "Resource not accessible by integration"). That must still come
        # back as a GhError in gh's words, not some other exception.
        with pytest.raises(gh_data.GhError, match=r"\(HTTP 403\)"):
            gh_data.current_login()
    else:
        assert gh_data.current_login()


def test_the_shaped_calls_go_direct_against_real_replies(monkeypatch):
    # The fallback to gh happens inside _run_gh, so watch for gh processes
    # themselves: reading the token may start one; no `gh api` may.
    import subprocess
    started = []
    real_run = subprocess.run

    def watch(cmd, *a, **kw):
        started.append(list(cmd))
        return real_run(cmd, *a, **kw)
    monkeypatch.setattr(subprocess, "run", watch)

    commits = gh_data.fetch_commits(BUSY_REPO, limit=2)
    gh_data.fetch_commit_files(BUSY_REPO, commits[0].sha)
    gh_data.fetch_releases(BUSY_REPO, limit=2)
    gh_data.fetch_tags(BUSY_REPO, limit=2)
    runs = gh_data.fetch_workflow_runs(BUSY_REPO, limit=5)
    gh_data.fetch_run_artifacts(BUSY_REPO, runs[0].run_id)
    gh_data.fetch_workflows(BUSY_REPO)
    gh_data.fetch_environments(BUSY_REPO)
    default = gh_data.fetch_default_branch(BUSY_REPO)
    result = gh_data.fetch_compare(BUSY_REPO, f"{default}~3", default)
    assert gh_data.is_branch(BUSY_REPO, default) is True

    gh_api = [c for c in started if "api" in c[1:2]]
    assert gh_api == [], f"these still ran gh: {gh_api}"
    # The comparison really came back shaped. ~3 is three first-parent steps,
    # so merges bring more commits than that; none behind, each one listed.
    assert result.ahead_by >= 3 and result.behind_by == 0
    assert len(result.commits) == min(result.ahead_by, gh_data.COMPARE_MAX_COMMITS)
    assert all(c.message and c.author for c in result.commits)
