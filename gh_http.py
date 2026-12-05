"""GitHub's API over HTTPS from inside the app, for the `gh api` calls.

Every `gh api` call used to start a gh process; on Windows that costs from
about 170 ms on a tiny reply to about 800 ms on a large one, on top of the
request itself (#146). This sends the same request on a kept-alive
connection and gives back what gh would have printed, so callers (and their
tests, which fake ``gh_data._run_gh``) don't change.

gh still signs in and switches accounts: the token comes from
``gh auth token`` and is kept in memory only, never written or logged.

What isn't handled here raises :class:`Unsupported` before anything is sent,
and the caller runs gh as before: jq filters (``-q``), path placeholders
(``{owner}/{repo}``), ``@file`` fields, a TLS proxy, no token, a refused
certificate. ``GHMANAGE_TRANSPORT=gh`` sends everything through gh, for a
stand-in gh with made-up data (``GHMANAGE_GH_PATH`` only says where gh is).

The request building, error text and scope hint follow gh's own code
(cli/cli: pkg/cmd/api/api.go, fields.go, http.go; api/client.go), because
callers read gh's error text: "404", "HTTP 502", 'needs the "x" scope'.
"""

from __future__ import annotations

import base64
import gzip
import http.client
import json
import os
import re
import select
import ssl
import subprocess
import sys
import threading
import time
from dataclasses import dataclass, field
from typing import Callable, Optional
from urllib.parse import quote, unquote, urlencode, urlsplit
from urllib.request import proxy_bypass_environment

HOST = "api.github.com"
TIMEOUT = 60
API_VERSION = "2022-11-28"
_MAX_REDIRECTS = 10
_JSON_TYPE = re.compile(r"[/+]json(;|$)")
_NET_ERROR = (f"error connecting to {HOST}\n"
              "check your internet connection or https://githubstatus.com")


class Unsupported(Exception):
    """Not something this module does; nothing has been sent. Use gh."""


class ApiError(Exception):
    """The request failed. The text reads as gh's would; ``status`` is the
    HTTP status, or 0 when GitHub couldn't be reached."""

    def __init__(self, text: str, status: int = 0) -> None:
        super().__init__(text)
        self.status = status


def enabled() -> bool:
    """Whether `gh api` calls go direct: not when asked not to, not for a
    host other than github.com, and not once a certificate was refused."""
    if _tls_refused:
        return False
    if os.environ.get("GHMANAGE_TRANSPORT", "").strip().lower() == "gh":
        return False
    host = os.environ.get("GH_HOST", "").strip().lower()
    return host in ("", "github.com")


# ── Building the request, as gh api does ─────────────────────────────


@dataclass
class Request:
    method: str
    path: str                      # "/repos/o/r?x=1", always on HOST
    body: Optional[bytes] = None
    headers: list[tuple[str, str]] = field(default_factory=list)
    include: bool = False          # -i: status line and headers first
    silent: bool = False           # --silent: print nothing


_TAKES_VALUE = {"-X", "--method", "-f", "--raw-field", "-F", "--field",
                "-H", "--header", "--input"}


def parse(args: list[str], stdin: Optional[str] = None) -> Request:
    """The request ``gh <args>`` would send, or :class:`Unsupported`."""
    if not args or args[0] != "api":
        raise Unsupported("not gh api")
    method = ""
    path = ""
    raw_fields: list[str] = []
    magic_fields: list[str] = []
    headers: list[tuple[str, str]] = []
    include = silent = use_input = False
    rest = args[1:]
    i = 0
    while i < len(rest):
        a = rest[i]
        if a in _TAKES_VALUE:
            if i + 1 >= len(rest):
                raise Unsupported(f"{a} without a value")
            value = rest[i + 1]
            i += 2
            if a in ("-X", "--method"):
                method = value.upper()
            elif a in ("-f", "--raw-field"):
                raw_fields.append(value)
            elif a in ("-F", "--field"):
                magic_fields.append(value)
            elif a in ("-H", "--header"):
                name, colon, val = value.partition(":")
                if not colon or name.strip().lower() == "content-length":
                    raise Unsupported(f"header {value!r}")
                headers.append((name.strip(), val.strip()))
            elif a == "--input":
                if value != "-":
                    raise Unsupported("--input from a file")
                use_input = True
            continue
        if a in ("-i", "--include"):
            include = True
        elif a == "--silent":
            silent = True
        elif a.startswith("-"):
            raise Unsupported(f"option {a}")   # -q/--jq, --paginate, --cache, ...
        elif path:
            raise Unsupported("two paths")
        else:
            path = a
        i += 1

    if not path or path == "graphql":
        raise Unsupported("graphql goes through graphql()")
    path = _api_path(path)
    params = _parse_fields(raw_fields, magic_fields)
    if not method:
        method = "POST" if (params or use_input) else "GET"

    body = None
    if use_input:
        if params:
            raise Unsupported("--input with fields")
        body = (stdin or "").encode("utf-8")
    elif params:
        if method == "GET":
            path = _add_query(path, params)
        else:
            body = json.dumps(params, separators=(",", ":")).encode("utf-8")
            if not _has(headers, "content-type"):
                headers.append(("Content-Type", "application/json; charset=utf-8"))
    if not _has(headers, "accept"):
        headers.append(("Accept", "*/*"))
    return Request(method, path, body, headers, include, silent)


def _has(headers: list[tuple[str, str]], name: str) -> bool:
    return any(h.lower() == name for h, _ in headers)


def _api_path(path: str) -> str:
    """"/repos/..." on HOST, from gh api's path or a whole api.github.com URL."""
    if "://" in path:
        parts = urlsplit(path)
        if parts.scheme != "https" or (parts.hostname or "").lower() != HOST:
            raise Unsupported(f"address on another host: {path}")
        path = parts.path + (f"?{parts.query}" if parts.query else "")
    if "{" in path:
        raise Unsupported("placeholder in path")   # gh fills it from the git repo here
    # http.client sends the request line as ASCII; a branch called "café"
    # or "my branch" in ?ref= would otherwise fail. Percent-encode what
    # isn't printable ASCII, as Go's URL escaping does; what's already
    # encoded (%xx) is left alone.
    return "/" + quote(path.lstrip("/"), safe=_URL_SAFE)


_URL_SAFE = "".join(chr(c) for c in range(0x21, 0x7F))   # printable ASCII but space


def _parse_fields(raw_fields: list[str], magic_fields: list[str]) -> dict:
    """gh's parseFields: key=value, key[sub]=value, key[]=value; -f fields
    are strings, -F fields typed (integers, true, false, null)."""
    params: dict = {}
    for f, magic in [(f, False) for f in raw_fields] + [(f, True) for f in magic_fields]:
        keystack: list[str] = []
        key_start = 0
        value_index = 0
        for idx, ch in enumerate(f):
            if ch == "[":
                if key_start == 0:
                    keystack.append(f[:idx])
                key_start = idx + 1
            elif ch == "]":
                keystack.append(f[key_start:idx])
            elif ch == "=":
                if key_start == 0:
                    keystack.append(f[:idx])
                value_index = idx + 1
                break
        if not keystack:
            raise Unsupported(f"invalid field {f!r}")
        value: object = None
        if value_index == 0:
            if keystack[-1] != "":
                raise Unsupported(f"field {f!r} has no value")
        else:
            value = f[value_index:]
            if magic:
                value = _magic_value(value)

        dest = params
        is_array = False
        subkey = ""
        for k in keystack:
            if k == "":
                is_array = True
                continue
            if subkey:
                if is_array:
                    dest = _params_slice(dest, subkey, k)
                    is_array = False
                else:
                    nxt = dest.setdefault(subkey, {})
                    if not isinstance(nxt, dict):
                        raise Unsupported(f"field {f!r} mixes types")
                    dest = nxt
            subkey = k
        if is_array:
            existing = dest.get(subkey)
            if value is None:
                dest[subkey] = []
            elif existing is None:
                dest[subkey] = [value]
            elif isinstance(existing, list):
                existing.append(value)
            else:
                raise Unsupported(f"field {f!r} mixes types")
        else:
            if subkey in dest:
                raise Unsupported(f"field {f!r} given twice")
            dest[subkey] = value
    return params


def _params_slice(m: dict, prev: str, new: str) -> dict:
    existing = m.get(prev)
    if existing is None:
        fresh: dict = {}
        m[prev] = [fresh]
        return fresh
    if not isinstance(existing, list):
        raise Unsupported(f"field under {prev!r} mixes types")
    if existing and isinstance(existing[-1], dict):
        last = existing[-1]
        if new not in last or isinstance(last[new], list):
            return last
    fresh = {}
    existing.append(fresh)
    return fresh


def _magic_value(v: str) -> object:
    if v.startswith("@"):
        raise Unsupported("@file field")
    if re.fullmatch(r"[+-]?\d+", v):
        return int(v)
    if v in ("true", "false"):
        return v == "true"
    if v == "null":
        return None
    if re.search(r"\{(owner|repo|branch)\}", v):
        raise Unsupported("placeholder in field")
    return v


def _add_query(path: str, params: dict) -> str:
    """gh's addQuery: Go's url.Values, keys sorted, nested keys as a[b]."""
    pairs: list[tuple[str, str]] = []

    def add(key: str, value: object) -> None:
        if isinstance(value, bool):
            pairs.append((key, "true" if value else "false"))
        elif value is None:
            pairs.append((key, ""))
        elif isinstance(value, (str, int)):
            pairs.append((key, str(value)))
        elif isinstance(value, dict):
            for k, v in value.items():
                add(f"{key}[{k}]" if key else k, v)
        elif isinstance(value, list):
            for v in value:
                add(f"{key}[]", v)
        else:
            raise Unsupported(f"query value {value!r}")

    add("", params)
    # Go's Values.Encode sorts by key and keeps each key's values in order.
    pairs.sort(key=lambda kv: kv[0])
    sep = "&" if "?" in path else "?"
    return path + sep + urlencode(pairs)


# ── Sign-in ──────────────────────────────────────────────────────────

_token: Optional[str] = None
_token_lock = threading.Lock()


def _read_token(find_gh: Callable[[], str]) -> str:
    """gh's token for github.com (GH_TOKEN or GITHUB_TOKEN when set, as gh
    uses them). Unsupported when there's none: gh says how to sign in."""
    creationflags = getattr(subprocess, "CREATE_NO_WINDOW", 0)
    try:
        result = subprocess.run(
            [find_gh(), "auth", "token", "--hostname", "github.com"],
            capture_output=True, text=True, encoding="utf-8", errors="replace",
            creationflags=creationflags, timeout=30,
        )
    except (OSError, subprocess.TimeoutExpired):
        raise Unsupported("gh auth token didn't run")
    token = result.stdout.strip()
    if result.returncode != 0 or not token or any(c.isspace() for c in token):
        raise Unsupported("no token")
    return token


# When gh last had no token, it isn't asked again for a while: each ask is
# a process, and with no sign-in every call would pay for one on top of
# gh's own "not signed in". Signing in elsewhere is noticed soon after.
_NO_TOKEN_SECONDS = 30.0
_no_token_until = 0.0

# gh's account can change outside the app: `gh auth switch`, `login`,
# `logout` or `refresh -s <scope>` in a terminal. Every gh call used to see
# that at once, so the token must not outlive it. gh rewrites hosts.yml for
# each of those, which a stat (checked every couple of seconds) notices;
# anything that slips past that is caught by reading the token again once
# it is a minute old.
_TOKEN_MAX_AGE = 60.0
_HOSTS_CHECK_SECONDS = 2.0
_token_read_at = 0.0
_hosts_seen: Optional[tuple[int, int]] = None
_hosts_checked_at = 0.0


def _hosts_file() -> str:
    """gh's hosts.yml, where go-gh's ConfigDir puts it."""
    if os.environ.get("GH_CONFIG_DIR"):
        folder = os.environ["GH_CONFIG_DIR"]
    elif os.environ.get("XDG_CONFIG_HOME"):
        folder = os.path.join(os.environ["XDG_CONFIG_HOME"], "gh")
    elif sys.platform == "win32" and os.environ.get("APPDATA"):
        folder = os.path.join(os.environ["APPDATA"], "GitHub CLI")
    else:
        folder = os.path.join(os.path.expanduser("~"), ".config", "gh")
    return os.path.join(folder, "hosts.yml")


def _hosts_stamp() -> Optional[tuple[int, int]]:
    try:
        st = os.stat(_hosts_file())
    except OSError:
        return None
    return st.st_mtime_ns, st.st_size


def _token_is_current(now: float) -> bool:
    global _hosts_checked_at
    if now - _token_read_at >= _TOKEN_MAX_AGE:
        return False
    if now - _hosts_checked_at >= _HOSTS_CHECK_SECONDS:
        _hosts_checked_at = now
        if _hosts_stamp() != _hosts_seen:
            return False
    return True


def token(find_gh: Callable[[], str]) -> str:
    global _token, _no_token_until, _token_read_at, _hosts_seen, _hosts_checked_at
    with _token_lock:
        now = _clock()
        if _token is not None and not _token_is_current(now):
            _token = None
        if _token is None:
            if now < _no_token_until:
                raise Unsupported("no token (recently)")
            seen = _hosts_stamp()     # before reading: a change during the read shows next time
            try:
                _token = _read_token(find_gh)
            except Unsupported:
                _no_token_until = now + _NO_TOKEN_SECONDS
                raise
            _token_read_at = _hosts_checked_at = now
            _hosts_seen = seen
        return _token


def forget_token() -> None:
    """After an account switch, a permission added, or a refused token."""
    global _token, _no_token_until
    with _token_lock:
        _token = None
        _no_token_until = 0.0


# ── Connections ──────────────────────────────────────────────────────
#
# Idle connections wait in a pool any thread can take from: gh_data's
# fetches run on short-lived worker threads (a ThreadPoolExecutor per call),
# so a connection kept per thread would die with it unused. One that has
# waited long enough for GitHub to have closed it is dropped rather than
# reused. The TLS context is built once.
#
# Certificates: the system's store on Windows and Linux, as gh (Go) uses,
# so a company's own root (for its proxy) is trusted here too; it loads in
# ~30 ms, against ~500 ms for certifi's bundle. On a Mac, Python can't read
# the Keychain and a packaged app has no store of its own, so certifi. If a
# certificate is ever refused, nothing has reached GitHub: that call and the
# rest of the session go through gh, which reads the Keychain.

_MAX_IDLE = 8
_IDLE_SECONDS = 50.0
_idle: list[tuple[http.client.HTTPSConnection, float]] = []
_pool_lock = threading.Lock()
_context: Optional[ssl.SSLContext] = None
_context_lock = threading.Lock()


_tls_refused = False


def _refuse_tls() -> None:
    global _tls_refused
    _tls_refused = True


def _ssl_context() -> ssl.SSLContext:
    global _context
    with _context_lock:
        if _context is None:
            if sys.platform == "darwin":
                try:
                    import certifi
                    _context = ssl.create_default_context(cafile=certifi.where())
                except Exception:  # noqa: BLE001 — the default paths are the fallback
                    _context = None
            if _context is None:
                _context = ssl.create_default_context()
        return _context


def _proxy() -> Optional[tuple[str, int, dict]]:
    """(host, port, tunnel headers) from HTTPS_PROXY, as gh (Go) reads it;
    None when there is none or NO_PROXY covers api.github.com."""
    raw = os.environ.get("HTTPS_PROXY") or os.environ.get("https_proxy") or ""
    if not raw.strip() or proxy_bypass_environment(HOST):
        return None
    if "://" not in raw:
        raw = "http://" + raw
    parts = urlsplit(raw)
    if parts.scheme != "http" or not parts.hostname:
        raise Unsupported(f"proxy {parts.scheme}")   # TLS to the proxy itself: gh does it
    headers = {}
    if parts.username:
        cred = f"{unquote(parts.username)}:{unquote(parts.password or '')}"
        headers["Proxy-Authorization"] = "Basic " + base64.b64encode(cred.encode()).decode()
    return parts.hostname, parts.port or 80, headers


def _new_connection() -> http.client.HTTPSConnection:
    proxy = _proxy()
    if proxy:
        host, port, headers = proxy
        conn = http.client.HTTPSConnection(host, port, context=_ssl_context(), timeout=TIMEOUT)
        conn.set_tunnel(HOST, 443, headers=headers)
        return conn
    return http.client.HTTPSConnection(HOST, context=_ssl_context(), timeout=TIMEOUT)


def _clock() -> float:
    return time.monotonic()


def _looks_closed(conn: http.client.HTTPSConnection) -> bool:
    """An idle connection with something to read has been closed by GitHub
    (or a proxy): there is no request outstanding for it to answer."""
    sock = getattr(conn, "sock", None)
    if sock is None:
        return False
    try:
        readable, _, _ = select.select([sock], [], [], 0)
    except OSError:
        return True      # the socket is gone
    except ValueError:
        # A descriptor past select's limit (1024 on macOS and Linux) can't
        # be asked; use it, and the staged retry covers it if it's dead.
        return False
    return bool(readable)


def _take_connection() -> tuple[http.client.HTTPSConnection, bool]:
    """An idle connection that still looks open, or a new one; and whether
    it is new."""
    stale = []
    conn = None
    with _pool_lock:
        now = _clock()
        while _idle:
            candidate, since = _idle.pop()
            if now - since < _IDLE_SECONDS and not _looks_closed(candidate):
                conn = candidate
                break
            stale.append(candidate)
    for old in stale:
        _close(old)
    if conn is not None:
        return conn, False
    return _new_connection(), True


def _give_back(conn: http.client.HTTPSConnection) -> None:
    with _pool_lock:
        if len(_idle) < _MAX_IDLE:
            _idle.append((conn, _clock()))
            return
    _close(conn)


def _close(conn: http.client.HTTPSConnection) -> None:
    try:
        conn.close()
    except Exception:  # noqa: BLE001
        pass


def close_connections() -> None:
    """Close every idle connection (tests, and a clean exit)."""
    with _pool_lock:
        idle = [c for c, _ in _idle]
        _idle.clear()
    for conn in idle:
        _close(conn)


@dataclass
class Response:
    status: int
    reason: str
    headers: list[tuple[str, str]]
    body: bytes

    def header(self, name: str) -> str:
        name = name.lower()
        return ", ".join(v for k, v in self.headers if k.lower() == name)


_DROPPED = (http.client.RemoteDisconnected, ConnectionResetError, BrokenPipeError,
            ConnectionAbortedError, http.client.CannotSendRequest,
            http.client.ResponseNotReady, ssl.SSLEOFError, ssl.SSLZeroReturnError)
# Methods that change nothing. Not PUT or DELETE: HTTP calls them
# idempotent, but a second update-branch or delete that GitHub already
# carried out comes back as an error (422, 404) for something that worked.
_REPEATABLE = {"GET", "HEAD", "OPTIONS"}


def _may_send_again(method: str, stage: str) -> bool:
    """After a reused connection dropped: only when GitHub can't have acted.
    The request didn't go out; or it did, no reply had begun, and it's one
    that's safe to repeat. Never once a reply was being read."""
    return stage == "send" or (stage == "reply" and method in _REPEATABLE)


# The one place a request leaves the app; tests replace it.
def _transport(method: str, path: str, body: Optional[bytes],
               headers: dict[str, str]) -> Response:
    """Send on a kept-alive connection from the pool. One GitHub closed
    while it sat idle is usually set aside before use (_looks_closed); one
    found out only on use is replaced by a new connection, and the request
    sent again if _may_send_again allows. The other idle connections waited
    as long, so they go too."""
    conn, fresh = _take_connection()
    for attempt in range(2):
        stage = "send"
        try:
            conn.request(method, path, body=body, headers=headers)
            stage = "reply"
            resp = conn.getresponse()
            stage = "body"
            data = resp.read()
        except _DROPPED:
            _close(conn)
            if fresh or attempt or not _may_send_again(method, stage):
                raise ApiError(_NET_ERROR)
            close_connections()
            conn, fresh = _new_connection(), True
            continue
        except ssl.SSLCertVerificationError:
            # Refused before anything was sent: gh, with the system's own
            # trust, does this call and the rest of the session's.
            _refuse_tls()
            _close(conn)
            raise Unsupported("certificate refused")
        except (OSError, http.client.HTTPException):
            _close(conn)
            raise ApiError(_NET_ERROR)
        if resp.will_close:
            _close(conn)
        else:
            _give_back(conn)
        if (resp.getheader("Content-Encoding") or "").lower() == "gzip":
            try:
                data = gzip.decompress(data)
            except (OSError, EOFError):
                raise ApiError(f"gh: unreadable reply (HTTP {resp.status})", resp.status)
        return Response(resp.status, resp.reason, resp.getheaders(), data)
    raise ApiError(_NET_ERROR)  # not reached


def _foreign_get(url: str, headers: dict[str, str]) -> Response:
    """A redirect off api.github.com: fetched without the token, as Go's
    client drops Authorization when the host changes."""
    import urllib.error
    import urllib.request
    # Nor gzip: urllib wouldn't unpack it.
    safe = {k: v for k, v in headers.items()
            if k.lower() not in ("authorization", "accept-encoding")}
    req = urllib.request.Request(url, headers=safe, method="GET")
    try:
        with urllib.request.urlopen(req, timeout=TIMEOUT, context=_ssl_context()) as resp:
            return Response(resp.status, resp.reason, list(resp.getheaders()), resp.read())
    except urllib.error.HTTPError as exc:
        return Response(exc.code, exc.reason, list(exc.headers.items()), exc.read())
    except OSError:
        raise ApiError(_NET_ERROR)


def _send(method: str, path: str, body: Optional[bytes], headers: list[tuple[str, str]],
          find_gh: Callable[[], str]) -> Response:
    """With the token, following redirects as Go's client does, and once
    more with a fresh token when GitHub says the one in hand is bad.

    GitHub acts on nothing it answers 401, so sending again is safe. Once
    a request has gone out, nothing here raises Unsupported: gh would send
    it a second time."""
    global _bad_token, _bad_until
    for attempt in range(2):
        tok = token(find_gh)
        sent = {k: v for k, v in headers}
        sent["Authorization"] = f"token {tok}"
        sent.setdefault("X-GitHub-Api-Version", API_VERSION)
        sent["User-Agent"] = _user_agent()
        sent["Accept-Encoding"] = "gzip"
        resp = _follow(method, path, body, sent)
        if resp.status != 401 or attempt:
            return resp
        if tok == _bad_token and _clock() < _bad_until:
            return resp   # refused moments ago, and gh had nothing newer
        forget_token()
        try:
            fresh = token(find_gh)
        except Unsupported:
            return resp   # signed out meanwhile; the 401 says so
        if fresh == tok:
            # gh has nothing newer: a revoked token. Don't ask gh again on
            # every call for a while (a process each, one at a time).
            _bad_token, _bad_until = tok, _clock() + _BAD_TOKEN_SECONDS
            return resp
    return resp


_BAD_TOKEN_SECONDS = 30.0
_bad_token: Optional[str] = None
_bad_until = 0.0


def _follow(method: str, path: str, body: Optional[bytes], sent: dict[str, str]) -> Response:
    for _ in range(_MAX_REDIRECTS + 1):
        resp = _transport(method, path, body, sent)
        if resp.status not in (301, 302, 303, 307, 308):
            return resp
        location = resp.header("Location")
        if not location:
            return resp
        if resp.status in (301, 302, 303) and method not in ("GET", "HEAD"):
            method, body = "GET", None
            sent = {k: v for k, v in sent.items() if k.lower() != "content-type"}
        parts = urlsplit(location)
        if parts.hostname and parts.hostname.lower() != HOST:
            if method != "GET":
                raise ApiError(f"gh: redirected off {HOST} (HTTP {resp.status})", resp.status)
            return _foreign_get(location, sent)
        path = (parts.path or "/") + (f"?{parts.query}" if parts.query else "")
    raise ApiError(f"gh: too many redirects (HTTP {resp.status})", resp.status)


def _user_agent() -> str:
    try:
        from version import __version__
    except Exception:  # noqa: BLE001
        __version__ = "dev"
    return f"GHManage/{__version__}"


# ── gh's error text ──────────────────────────────────────────────────


def _server_error(body: bytes, status: int) -> str:
    """gh's parseErrorResponse."""
    try:
        parsed = json.loads(body.decode("utf-8", "replace"))
    except ValueError:
        return ""
    if not isinstance(parsed, dict):
        return ""
    message = parsed.get("message") if isinstance(parsed.get("message"), str) else ""
    errors = parsed.get("errors")
    if isinstance(errors, str) and errors:
        return f"{errors} ({message})" if message else errors
    if message:
        return f"{message} (HTTP {status})"
    if not isinstance(errors, list):
        return ""
    lines = []
    for e in errors:
        if isinstance(e, dict):
            m = e.get("message")
            lines.append(m if isinstance(m, str) else "")
        elif isinstance(e, str):
            lines.append(e)
    return "\n".join(lines) if lines else ""


def _scope_hint(status: int, needs: str, has: str) -> str:
    """gh's generateScopesSuggestion, word for word."""
    if status < 400 or status > 499 or status == 422 or not has:
        return ""
    got = set()
    for s in has.split(","):
        s = s.strip()
        got.add(s)
        if s == "repo":
            got.update({"repo:status", "repo_deployment", "public_repo", "repo:invite",
                        "security_events"})
        elif s == "user":
            got.update({"read:user", "user:email", "user:follow"})
        elif s == "codespace":
            got.add("codespace:secrets")
        elif s.startswith("admin:"):
            got.update({"read:" + s[6:], "write:" + s[6:]})
        elif s.startswith("write:"):
            got.add("read:" + s[6:])
    for s in needs.split(","):
        s = s.strip()
        if s == "" or s in got:
            continue
        return (f'This API operation needs the "{s}" scope. To request it, run:  '
                f"gh auth refresh -h github.com -s {s}")
    return ""


def _error_text(resp: Response, is_json: bool) -> str:
    server = _server_error(resp.body, resp.status) if is_json else ""
    if not server:
        server = f"HTTP {resp.status}"
    lines = [f"gh: {server}"]
    hint = _scope_hint(resp.status, resp.header("X-Accepted-OAuth-Scopes"),
                       resp.header("X-OAuth-Scopes"))
    if hint:
        lines.append(f"gh: {hint}")
    sso = resp.header("X-GitHub-SSO")
    if sso.startswith("required; url="):
        lines.append(f"Authorize in your web browser: {sso.split('url=', 1)[1]}")
    return "\n".join(lines)


def _is_json(resp: Response) -> bool:
    return bool(_JSON_TYPE.search(resp.header("Content-Type")))


def _header_block(resp: Response) -> str:
    """The status line and headers, as gh -i prints them: names in Go's
    canonical form, sorted, one line each with repeated values joined.
    Content-Encoding and Content-Length are always left out: when the reply
    came gzipped they describe the bytes on the wire, not the unpacked body
    below them, and no caller reads them."""
    joined: dict[str, list[str]] = {}
    for name, value in resp.headers:
        canonical = "-".join(w[:1].upper() + w[1:].lower() for w in name.split("-"))
        if canonical in ("Content-Encoding", "Content-Length"):
            continue
        joined.setdefault(canonical, []).append(value)
    lines = [f"HTTP/1.1 {resp.status} {resp.reason}"]
    lines += [f"{name}: {', '.join(values)}" for name, values in sorted(joined.items())]
    return "\r\n".join(lines) + "\r\n\r\n"


# ── What gh_data calls ───────────────────────────────────────────────


def run(args: list[str], stdin: Optional[str], find_gh: Callable[[], str]) -> str:
    """What ``gh <args>`` would print to stdout, or ApiError with what it
    would print to stderr. Unsupported, before anything is sent, for what
    gh has to do itself."""
    req = parse(args, stdin)
    resp = _send(req.method, req.path, req.body, req.headers, find_gh)
    if resp.status >= 300:
        raise ApiError(_error_text(resp, _is_json(resp)), resp.status)
    out = ""
    if req.include:
        out = _header_block(resp)
    if req.silent:
        return ""
    if resp.status == 204:
        return out
    return out + resp.body.decode("utf-8", "replace")


def graphql(payload: str, find_gh: Callable[[], str]) -> dict:
    """``gh api graphql --input -``, as ``gh_data._graphql`` reads it: the
    reply whenever it is a JSON object (partial data and errors included),
    else ApiError with gh's text."""
    resp = _send("POST", "/graphql", payload.encode("utf-8"),
                 [("Content-Type", "application/json; charset=utf-8"), ("Accept", "*/*")],
                 find_gh)
    reply = None
    if _is_json(resp):
        try:
            reply = json.loads(resp.body.decode("utf-8", "replace"))
        except ValueError:
            reply = None
    if isinstance(reply, dict):
        return reply
    if resp.status >= 300:
        raise ApiError(_error_text(resp, False), resp.status)
    raise ApiError("GraphQL query failed", resp.status)
