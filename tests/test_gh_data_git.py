"""Branches, commits, tags, releases, workflows and compare — the `gh api` views."""

from __future__ import annotations

import pytest

import gh_data
from gh_data import GhError


def test_api_substitutes_repo_into_endpoint(fake_gh):
    fake_gh.route("api", "[]")
    gh_data._api(["repos/{owner}/{repo}/tags", "-q", "."], "o/r")
    assert fake_gh.calls[-1] == ["api", "repos/o/r/tags", "-q", "."]


def test_api_without_repo_leaves_placeholders_for_gh(fake_gh):
    fake_gh.route("api", "[]")
    gh_data._api(["repos/{owner}/{repo}/tags"], None)
    assert fake_gh.calls[-1] == ["api", "repos/{owner}/{repo}/tags"]


def _rest_commit(sha, message="m", author="A", date="d", url="", **more):
    """A commit as GitHub's REST API gives it."""
    return {"sha": sha, "html_url": url, "commit": {
        "message": message, "author": {"name": author, "date": date}}, **more}


# The repository itself, as `gh api repos/o/r` gives it: only the default branch is read.
_REPO_ROUTE = "api repos/o/r$"
_REPO = {"full_name": "o/r", "default_branch": "main", "permissions": {"push": True}}


def test_api_json_empty_output_is_empty_list(fake_gh):
    fake_gh.route("api", "  ")
    assert gh_data._api_json(["x"], "o/r") == []


# ── Branches ───────────────────────────────────────────────────────────


def test_fetch_branches_joins_commit_info_in_order(fake_gh):
    fake_gh.route("/branches", [
        {"name": "main", "commit": {"sha": "a" * 40}, "protected": True},
        {"name": "dev", "commit": {"sha": "b" * 40}},
        {"name": "orphan", "commit": {"sha": ""}},
    ])
    fake_gh.route("commits/" + "a" * 40, _rest_commit("a" * 40, "main tip", "A", "2026-01-01"))
    fake_gh.route("commits/" + "b" * 40, GhError("gone"))
    main, dev, orphan = gh_data.fetch_branches("o/r")
    assert (main.name, main.commit_sha, main.commit_message, main.protected) == (
        "main", "a" * 8, "main tip", True)
    assert main.url == "https://github.com/o/r/tree/main"
    # A failed commit lookup leaves the branch listed, just without details
    assert dev.commit_message == "" and dev.commit_sha == "b" * 8
    assert orphan.commit_sha == ""
    # No lookup is made for a branch without a sha
    assert len(fake_gh.called_with("/commits/")) == 2


def test_fetch_branches_without_repo_has_no_url(fake_gh):
    fake_gh.route("/branches", [{"name": "main", "commit": {"sha": ""}}])
    [b] = gh_data.fetch_branches(None)
    assert b.url == ""


def test_fetch_branches_reads_every_page(fake_gh):
    # More than a page of branches used to fail to load at all: `--paginate
    # -q` printed one array per page, which isn't one JSON document.
    first = [{"name": f"b{i}", "commit": {"sha": ""}} for i in range(100)]
    fake_gh.route("branches?per_page=100&page=1", first)
    fake_gh.route("branches?per_page=100&page=2",
                  [{"name": "last", "commit": {"sha": ""}, "protected": True}])
    branches = gh_data.fetch_branches("o/r", 150)
    assert len(branches) == 101
    assert (branches[-1].name, branches[-1].protected) == ("last", True)
    assert fake_gh.calls[0] == ["api", "repos/o/r/branches?per_page=100&page=1"]


def test_fetch_branches_stops_at_the_limit(fake_gh):
    fake_gh.route("branches?per_page=100&page=1",
                  [{"name": f"b{i}", "commit": {"sha": ""}} for i in range(100)])
    assert len(gh_data.fetch_branches("o/r", 100)) == 100
    assert len(fake_gh.calls) == 1


def test_fetch_branches_without_repo_leaves_placeholders_for_gh(fake_gh):
    fake_gh.route("/branches", [])
    gh_data.fetch_branches(None)
    assert fake_gh.calls[0] == ["api", "repos/{owner}/{repo}/branches?per_page=100&page=1"]


def test_branch_names_need_no_commit_lookups(fake_gh):
    fake_gh.route("/branches", [{"name": "main", "commit": {"sha": "a" * 40}},
                                {"name": "dev", "commit": {"sha": "b" * 40}}])
    assert gh_data.fetch_branch_names("o/r") == ["main", "dev"]
    assert fake_gh.called_with("/commits/") == []


def test_fetch_branches_non_list_is_empty(fake_gh):
    fake_gh.route("/branches", {"message": "weird"})
    assert gh_data.fetch_branches("o/r") == []


def test_branch_row_truncates_message():
    b = gh_data.Branch("x", "sha", "m" * 100, "who", "2026-01-02T00:00:00Z", ahead=2)
    row = b.to_row(["last commit", "date", "ahead", "behind"])
    assert len(row["last commit"]) == 60
    assert row["date"] == "2026-01-02"
    assert row["ahead"] == "2" and row["behind"] == ""


# ── Commits ────────────────────────────────────────────────────────────


@pytest.mark.parametrize("branch, endpoint", [
    ("", "repos/o/r/commits?per_page=20"),
    ("dev", "repos/o/r/commits?sha=dev&per_page=20"),
])
def test_fetch_commits_endpoint(fake_gh, branch, endpoint):
    fake_gh.route("commits", [])
    gh_data.fetch_commits("o/r", branch=branch, limit=20)
    assert fake_gh.calls[-1][1] == endpoint


def test_fetch_commits_keeps_first_line_only(fake_gh):
    fake_gh.route(_REPO_ROUTE, _REPO)
    fake_gh.route("commits", [_rest_commit("c" * 40, "Subject\n\nBody", "A", "d", "https://x")])
    [c] = gh_data.fetch_commits("o/r")
    assert c.message == "Subject" and c.short_sha == "c" * 8 and c.url == "https://x"
    assert (c.author, c.date) == ("A", "d")


def test_fetch_commits_names_the_branch(fake_gh):
    fake_gh.route(_REPO_ROUTE, _REPO)
    fake_gh.route("commits", [_rest_commit("c" * 40)])
    [c] = gh_data.fetch_commits("o/r")
    assert c.branches == ["main"]
    [c] = gh_data.fetch_commits("o/r", branch="dev")
    assert c.branches == ["dev"]
    # The default branch is only looked up when no branch was asked for
    assert len(fake_gh.called_with(_REPO_ROUTE)) == 1


def test_fetch_commits_default_branch_lookup_failing_leaves_it_blank(fake_gh):
    fake_gh.route(_REPO_ROUTE, GhError("nope"))
    fake_gh.route("commits", [_rest_commit("c" * 40)])
    [c] = gh_data.fetch_commits("o/r")
    assert c.branches == []


def test_fetch_commits_tolerates_a_commit_without_its_details(fake_gh):
    # jq read a missing .commit.author.name as null; so does the shaping.
    fake_gh.route(_REPO_ROUTE, _REPO)
    fake_gh.route("commits", [{"sha": "c" * 40, "commit": None}, "not a commit"])
    [c] = gh_data.fetch_commits("o/r")
    assert c.short_sha == "c" * 8 and c.message == ""


def test_fetch_commit_detail(fake_gh):
    fake_gh.route("commits/abc", _rest_commit(
        "abcdef0123", "M\n\nfull", "A", "d", "https://c",
        stats={"additions": 3, "deletions": 1, "total": 4},
        files=[{"filename": "a", "status": "added", "additions": 3, "deletions": 0,
                "patch": "@@ -0,0 +1 @@"},
               {"filename": "b", "status": "modified", "additions": 0, "deletions": 1}]))
    c = gh_data.fetch_commit_detail("o/r", "abc")
    assert c.message == "M\n\nfull"          # detail keeps the whole message
    assert c.short_sha == "abcdef01" and c.files_changed == 2
    assert (c.additions, c.deletions, c.author, c.url) == (3, 1, "A", "https://c")
    # Only the four fields the filter kept: no patch text riding along
    assert c.files[0] == {"filename": "a", "status": "added", "additions": 3, "deletions": 0}


def test_fetch_commit_detail_bad_payload(fake_gh):
    fake_gh.route("commits/abc", [])
    c = gh_data.fetch_commit_detail("o/r", "abc")
    assert c.sha == "abc" and c.message == ""


def test_commit_row():
    c = gh_data.Commit("s", "short", "msg", "me", "2026-03-04T00:00Z", additions=0, deletions=0)
    assert c.to_row(["sha", "+/-", "files"]) == {"sha": "short", "+/-": "", "files": ""}
    c.additions, c.files_changed = 4, 2
    assert c.to_row(["+/-", "files"]) == {"+/-": "+4/-0", "files": "2"}
    c.branches = ["main"]
    assert c.to_row(["branch"]) == {"branch": "main"}


@pytest.mark.parametrize("branches, shown", [
    ([], ""),
    (["main", "a", "b", "c"], "main, a, b, c"),        # one more would just say "and 1 more"
    (["main", "a", "b", "c", "d"], "main, a, b and 2 more"),
])
def test_branch_summary(branches, shown):
    assert gh_data.branch_summary(branches) == shown


# ── Commits on all branches ────────────────────────────────────────────


def _node(sha, date, msg="m"):
    return {"oid": sha, "message": msg, "url": f"u/{sha}",
            "authoredDate": date, "author": {"name": "A"}}


class FakeGraphql:
    """Stands in for ``_graphql``: the branch list, then each branch's history."""

    def __init__(self, names, default, history, fail=(), tips=None, page=100):
        self.names, self.default, self.history, self.fail = names, default, history, fail
        self.tips = tips or {}       # branch -> its latest commit's date
        self.page = page
        self.queries: list[str] = []

    def __call__(self, query):
        self.queries.append(query)
        if "refs(" in query:
            import re
            cursor = re.search(r'after: "(\d+)"', query)
            start = int(cursor.group(1)) if cursor else 0
            names = self.names[start:start + self.page]
            more = start + self.page < len(self.names)
            return {"data": {"repository": {
                "defaultBranchRef": {"name": self.default},
                "refs": {
                    "pageInfo": {"hasNextPage": more, "endCursor": str(start + self.page)},
                    "nodes": [{"name": n, "target": {"committedDate": self.tips.get(n, "")}}
                              for n in names]}}}}
        repo = {}
        for i, name in enumerate(self._asked(query)):
            if name in self.fail:
                raise GhError("timed out")
            if name in self.history:
                repo[f"b{i}"] = {"target": {"history": {"nodes": self.history[name]}}}
            else:
                repo[f"b{i}"] = None   # gone, or an error in that part of the reply
        return {"data": {"repository": repo}}

    @staticmethod
    def _asked(query):
        import re
        return re.findall(r'qualifiedName: "refs/heads/([^"]+)"', query)


def test_all_branches_merges_and_names_every_branch(monkeypatch):
    shared, old = _node("s" * 40, "2026-01-02T00:00:00Z"), _node("o" * 40, "2026-01-01T00:00:00Z")
    fake = FakeGraphql(["dev", "main"], "main", {
        "main": [shared, old],
        "dev": [_node("d" * 40, "2026-01-03T00:00:00Z", "Dev work"), shared],
    })
    monkeypatch.setattr(gh_data, "_graphql", fake)
    commits, unread = gh_data.fetch_all_branch_commits("o/r", limit=50)
    assert unread == 0
    # Each commit once, newest first
    assert [c.sha[0] for c in commits] == ["d", "s", "o"]
    dev, both, main_only = commits
    assert dev.branches == ["dev"] and dev.message == "Dev work" and dev.short_sha == "d" * 8
    # The default branch leads, though dev was committed to more recently
    assert both.branches == ["main", "dev"]
    assert main_only.branches == ["main"]
    assert all("history(first: 50)" in q for q in fake.queries[1:])


def test_all_branches_asks_for_at_most_a_page_of_history(monkeypatch):
    fake = FakeGraphql(["main"], "main", {"main": []})
    monkeypatch.setattr(gh_data, "_graphql", fake)
    gh_data.fetch_all_branch_commits("o/r", limit=300)
    assert "history(first: 100)" in fake.queries[1]


def test_all_branches_splits_branches_across_queries(monkeypatch):
    names = [f"b{i}" for i in range(45)]
    fake = FakeGraphql(names, "b0", {n: [_node(f"{i:040d}", "2026-01-01T00:00:00Z")]
                                     for i, n in enumerate(names)})
    monkeypatch.setattr(gh_data, "_graphql", fake)
    commits, _ = gh_data.fetch_all_branch_commits("o/r")
    assert len(commits) == 45
    asked = [FakeGraphql._asked(q) for q in fake.queries[1:]]
    assert sorted(len(a) for a in asked) == [5, 20, 20]


def test_all_branches_keeps_what_it_got_when_some_fail(monkeypatch):
    names = [f"b{i}" for i in range(25)]   # two queries: b0..b19, b20..b24
    fake = FakeGraphql(names, "b0", {"b0": [_node("a" * 40, "2026-01-01T00:00:00Z")]},
                       fail={"b20"})
    monkeypatch.setattr(gh_data, "_graphql", fake)
    [c], unread = gh_data.fetch_all_branch_commits("o/r")
    assert c.branches == ["b0"]
    # b20..b24 failed together; b1..b19 were read and had no commits, but
    # their parts of the reply were null, so they count as not read either
    assert unread == 24


def test_all_branches_raises_when_every_query_fails(monkeypatch):
    fake = FakeGraphql(["main"], "main", {}, fail={"main"})
    monkeypatch.setattr(gh_data, "_graphql", fake)
    with pytest.raises(GhError, match="timed out"):
        gh_data.fetch_all_branch_commits("o/r")


def test_all_branches_reports_github_error(monkeypatch):
    monkeypatch.setattr(gh_data, "_graphql", lambda q: {
        "data": {"repository": None},
        "errors": [{"message": "Could not resolve to a Repository"}]})
    with pytest.raises(GhError, match="Could not resolve"):
        gh_data.fetch_all_branch_commits("o/r")


def test_all_branches_with_no_branches_is_empty(monkeypatch):
    fake = FakeGraphql([], "", {})
    monkeypatch.setattr(gh_data, "_graphql", fake)
    assert gh_data.fetch_all_branch_commits("o/r") == ([], 0)
    assert len(fake.queries) == 1


def test_all_branches_quotes_names_into_the_query(monkeypatch):
    fake = FakeGraphql(['we"ird'], "", {})
    monkeypatch.setattr(gh_data, "_graphql", fake)
    gh_data.fetch_all_branch_commits('o/r')
    assert 'qualifiedName: "refs/heads/we\\"ird"' in fake.queries[1]


# ── Tags ───────────────────────────────────────────────────────────────


def test_fetch_tags(fake_gh):
    fake_gh.route("tags", [{"name": "v1.0", "commit": {"sha": "d" * 40, "url": "https://api"},
                            "zipball_url": "https://zip", "node_id": "x"}])
    [t] = gh_data.fetch_tags("o/r")
    assert (t.name, t.commit_sha) == ("v1.0", "d" * 8)
    assert t.url == "https://github.com/o/r/releases/tag/v1.0"


# ── Releases and assets ────────────────────────────────────────────────


@pytest.mark.parametrize("size, text", [
    (0, "0 B"),
    (1023, "1023 B"),
    (1024, "1.0 KB"),
    (1536, "1.5 KB"),
    (5 * 1024 ** 2, "5.0 MB"),
    (3 * 1024 ** 3, "3.0 GB"),
    (2048 * 1024 ** 3, "2048.0 GB"),     # GB is the ceiling
])
def test_size_human(size, text):
    assert gh_data._size_human(size) == text


def _asset(name, downloads, size=100):
    """A release asset as GitHub's REST API gives it."""
    return {"id": hash(name) % 1000, "name": name, "size": size, "download_count": downloads,
            "updated_at": "2026-01-01T00:00:00Z", "browser_download_url": f"https://dl/{name}",
            "content_type": "application/octet-stream", "state": "uploaded"}


def test_fetch_releases_with_assets(fake_gh):
    fake_gh.route("releases", [{
        "tag_name": "v1", "name": "One", "draft": False, "prerelease": True,
        "created_at": "2026-01-01", "html_url": "https://rel", "body": None, "id": 42,
        "assets": [_asset("a.exe", 10), _asset("b.zip", 5)],
    }])
    [rel] = gh_data.fetch_releases("o/r")
    assert rel.body == "" and rel.id == 42 and rel.prerelease
    assert (rel.tag, rel.created_at, rel.url) == ("v1", "2026-01-01", "https://rel")
    assert rel.assets[0].url == "https://dl/a.exe"
    assert rel.downloads == 15
    assert [a.release_tag for a in rel.assets] == ["v1", "v1"]
    assert gh_data.total_downloads([rel, rel]) == 30


def test_parse_assets_skips_junk_and_nulls():
    assets = gh_data._parse_assets([_asset("x", None, size=None), "junk", None])
    assert len(assets) == 1
    assert assets[0].download_count == 0 and assets[0].size_bytes == 0
    assert gh_data._parse_assets(None) == []


def test_fetch_release_assets_most_downloaded_first(fake_gh):
    fake_gh.route("releases/7/assets", [_asset("low", 1), _asset("high", 99), _asset("mid", 50)])
    assets = gh_data.fetch_release_assets("o/r", 7, "v7")
    assert [a.name for a in assets] == ["high", "mid", "low"]
    assert all(a.release_tag == "v7" for a in assets)


def test_release_row():
    rel = gh_data.Release("v1", "One", draft=True, prerelease=False, created_at="2026-05-06T00:00Z",
                          assets=[gh_data.ReleaseAsset(1, "a", 1, 3, "")])
    assert rel.to_row(["draft", "date", "downloads", "assets"]) == {
        "draft": "Yes", "date": "2026-05-06", "downloads": "3", "assets": "1"}


# ── Workflows, runs, artifacts ─────────────────────────────────────────


def test_fetch_workflow_runs_null_conclusion_is_running(fake_gh):
    fake_gh.route("actions/runs", {"total_count": 1, "workflow_runs": [{
        "name": "CI", "status": "in_progress", "conclusion": None, "head_branch": "main",
        "event": "push", "created_at": "2026-01-01", "html_url": "https://run",
        "run_number": 12, "id": 999}]})
    [run] = gh_data.fetch_workflow_runs("o/r")
    assert run.conclusion == "" and run.run_id == 999
    assert (run.branch, run.created_at, run.url) == ("main", "2026-01-01", "https://run")
    assert run.to_row(["result", "#"]) == {"result": "(running)", "#": "12"}


def test_fetch_run_artifacts(fake_gh):
    fake_gh.route("runs/5/artifacts", {"total_count": 1, "artifacts": [{
        "id": 1, "name": "dist", "size_in_bytes": 2048, "expired": True,
        "created_at": "2026-01-01"}]})
    [art] = gh_data.fetch_run_artifacts("o/r", 5)
    assert art.run_id == 5 and art.size_human() == "2.0 KB" and art.created_at == "2026-01-01"
    assert art.to_row(["expired"]) == {"expired": "Yes"}


def test_download_artifact_and_delete_run_commands(fake_gh):
    fake_gh.route("run ", "")
    gh_data.download_artifact("o/r", 5, "dist", r"C:\out")
    gh_data.delete_workflow_run(None, 6)
    assert fake_gh.calls == [
        ["run", "download", "5", "-n", "dist", "-D", r"C:\out", "-R", "o/r"],
        ["run", "delete", "6"],
    ]


def test_fetch_workflows(fake_gh):
    fake_gh.route("actions/workflows", {"total_count": 1, "workflows": [{
        "id": 3, "name": "Build", "path": ".github/workflows/b.yml", "state": "active",
        "html_url": "https://wf", "url": "https://api/wf"}]})
    [wf] = gh_data.fetch_workflows("o/r")
    assert (wf.id, wf.path, wf.url) == (3, ".github/workflows/b.yml", "https://wf")


# ── Manual workflow runs ───────────────────────────────────────────────


@pytest.mark.parametrize("yaml_text, supported", [
    ("on: workflow_dispatch\n", True),
    ("on: [push, workflow_dispatch]\n", True),
    ("on: [push]\n", False),
    ("on:\n  push:\n  workflow_dispatch:\n", True),
    ("on:\n  push:\n    branches: [main]\n", False),
    ("just a string", False),
    ("on: [unclosed\n  workflow_dispatch", True),    # unparseable: substring fallback
])
def test_dispatch_support(yaml_text, supported):
    spec = gh_data._parse_dispatch_spec(yaml_text)
    assert spec.supports_dispatch is supported
    assert spec.inputs == []


def test_dispatch_inputs_are_parsed_as_text():
    spec = gh_data._parse_dispatch_spec("""
on:
  workflow_dispatch:
    inputs:
      level:
        type: choice
        description: "  Log level  "
        options: [info, 2, debug]
        default: info
        required: true
      dry_run:
        type: boolean
        default: false
      count:
        type: number
        default: 3
      plain:
      empty_default:
        default: null
""")
    by_name = {i.name: i for i in spec.inputs}
    assert list(by_name) == ["level", "dry_run", "count", "plain", "empty_default"]
    assert by_name["level"].options == ["info", "2", "debug"]
    assert by_name["level"].required is True
    assert by_name["level"].label == "Log level"
    assert by_name["dry_run"].default == "false"
    assert by_name["count"].default == "3"
    assert by_name["plain"].type == "string" and by_name["plain"].label == "plain"
    assert by_name["empty_default"].default == ""


def test_fetch_dispatch_spec_fills_environment_choices(fake_gh):
    fake_gh.route("contents/", "on:\n  workflow_dispatch:\n    inputs:\n      env:\n        type: environment\n")
    fake_gh.route("environments", {"total_count": 2, "environments": [{"name": "staging"}, {"name": "prod"}]})
    spec = gh_data.fetch_dispatch_spec("o/r", ".github/workflows/d.yml", ref="feature")
    assert spec.inputs[0].options == ["staging", "prod"]
    [contents_call] = fake_gh.called_with("contents/")
    assert contents_call[1].endswith("?ref=feature")


def test_fetch_dispatch_spec_quotes_the_branch(fake_gh):
    # & + # and spaces are legal in branch names and mean something in a query.
    fake_gh.route("contents/", "on:\n  workflow_dispatch:\n")
    gh_data.fetch_dispatch_spec("o/r", ".github/workflows/d.yml", ref="fix/a&b+c #2")
    [contents_call] = fake_gh.called_with("contents/")
    assert contents_call[1].endswith("?ref=fix%2Fa%26b%2Bc%20%232")


def test_fetch_dispatch_spec_skips_environment_lookup_when_not_needed(fake_gh):
    fake_gh.route("contents/", "on: workflow_dispatch\n")
    assert gh_data.workflow_supports_dispatch("o/r", "x.yml") is True
    assert fake_gh.called_with("environments") == []


def test_fetch_environments_unavailable_is_empty(fake_gh):
    fake_gh.route("environments", GhError("HTTP 404"))
    assert gh_data.fetch_environments("o/r") == []


def test_dispatch_workflow_sends_inputs(fake_gh):
    fake_gh.route("dispatches", "")
    gh_data.dispatch_workflow("o/r", 3, "main", {"level": "debug", "dry_run": "true"})
    call = fake_gh.calls[-1]
    assert "repos/o/r/actions/workflows/3/dispatches" in call
    fields = [call[i + 1] for i, a in enumerate(call) if a == "-f"]
    assert fields == ["ref=main", "inputs[level]=debug", "inputs[dry_run]=true"]


# ── Compare ────────────────────────────────────────────────────────────


def test_fetch_compare(fake_gh):
    fake_gh.route("pulls?", [])
    fake_gh.route("compare/main...dev", {
        "ahead_by": 2, "behind_by": 0, "html_url": "https://cmp",
        "commits": [_rest_commit("s", "Add it")],
        "files": [{"filename": "a.py", "status": "renamed", "additions": 1, "deletions": 0,
                   "patch": "@@", "previous_filename": "b.py", "blob_url": "https://blob",
                   "sha": "x"}]})
    result = gh_data.fetch_compare("o/r", "main", "dev")
    assert (result.ahead_by, result.behind_by, result.commits[0].sha) == (2, 0, "s")
    assert result.url == "https://cmp" and result.files[0].filename == "a.py"
    # The slash before "compare" is required — the API 404s without it
    assert fake_gh.calls[0][1] == "repos/o/r/compare/main...dev"


def test_fetch_compare_bad_payload(fake_gh):
    fake_gh.route("compare", [])
    result = gh_data.fetch_compare("o/r", "a", "b")
    assert result.loaded
    assert (result.ahead_by, result.behind_by) == (0, 0)


def test_all_branches_reads_every_branch_it_listed(monkeypatch):
    fake = FakeGraphql(["main", "dev"], "main", {"main": [], "dev": []})
    monkeypatch.setattr(gh_data, "_graphql", fake)
    assert gh_data.fetch_all_branch_commits("o/r") == ([], 0)


def test_all_branches_puts_dates_in_utc_and_sorts_by_them(monkeypatch):
    # 23:30 at -08:00 is 07:30 the next day in UTC: later than 06:00Z
    late = _node("l" * 40, "2026-01-01T23:30:00-08:00")
    early = _node("e" * 40, "2026-01-02T06:00:00Z")
    fake = FakeGraphql(["main"], "main", {"main": [early, late]})
    monkeypatch.setattr(gh_data, "_graphql", fake)
    commits, _ = gh_data.fetch_all_branch_commits("o/r")
    assert [c.date for c in commits] == ["2026-01-02T07:30:00Z", "2026-01-02T06:00:00Z"]


def test_all_branches_keeps_the_whole_message(monkeypatch):
    fake = FakeGraphql(["main"], "main", {"main": [
        _node("a" * 40, "2026-01-01T00:00:00Z", "Subject\n\nBody")]})
    monkeypatch.setattr(gh_data, "_graphql", fake)
    [c], _ = gh_data.fetch_all_branch_commits("o/r")
    assert c.message == "Subject\n\nBody"
    assert c.to_row(["message"]) == {"message": "Subject"}


def test_all_branches_reads_a_quiet_default_branch(monkeypatch):
    names = [f"b{i}" for i in range(100)]   # 100 busier branches, main not among them
    fake = FakeGraphql(names, "main", {n: [] for n in names + ["main"]})
    monkeypatch.setattr(gh_data, "_graphql", fake)
    gh_data.fetch_all_branch_commits("o/r")
    asked = [b for q in fake.queries[1:] for b in FakeGraphql._asked(q)]
    assert asked[0] == "main" and len(asked) == 100 and "b99" not in asked


def test_all_branches_keeps_the_newest_up_to_the_limit(monkeypatch):
    nodes = [_node(f"{i:040d}", f"2026-01-{i + 1:02d}T00:00:00Z") for i in range(30)]
    fake = FakeGraphql(["main", "dev"], "main", {"main": nodes[:15], "dev": nodes[15:]})
    monkeypatch.setattr(gh_data, "_graphql", fake)
    commits, _ = gh_data.fetch_all_branch_commits("o/r", limit=10)
    assert [c.date[:10] for c in commits] == [f"2026-01-{d:02d}" for d in range(30, 20, -1)]


def test_fetch_commits_refuses_all_branches():
    with pytest.raises(ValueError):
        gh_data.fetch_commits("o/r", branch=gh_data.ALL_BRANCHES)


def test_default_branch_is_looked_up_once_per_repo(fake_gh):
    fake_gh.route(_REPO_ROUTE, _REPO)
    fake_gh.route("commits", [_rest_commit("c" * 40)])
    gh_data.fetch_commits("o/r")
    gh_data.fetch_commits("o/r")
    assert len(fake_gh.called_with(_REPO_ROUTE)) == 1


def test_a_failed_default_branch_lookup_is_tried_again(fake_gh):
    fake_gh.route(_REPO_ROUTE, GhError("nope"))
    assert gh_data.fetch_default_branch("o/r") == ""
    assert gh_data.fetch_default_branch("o/r") == ""
    assert len(fake_gh.called_with(_REPO_ROUTE)) == 2


@pytest.mark.parametrize("reply", [{"default_branch": None}, {}, []])
def test_no_default_branch_in_the_reply_is_none(fake_gh, reply):
    # A missing default_branch is none, as it was with jq.
    fake_gh.route(_REPO_ROUTE, reply)
    assert gh_data.fetch_default_branch("o/r") == ""


# ── Every call that used a jq filter now goes direct (#146) ─────────────

_CONVERTED = {
    "commits": lambda: gh_data.fetch_commits("o/r"),
    "commit detail": lambda: gh_data.fetch_commit_detail("o/r", "abc"),
    "branch tip": lambda: gh_data._fetch_commit_info("o/r", "abc"),
    "default branch": lambda: gh_data.fetch_default_branch("o/r"),
    "tags": lambda: gh_data.fetch_tags("o/r"),
    "releases": lambda: gh_data.fetch_releases("o/r"),
    "release assets": lambda: gh_data.fetch_release_assets("o/r", 5, "v1"),
    "runs": lambda: gh_data.fetch_workflow_runs("o/r"),
    "artifacts": lambda: gh_data.fetch_run_artifacts("o/r", 5),
    "workflows": lambda: gh_data.fetch_workflows("o/r"),
    "environments": lambda: gh_data.fetch_environments("o/r"),
    "compare": lambda: gh_data.fetch_compare("o/r", "main", "dev"),
    "is_branch": lambda: gh_data.is_branch("o/r", "dev"),
    "commit files": lambda: gh_data.fetch_commit_files("o/r", "abc"),
    "readme": lambda: gh_data.fetch_readme_path("o/r"),
    "pages builds": lambda: gh_data.fetch_pages_builds("o/r"),
    "deployment state": lambda: gh_data._deployment_state("o/r", 1),
    "pages files": lambda: gh_data.fetch_pages_files(
        "o/r", gh_data.PagesSite(url="https://o.github.io/r", source_branch="main")),
    "can change items": lambda: gh_data.can_change_items("o/r"),
    "current login": lambda: gh_data.current_login(),
}


@pytest.mark.parametrize("name", list(_CONVERTED))
def test_converted_calls_are_ones_gh_http_sends_itself(fake_gh, name):
    # A call gh_http can't parse (a jq filter, a placeholder left in, an
    # unknown option) would quietly run gh again: slow, but no test fails.
    import gh_http

    def reply(args):
        if "compare/main...dev" in " ".join(args):
            return {"ahead_by": 1, "behind_by": 1, "commits": [], "files": []}  # asks both ways
        if args[1:2] == ["user"]:
            return {"login": "octo"}
        return {}
    fake_gh.route("api", reply)
    fake_gh.route("pulls?", [])
    _CONVERTED[name]()
    api_calls = [c for c in fake_gh.calls if c[0] == "api"]
    assert api_calls
    for call in api_calls:
        gh_http.parse(call, stdin="{}")   # raises Unsupported if gh would be needed


def _asked_branches(fake):
    return [b for q in fake.queries if "refs(" not in q for b in FakeGraphql._asked(q)]


def test_all_branches_reads_the_most_recently_committed_to(monkeypatch):
    names = [f"b{i:03d}" for i in range(250)]
    # Newest last by name, so taking them in GitHub's order would miss them
    tips = {n: f"2026-01-01T00:{i // 60:02d}:{i % 60:02d}Z" for i, n in enumerate(names)}
    fake = FakeGraphql(names, "b000", {n: [] for n in names}, tips=tips)
    monkeypatch.setattr(gh_data, "_graphql", fake)
    gh_data.fetch_all_branch_commits("o/r")
    assert sum("refs(" in q for q in fake.queries) == 3     # 250 names, 100 a page
    asked = _asked_branches(fake)
    assert asked[0] == "b000"                                 # the default, though oldest
    assert asked[1:3] == ["b249", "b248"] and len(asked) == 100
    assert "b150" not in asked


def test_all_branches_sorts_tips_in_any_offset(monkeypatch):
    tips = {"west": "2026-01-01T23:00:00-08:00",   # 07:00Z on the 2nd
            "utc": "2026-01-02T06:00:00Z"}
    fake = FakeGraphql(["utc", "west"], "", {"utc": [], "west": []}, tips=tips)
    monkeypatch.setattr(gh_data, "_graphql", fake)
    gh_data.fetch_all_branch_commits("o/r")
    assert _asked_branches(fake) == ["west", "utc"]


def test_all_branches_stops_listing_after_ten_pages(monkeypatch):
    names = [f"b{i:04d}" for i in range(1500)]
    fake = FakeGraphql(names, "", {}, page=100)
    monkeypatch.setattr(gh_data, "_graphql", fake)
    gh_data.fetch_all_branch_commits("o/r")
    assert sum("refs(" in q for q in fake.queries) == 10


def test_all_branches_keeps_the_branches_listed_before_a_page_fails(monkeypatch):
    names = [f"b{i:03d}" for i in range(150)]
    fake = FakeGraphql(names, "", {n: [] for n in names})

    def flaky(query):
        if 'after: "100"' in query:
            raise GhError("rate limited")
        return fake(query)

    monkeypatch.setattr(gh_data, "_graphql", flaky)
    assert gh_data.fetch_all_branch_commits("o/r") == ([], 0)
    assert len(_asked_branches(fake)) == 100


def test_all_branches_fails_when_no_branches_could_be_listed(monkeypatch):
    def failing(query):
        raise GhError("rate limited")

    monkeypatch.setattr(gh_data, "_graphql", failing)
    with pytest.raises(GhError, match="rate limited"):
        gh_data.fetch_all_branch_commits("o/r")
