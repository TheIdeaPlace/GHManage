"""gh_http: `gh api` requests sent from inside the app (#146).

A fake transport stands in for GitHub. What matters most is that callers
can't tell the difference from gh: the same stdout, the same error text.
"""

from __future__ import annotations

import gzip
import http.client
import json
import subprocess
from types import SimpleNamespace

import pytest

import gh_data
import gh_http
from gh_http import Response, Unsupported


def _find_gh() -> str:
    return "gh"


# Taken at import, before conftest's autouse fixture replaces it with one
# that fails: the tests of reading the token fake subprocess.run instead.
_REAL_READ_TOKEN = gh_http._read_token


class FakeGitHub:
    """Answers requests in order from ``replies``; keeps what was sent."""

    def __init__(self, *replies: Response) -> None:
        self.replies = list(replies)
        self.sent: list[tuple[str, str, bytes | None, dict]] = []

    def __call__(self, method, path, body, headers):
        self.sent.append((method, path, body, dict(headers)))
        if not self.replies:
            raise AssertionError(f"unexpected request {method} {path}")
        return self.replies.pop(0)


def _json(status: int, body, headers=(), reason="OK") -> Response:
    return Response(status, reason,
                    [("Content-Type", "application/json; charset=utf-8"), *headers],
                    json.dumps(body).encode())


@pytest.fixture
def direct(monkeypatch, real_run_gh, real_graphql):
    """The direct route on, a token in hand, the genuine _run_gh and
    _graphql, and GitHub faked: call the result with its replies."""
    monkeypatch.delenv("GHMANAGE_TRANSPORT", raising=False)
    monkeypatch.delenv("GH_HOST", raising=False)
    monkeypatch.setattr(gh_http, "_token", "tok-1")
    monkeypatch.setattr(gh_data, "_run_gh", real_run_gh)
    monkeypatch.setattr(gh_data, "_graphql", real_graphql)

    def install(*replies: Response) -> FakeGitHub:
        fake = FakeGitHub(*replies)
        monkeypatch.setattr(gh_http, "_transport", fake)
        return fake
    return install


# ── Building requests as gh api does ─────────────────────────────────


def test_plain_get():
    req = gh_http.parse(["api", "repos/o/r/branches?per_page=100"])
    assert (req.method, req.path, req.body) == ("GET", "/repos/o/r/branches?per_page=100", None)
    assert ("Accept", "*/*") in req.headers


def test_fields_on_a_get_go_in_the_query_sorted_like_go():
    req = gh_http.parse(["api", "-X", "GET", "search/issues", "-f", "q=is:open author:@me",
                         "-f", "per_page=100", "-f", "page=2"])
    assert req.method == "GET" and req.body is None
    assert req.path == "/search/issues?page=2&per_page=100&q=is%3Aopen+author%3A%40me"


def test_fields_without_a_method_are_a_post_with_a_json_body():
    req = gh_http.parse(["api", "repos/o/r/actions/workflows/7/dispatches",
                         "-f", "ref=main", "-f", "inputs[level]=high", "-f", "inputs[dry]=yes"])
    assert req.method == "POST"
    assert json.loads(req.body) == {"ref": "main", "inputs": {"level": "high", "dry": "yes"}}
    assert ("Content-Type", "application/json; charset=utf-8") in req.headers


@pytest.mark.parametrize("field, value", [
    ("read=true", True), ("read=false", False), ("milestone=null", None),
    ("milestone=12", 12), ("n=-3", -3), ("title=v1.2", "v1.2"), ("x=", ""),
])
def test_typed_fields(field, value):
    req = gh_http.parse(["api", "-X", "PATCH", "repos/o/r/issues/1", "-F", field])
    key = field.split("=")[0]
    assert json.loads(req.body) == {key: value}


def test_array_fields():
    req = gh_http.parse(["api", "-X", "POST", "x", "-f", "labels[]=a", "-f", "labels[]=b",
                         "-f", "empty[]"])
    assert json.loads(req.body) == {"labels": ["a", "b"], "empty": []}


def test_input_from_stdin_is_the_body():
    req = gh_http.parse(["api", "-X", "POST", "repos/o/r/labels", "--input", "-", "--silent"],
                        stdin='{"name": "bug"}')
    assert req.method == "POST" and req.body == b'{"name": "bug"}' and req.silent


def test_input_without_a_method_is_a_post():
    assert gh_http.parse(["api", "graph", "--input", "-"], stdin="{}").method == "POST"


def test_a_given_accept_header_replaces_the_default():
    req = gh_http.parse(["api", "-H", "Accept: application/vnd.github.raw", "repos/o/r/readme"])
    assert [v for k, v in req.headers if k == "Accept"] == ["application/vnd.github.raw"]


def test_a_whole_api_address_becomes_its_path():
    # Link headers give whole addresses; gh_data passes some of them on.
    req = gh_http.parse(["api", "-i", "https://api.github.com/repositories/1/alerts?page=2"])
    assert req.path == "/repositories/1/alerts?page=2" and req.include


@pytest.mark.parametrize("args", [
    ["api", "repos/{owner}/{repo}/branches"],          # gh fills these from the git repo
    ["api", "repos/o/r", "-q", ".default_branch"],      # jq: gh's job for now
    ["api", "repos/o/r", "--jq", ".x"],
    ["api", "repos/o/r", "--paginate"],
    ["api", "graphql", "-f", "query={ viewer { login } }"],
    ["api", "-X", "POST", "x", "-F", "body=@notes.md"],
    ["api", "-X", "POST", "x", "-F", "repo={repo}"],
    ["api", "https://uploads.github.com/x"],
    ["api", "http://api.github.com/x"],
    ["api", "a", "b"],
    ["api", "x", "--input", "body.json"],
    ["api", "-X", "POST", "x", "--input", "-", "-f", "a=b"],
    ["api", "x", "-H", "Content-Length: 4"],
    ["api", "x", "-H", "nonsense"],
    ["api"],
    ["repo", "view"],
])
def test_what_gh_must_do_itself(args):
    with pytest.raises(Unsupported):
        gh_http.parse(args, stdin="{}")


# ── Sending and the output gh would print ────────────────────────────


def test_sends_the_token_and_returns_the_body(direct):
    fake = direct(_json(200, [{"name": "main"}]))
    out = gh_data._run_gh(["api", "repos/o/r/branches"])
    assert json.loads(out) == [{"name": "main"}]
    method, path, body, headers = fake.sent[0]
    assert (method, path) == ("GET", "/repos/o/r/branches")
    assert headers["Authorization"] == "token tok-1"
    assert headers["X-GitHub-Api-Version"] == gh_http.API_VERSION
    assert headers["User-Agent"].startswith("GHManage/")
    assert headers["Accept-Encoding"] == "gzip"


def test_include_puts_status_and_headers_before_the_body(direct):
    direct(_json(200, [1], headers=[("Link", '<https://api.github.com/x?page=2>; rel="next"')]))
    raw = gh_data._run_gh(["api", "-i", "x"])
    head, blank, body = raw.replace("\r\n", "\n").partition("\n\n")
    assert blank and head.splitlines()[0] == "HTTP/1.1 200 OK"
    assert 'Link: <https://api.github.com/x?page=2>; rel="next"' in head.splitlines()
    assert json.loads(body) == [1]


def test_silent_prints_nothing(direct):
    direct(_json(201, {"id": 1}, reason="Created"))
    assert gh_data._run_gh(["api", "-X", "POST", "x", "--input", "-", "--silent"], "{}") == ""


def test_no_content(direct):
    direct(Response(204, "No Content", [], b""))
    assert gh_data._run_gh(["api", "-X", "DELETE", "user/following/x"]) == ""


def test_text_replies_come_back_as_text(direct):
    direct(Response(200, "OK", [("Content-Type", "application/vnd.github.raw")],
                    "héllo\n".encode()))
    assert gh_data._run_gh(["api", "-H", "Accept: application/vnd.github.raw", "x"]) == "héllo\n"


# ── Errors, as gh words them ─────────────────────────────────────────


@pytest.mark.parametrize("reply, text", [
    (_json(404, {"message": "Not Found", "status": "404"}, reason="Not Found"),
     "gh: Not Found (HTTP 404)"),
    (_json(422, {"message": "Validation Failed",
                 "errors": [{"resource": "Label", "code": "already_exists"}]}),
     "gh: Validation Failed (HTTP 422)"),
    (_json(422, {"errors": [{"message": "one"}, "two"]}), "gh: one\ntwo"),
    (_json(400, {"message": "Bad", "errors": "the reason"}), "gh: the reason (Bad)"),
    (_json(401, {"message": "Bad credentials"}), "gh: Bad credentials (HTTP 401)"),
    (Response(502, "Bad Gateway", [("Content-Type", "text/html")], b"<html>"), "gh: HTTP 502"),
    (_json(500, ["odd"]), "gh: HTTP 500"),
])
def test_error_text_matches_gh(direct, reply, text, monkeypatch):
    # On a 401 gh is asked for its token again; it has nothing newer, so
    # the request isn't repeated and the 401 stands.
    monkeypatch.setattr(gh_http, "_read_token", lambda find: "tok-1")
    direct(reply)
    with pytest.raises(gh_data.GhError) as exc:
        gh_data._run_gh(["api", "x"])
    assert str(exc.value) == text


def test_the_scope_hint_reaches_missing_scope(direct):
    direct(_json(403, {"message": "Must have admin rights to Repository."}, headers=[
        ("X-OAuth-Scopes", "repo, read:org"), ("X-Accepted-OAuth-Scopes", "delete_repo")]))
    with pytest.raises(gh_data.GhError) as exc:
        gh_data._run_gh(["api", "-X", "DELETE", "repos/o/r"])
    assert str(exc.value).splitlines()[1] == (
        'gh: This API operation needs the "delete_repo" scope. To request it, run:  '
        "gh auth refresh -h github.com -s delete_repo")
    assert gh_data._scope_error(exc.value).scope == "delete_repo"


@pytest.mark.parametrize("status, needs, has, hint", [
    (404, "notifications", "repo", True),
    (404, "repo", "repo", False),
    (404, "read:org", "admin:org", False),        # admin: implies read: and write:
    (404, "read:packages", "write:packages", False),
    (404, "public_repo", "repo", False),           # repo implies public_repo
    (404, "user:email", "user", False),
    (422, "notifications", "repo", False),         # never on a 422
    (500, "notifications", "repo", False),
    (404, "notifications", "", False),             # a token that lists no scopes
    (404, "", "repo", False),
])
def test_scope_hint_rules(status, needs, has, hint):
    assert bool(gh_http._scope_hint(status, needs, has)) is hint


def test_sso_line(direct):
    direct(_json(403, {"message": "Resource protected by organization SAML enforcement."},
                 headers=[("X-GitHub-SSO", "required; url=https://github.com/orgs/x/sso")]))
    with pytest.raises(gh_data.GhError) as exc:
        gh_data._run_gh(["api", "x"])
    assert str(exc.value).splitlines()[-1] == (
        "Authorize in your web browser: https://github.com/orgs/x/sso")


def test_gh_datas_own_error_checks_still_work(direct):
    direct(_json(404, {"message": "Not Found"}))
    with pytest.raises(gh_data.GhError) as exc:
        gh_data._run_gh(["api", "repos/o/r/pages"])
    assert gh_data._is_not_found(exc.value)


# ── The token ────────────────────────────────────────────────────────


def test_a_refused_token_is_read_again_and_the_request_retried(direct, monkeypatch):
    fake = direct(_json(401, {"message": "Bad credentials"}), _json(200, {"login": "me"}))
    monkeypatch.setattr(gh_http, "_read_token", lambda find: "tok-2")
    assert json.loads(gh_data._run_gh(["api", "user"])) == {"login": "me"}
    assert [s[3]["Authorization"] for s in fake.sent] == ["token tok-1", "token tok-2"]


def test_the_token_is_read_once(direct, monkeypatch):
    monkeypatch.setattr(gh_http, "_token", None)
    reads = []
    monkeypatch.setattr(gh_http, "_read_token", lambda find: reads.append(1) or "tok-9")
    direct(_json(200, {}), _json(200, {}))
    gh_data._run_gh(["api", "a"])
    gh_data._run_gh(["api", "b"])
    assert reads == [1]


def test_switching_accounts_forgets_the_token(direct, monkeypatch):
    monkeypatch.setattr(gh_data, "_run_gh", lambda args, stdin=None: "")
    gh_data.switch_account("other")
    assert gh_http._token is None


def test_read_token_asks_gh(monkeypatch):
    seen = []

    def fake_run(cmd, **kw):
        seen.append(cmd)
        return SimpleNamespace(returncode=0, stdout="gho_abc\n", stderr="")
    monkeypatch.setattr(gh_http.subprocess, "run", fake_run)
    assert _REAL_READ_TOKEN(lambda: "C:/gh.exe") == "gho_abc"
    assert seen == [["C:/gh.exe", "auth", "token", "--hostname", "github.com"]]


@pytest.mark.parametrize("result", [
    SimpleNamespace(returncode=1, stdout="", stderr="not logged in"),
    SimpleNamespace(returncode=0, stdout="", stderr=""),
    SimpleNamespace(returncode=0, stdout="two words", stderr=""),
])
def test_no_token_means_gh_does_it(monkeypatch, result):
    monkeypatch.setattr(gh_http.subprocess, "run", lambda cmd, **kw: result)
    with pytest.raises(Unsupported):
        _REAL_READ_TOKEN(_find_gh)


def test_without_a_token_the_call_goes_through_gh(direct, monkeypatch):
    # Not signed in: gh runs and says so, in its own words.
    monkeypatch.setattr(gh_http, "_token", None)

    def no_token(find):
        raise Unsupported("no token")
    monkeypatch.setattr(gh_http, "_read_token", no_token)
    direct()   # GitHub must not be asked
    calls = []

    def fake_run(cmd, **kw):
        calls.append(cmd)
        raise subprocess.CalledProcessError(4, cmd, stderr="To get started with GitHub CLI, "
                                                           "please run:  gh auth login")
    monkeypatch.setattr(gh_data.subprocess, "run", fake_run)
    with pytest.raises(gh_data.GhError, match="gh auth login"):
        gh_data._run_gh(["api", "user"])
    assert calls[0][1:] == ["api", "user"]


def test_no_token_is_remembered_for_a_while(monkeypatch):
    now = [1000.0]
    monkeypatch.setattr(gh_http, "_clock", lambda: now[0])
    reads = []

    def read(find):
        reads.append(now[0])
        if len(reads) < 3:
            raise Unsupported("no token")
        return "tok-new"
    monkeypatch.setattr(gh_http, "_read_token", read)
    for _ in range(3):
        with pytest.raises(Unsupported):
            gh_http.token(_find_gh)
    assert len(reads) == 1                      # asked once, not on every call
    now[0] += gh_http._NO_TOKEN_SECONDS + 1
    with pytest.raises(Unsupported):
        gh_http.token(_find_gh)                 # asked again after a while
    gh_http.forget_token()                      # an account switch asks at once
    assert gh_http.token(_find_gh) == "tok-new"
    assert len(reads) == 3

# ── Which route ──────────────────────────────────────────────────────


@pytest.mark.parametrize("env, on", [
    ({}, True),
    ({"GH_HOST": "github.com"}, True),
    ({"GHMANAGE_TRANSPORT": "gh"}, False),
    ({"GHMANAGE_TRANSPORT": " GH "}, False),
    ({"GHMANAGE_GH_PATH": "D:/tools/gh.exe"}, True),   # only says where gh is
    ({"GH_HOST": "ghe.example.com"}, False),
])
def test_enabled(monkeypatch, env, on):
    for name in ("GHMANAGE_TRANSPORT", "GHMANAGE_GH_PATH", "GH_HOST"):
        monkeypatch.delenv(name, raising=False)
    for name, value in env.items():
        monkeypatch.setenv(name, value)
    assert gh_http.enabled() is on


def test_jq_calls_still_run_gh(direct, monkeypatch):
    direct()   # GitHub must not be asked directly
    monkeypatch.setattr(gh_data.subprocess, "run",
                        lambda cmd, **kw: SimpleNamespace(stdout="main\n", returncode=0))
    assert gh_data._run_gh(["api", "repos/o/r", "-q", ".default_branch"]) == "main\n"


def test_non_api_commands_still_run_gh(direct, monkeypatch):
    direct()
    monkeypatch.setattr(gh_data.subprocess, "run",
                        lambda cmd, **kw: SimpleNamespace(stdout="[]", returncode=0))
    assert gh_data._run_gh(["issue", "list", "--repo", "o/r"]) == "[]"


# ── Redirects ────────────────────────────────────────────────────────


def test_a_renamed_repo_is_followed(direct):
    fake = direct(Response(301, "Moved", [("Location", "https://api.github.com/repositories/9")], b""),
                  _json(200, {"id": 9}))
    assert json.loads(gh_data._run_gh(["api", "repos/old/name"])) == {"id": 9}
    assert [s[1] for s in fake.sent] == ["/repos/old/name", "/repositories/9"]


def test_a_303_after_a_post_becomes_a_get_without_the_body(direct):
    fake = direct(Response(303, "See Other", [("Location", "/x/1")], b""), _json(200, {}))
    gh_data._run_gh(["api", "-X", "POST", "x", "--input", "-"], "{}")
    assert fake.sent[1][0] == "GET" and fake.sent[1][2] is None


def test_a_307_keeps_the_method_and_body(direct):
    fake = direct(Response(307, "Temporary", [("Location", "/y")], b""), _json(201, {}))
    gh_data._run_gh(["api", "-X", "POST", "x", "--input", "-"], '{"a":1}')
    assert fake.sent[1][:3] == ("POST", "/y", b'{"a":1}')


def test_a_redirect_off_github_is_fetched_from_there(direct, monkeypatch):
    direct(Response(302, "Found", [("Location", "https://objects.example.com/blob?sig=1")], b""))
    got = {}

    def foreign(url, headers):
        got.update(url=url, headers=headers)
        return Response(200, "OK", [], b"data")
    monkeypatch.setattr(gh_http, "_foreign_get", foreign)
    assert gh_data._run_gh(["api", "x"]) == "data"
    assert got["url"] == "https://objects.example.com/blob?sig=1"
    assert "Authorization" in got["headers"]   # _foreign_get strips it itself; see next test


def test_foreign_get_never_sends_the_token(monkeypatch):
    import urllib.request
    seen = {}

    class FakeResp:
        status, reason = 200, "OK"
        def getheaders(self): return []
        def read(self): return b"x"
        def __enter__(self): return self
        def __exit__(self, *a): return False

    def fake_open(req, timeout, context):
        seen["headers"] = {k.lower(): v for k, v in req.header_items()}
        return FakeResp()
    monkeypatch.setattr(urllib.request, "urlopen", fake_open)
    gh_http._foreign_get("https://objects.example.com/b", {"Authorization": "token t", "Accept": "*/*"})
    assert "authorization" not in seen["headers"] and seen["headers"]["accept"] == "*/*"


# ── GraphQL ──────────────────────────────────────────────────────────


def test_graphql_returns_partial_replies(direct):
    reply = {"data": {"a": {"name": "x"}, "b": None},
             "errors": [{"message": "Could not resolve to a Repository"}]}
    fake = direct(_json(200, reply))
    assert gh_data._graphql("{ a: ... }", {"v": 1}) == reply
    method, path, body, headers = fake.sent[0]
    assert (method, path) == ("POST", "/graphql")
    assert json.loads(body) == {"query": "{ a: ... }", "variables": {"v": 1}}


def test_graphql_timeout_reads_as_one(direct):
    direct(Response(502, "Bad Gateway", [("Content-Type", "text/html")], b"<html>"))
    with pytest.raises(gh_data.GhError) as exc:
        gh_data._graphql("{ viewer { login } }")
    assert gh_data._is_timeout(exc.value)


def test_graphql_json_error_body_is_returned_like_gh_did(direct, monkeypatch):
    # gh printed any JSON reply, and _graphql returned it.
    monkeypatch.setattr(gh_http, "_read_token", lambda find: "tok-1")   # nothing newer
    direct(_json(401, {"message": "Bad credentials"}))
    assert gh_data._graphql("{ viewer { login } }") == {"message": "Bad credentials"}


# ── The connection ───────────────────────────────────────────────────


class FakeConn:
    def __init__(self, fail: list[BaseException], body=b"{}", headers=(), will_close=False):
        self.fail = fail
        self.body = body
        self.headers = list(headers)
        self.will_close = will_close
        self.closed = False
        self.requests = 0

    def request(self, *a, **k):
        self.requests += 1
        if self.fail:
            raise self.fail.pop(0)

    def getresponse(self):
        conn = self
        return SimpleNamespace(status=200, reason="OK", will_close=conn.will_close,
                               read=lambda: conn.body, getheaders=lambda: conn.headers,
                               getheader=lambda n, d=None: dict(conn.headers).get(n, d))

    def close(self):
        self.closed = True


@pytest.fixture
def conns(monkeypatch, real_transport):
    made: list[FakeConn] = []
    plan: list[FakeConn] = []
    monkeypatch.setattr(gh_http, "_transport", real_transport)

    def new():
        c = plan.pop(0)
        made.append(c)
        return c
    monkeypatch.setattr(gh_http, "_new_connection", new)
    monkeypatch.setattr(gh_http, "_idle", [])
    yield SimpleNamespace(plan=plan, made=made, real=real_transport)


def test_the_connection_is_kept_for_the_next_request(conns):
    conns.plan.append(FakeConn([]))
    gh_http._transport("GET", "/a", None, {})
    gh_http._transport("GET", "/b", None, {})
    assert len(conns.made) == 1 and conns.made[0].requests == 2


def test_a_connection_closed_while_idle_is_opened_again(conns):
    conns.plan += [FakeConn([]), FakeConn([])]
    gh_http._transport("GET", "/a", None, {})
    conns.made[0].fail.append(http.client.RemoteDisconnected("idle"))
    assert gh_http._transport("GET", "/b", None, {}).status == 200
    assert len(conns.made) == 2 and conns.made[0].closed


def test_a_new_connection_that_fails_is_not_tried_again(conns):
    conns.plan.append(FakeConn([ConnectionResetError()]))
    with pytest.raises(gh_http.ApiError, match="error connecting to api.github.com"):
        gh_http._transport("GET", "/a", None, {})
    assert len(conns.made) == 1


def test_no_network(conns):
    conns.plan.append(FakeConn([OSError("getaddrinfo failed")]))
    with pytest.raises(gh_http.ApiError) as exc:
        gh_http._transport("GET", "/a", None, {})
    assert exc.value.status == 0


def test_gzip_is_unpacked(conns):
    conns.plan.append(FakeConn([], body=gzip.compress(b'{"a": 1}'),
                               headers=[("Content-Encoding", "gzip")]))
    assert gh_http._transport("GET", "/a", None, {}).body == b'{"a": 1}'


def test_a_connection_github_will_close_is_not_kept(conns):
    conns.plan += [FakeConn([], will_close=True), FakeConn([])]
    gh_http._transport("GET", "/a", None, {})
    gh_http._transport("GET", "/b", None, {})
    assert len(conns.made) == 2


def test_a_connection_outlives_the_thread_that_opened_it(conns):
    # gh_data's fetches run on a new ThreadPoolExecutor each time; the
    # connection one load opened must serve the next.
    import threading
    conns.plan.append(FakeConn([]))
    for path in ("/a", "/b", "/c"):
        t = threading.Thread(target=lambda p=path: gh_http._transport("GET", p, None, {}))
        t.start()
        t.join()
    assert len(conns.made) == 1 and conns.made[0].requests == 3


def test_requests_at_once_each_get_a_connection(conns):
    # Two requests in flight never share one connection.
    import threading
    started = threading.Barrier(2)

    class SlowConn(FakeConn):
        def request(self, *a, **k):
            super().request(*a, **k)
            started.wait(timeout=5)

    conns.plan += [SlowConn([]), SlowConn([])]
    threads = [threading.Thread(target=lambda: gh_http._transport("GET", "/x", None, {}))
               for _ in range(2)]
    for t in threads:
        t.start()
    for t in threads:
        t.join()
    assert len(conns.made) == 2 and len(gh_http._idle) == 2


def test_a_long_idle_connection_is_dropped_not_reused(conns, monkeypatch):
    now = [100.0]
    monkeypatch.setattr(gh_http, "_clock", lambda: now[0])
    conns.plan += [FakeConn([]), FakeConn([])]
    gh_http._transport("GET", "/a", None, {})
    now[0] += gh_http._IDLE_SECONDS + 1
    gh_http._transport("GET", "/b", None, {})
    assert len(conns.made) == 2 and conns.made[0].closed and conns.made[0].requests == 1


def test_the_pool_keeps_only_so_many(conns, monkeypatch):
    monkeypatch.setattr(gh_http, "_MAX_IDLE", 1)
    extra = FakeConn([])
    gh_http._give_back(FakeConn([]))
    gh_http._give_back(extra)
    assert len(gh_http._idle) == 1 and extra.closed


def test_close_connections(conns):
    c = FakeConn([])
    gh_http._give_back(c)
    gh_http.close_connections()
    assert gh_http._idle == [] and c.closed


@pytest.mark.parametrize("platform, uses_certifi", [
    ("win32", False), ("linux", False), ("darwin", True)])
def test_the_tls_context_is_built_once_from_the_right_store(monkeypatch, platform, uses_certifi):
    monkeypatch.setattr(gh_http, "_context", None)
    monkeypatch.setattr(gh_http.sys, "platform", platform)
    # Only which store is asked for is checked: the real ssl module, under
    # a pretend platform, would try that platform's own certificate calls.
    built = []
    monkeypatch.setattr(gh_http.ssl, "create_default_context",
                        lambda **kw: built.append(kw) or object())
    a = gh_http._ssl_context()
    b = gh_http._ssl_context()
    assert a is b and len(built) == 1
    assert ("cafile" in built[0]) is uses_certifi


def test_a_refused_certificate_hands_the_session_to_gh(direct, conns, monkeypatch):
    # A company proxy's root that this store lacks: nothing reached GitHub,
    # so gh (with the system's trust) does this call and every later one.
    import ssl
    conns.plan.append(FakeConn([ssl.SSLCertVerificationError("unable to get local issuer")]))
    monkeypatch.setattr(gh_http, "_transport", conns.real)
    ran = []
    monkeypatch.setattr(gh_data.subprocess, "run",
                        lambda cmd, **kw: ran.append(cmd) or SimpleNamespace(stdout="{}", returncode=0))
    assert gh_data._run_gh(["api", "user"]) == "{}"
    assert ran[0][1:] == ["api", "user"]
    assert not gh_http.enabled()
    gh_data._run_gh(["api", "user"])
    assert len(conns.made) == 1 and len(ran) == 2


# ── Proxies ──────────────────────────────────────────────────────────


@pytest.fixture
def no_proxy_env(monkeypatch):
    for name in ("HTTPS_PROXY", "https_proxy", "NO_PROXY", "no_proxy"):
        monkeypatch.delenv(name, raising=False)
    return monkeypatch


def test_no_proxy_by_default(no_proxy_env):
    assert gh_http._proxy() is None


def test_https_proxy_is_tunnelled_through(no_proxy_env):
    no_proxy_env.setenv("HTTPS_PROXY", "http://user:p%40ss@proxy.local:3128")
    host, port, headers = gh_http._proxy()
    assert (host, port) == ("proxy.local", 3128)
    import base64
    assert headers["Proxy-Authorization"] == "Basic " + base64.b64encode(b"user:p@ss").decode()


def test_proxy_without_a_scheme(no_proxy_env):
    no_proxy_env.setenv("HTTPS_PROXY", "proxy.local:8080")
    assert gh_http._proxy()[:2] == ("proxy.local", 8080)


def test_no_proxy_covers_github(no_proxy_env):
    no_proxy_env.setenv("HTTPS_PROXY", "http://proxy.local:3128")
    no_proxy_env.setenv("NO_PROXY", ".github.com")
    assert gh_http._proxy() is None


def test_a_tls_proxy_is_left_to_gh(no_proxy_env):
    no_proxy_env.setenv("HTTPS_PROXY", "https://proxy.local:443")
    with pytest.raises(Unsupported):
        gh_http._proxy()
