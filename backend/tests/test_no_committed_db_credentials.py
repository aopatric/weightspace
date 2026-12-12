"""no tracked file may commit a database password or a remote database host.

scans every git-tracked text file for postgres URLs, key=value password
conninfo entries and ``POSTGRES_PASSWORD`` literals. an embedded password
passes only as a ``<...>``, ``${...}`` or elided ``...`` placeholder; a
URL host passes only if it is loopback, a socket or a compose service.
gitleaks misses the low-entropy local and CI passwords this catches.

self-test samples are assembled from parts at runtime so this file holds no
literal it would flag.
"""

from __future__ import annotations

import pathlib
import re
import subprocess
from urllib import parse as urllib_parse

import pytest

ALLOWED_HOSTS: frozenset[str] = frozenset(
    {"localhost", "127.0.0.1", "::1", "postgres", "postgres-staging"}
)

# a URL may carry placeholders containing <, >, { and }; grab them too.
_URL_FULL_RE = re.compile(
    r"postgres(?:ql)?(?:\+\w+)?://"
    r"(?:<[^>\s]*>|\$\{[^}\n]*\}|\[[^\]\s]*\]|[^\s'\"`<>(){}\[\]])*"
)
_VALUE = r"(\$\{[^}\n]*\}|<[^>\n]*>|\"[^\"\n]*\"|'[^'\n]*'|[^\s,;)\"']+)"
_KV_PASSWORD_RE = re.compile(r"(?<![\w-])password\s*=\s*" + _VALUE, re.I)
# a reference inside ${...} is an expansion, not an assignment.
_PG_PASSWORD_RE = re.compile(
    r"(?<![\w{$])POSTGRES_PASSWORD\s*[:=][ \t]*" + _VALUE
)
_PLACEHOLDER_RE = re.compile(r"^(?:<[^>]+>|\$\{[^}]+\}|\.\.\.)$")
_TRAILING_PUNCT = ".,;:!?"


def _is_placeholder(value: str) -> bool:
    return bool(_PLACEHOLDER_RE.match(value))


def _unquote_value(value: str) -> str:
    if len(value) >= 2 and value[0] == value[-1] and value[0] in "\"'":
        return value[1:-1]
    return value


def _host_ok(host: str) -> bool:
    host = urllib_parse.unquote(host)
    if host == "" or host.startswith("/"):
        return True  # unix socket (libpq default or explicit dir).
    return host.strip("[]") in ALLOWED_HOSTS


def _split_hostspec(hostspec: str) -> list[str]:
    hosts = []
    for part in hostspec.split(","):
        if part.startswith("["):
            hosts.append(part[1 : part.find("]")] if "]" in part else part)
        else:
            hosts.append(part.rsplit(":", 1)[0] if ":" in part else part)
    return hosts


def _url_problems(url: str) -> list[str]:
    rest = url.split("://", 1)[1].rstrip(_TRAILING_PUNCT)
    if rest == "" or rest.startswith("..."):
        return []  # elided example such as postgresql://...
    netloc, _, tail = rest.partition("/")
    problems = []
    if "@" in netloc:
        userinfo, _, hostspec = netloc.rpartition("@")
        if ":" in userinfo:
            secret = userinfo.split(":", 1)[1]
            if not _is_placeholder(secret):
                problems.append("postgres URL embeds a password")
    else:
        hostspec = netloc
    hosts = _split_hostspec(hostspec)
    query = tail.partition("?")[2]
    for key, value in urllib_parse.parse_qsl(query, keep_blank_values=True):
        if key == "password" and not _is_placeholder(value):
            problems.append("postgres URL embeds a password")
        if key in {"host", "hostaddr"}:
            hosts.extend(value.split(","))
    for host in hosts:
        if not _is_placeholder(host) and not _host_ok(host):
            problems.append("postgres URL names a non-local host")
            break
    return problems


def find_violations(text: str) -> list[tuple[int, str]]:
    """returns (line number, rule) pairs; never the offending value."""
    found: list[tuple[int, str]] = []
    for lineno, line in enumerate(text.splitlines(), start=1):
        for match in _URL_FULL_RE.finditer(line):
            found.extend((lineno, p) for p in _url_problems(match.group(0)))
        for regex, rule in (
            (_KV_PASSWORD_RE, "key=value password literal"),
            (_PG_PASSWORD_RE, "POSTGRES_PASSWORD literal"),
        ):
            for match in regex.finditer(line):
                value = _unquote_value(match.group(1)).rstrip(_TRAILING_PUNCT)
                if value and not _is_placeholder(value):
                    found.append((lineno, rule))
    return found


def _repo_root() -> pathlib.Path:
    out = subprocess.run(
        ["git", "rev-parse", "--show-toplevel"],  # noqa: S607
        cwd=pathlib.Path(__file__).parent,
        check=True,
        capture_output=True,
        text=True,
    )
    return pathlib.Path(out.stdout.strip())


def _tracked_files(root: pathlib.Path) -> list[str]:
    out = subprocess.run(
        ["git", "ls-files", "-z"],  # noqa: S607
        cwd=root,
        check=True,
        capture_output=True,
    )
    return [p for p in out.stdout.decode("utf-8").split("\0") if p]


def test_no_tracked_file_commits_db_credentials() -> None:
    root = _repo_root()
    problems: list[str] = []
    for rel in _tracked_files(root):
        path = root / rel
        if not path.exists() and not path.is_symlink():
            continue  # deleted in the working tree: nothing to commit.
        if path.is_symlink() or not path.is_file():
            continue
        try:
            data = path.read_bytes()
        except OSError as exc:
            # fail closed: an unread file is an unscanned file.
            problems.append(f"{rel}: unreadable ({type(exc).__name__})")
            continue
        if b"\0" in data:
            continue  # binary.
        text = data.decode("utf-8", errors="replace")
        problems.extend(
            f"{rel}:{lineno}: {rule}" for lineno, rule in find_violations(text)
        )
    assert not problems, "committed database credentials or hosts:\n" + (
        "\n".join(problems)
    )


# --- scanner self-tests (samples assembled at runtime) ---

_SCHEME = "postgresql"
_PW = "hunter" + "2zq"
_PWKEY = "pass" + "word"
_REMOTE = ".".join(["ep-x-1", "eu-central-1", "aws", "neon", "tech"])


def _u(netloc: str, rest: str = "/app") -> str:
    return f"{_SCHEME}://{netloc}{rest}"


@pytest.mark.parametrize(
    "text",
    [
        _u(f"app:{_PW}@127.0.0.1:5432"),
        _u(f"app:{_PW}@postgres"),
        _u(f"app@{_REMOTE}"),
        _u(f"app@{_REMOTE}:5432", "/db?sslmode=require"),
        _u("app@127.0.0.1", f"/db?host={_REMOTE}"),
        _u("app@localhost", f"/db?{_PWKEY}={_PW}"),
        _u(f"app:{_PW}"),  # string split before the @, as in old tests.
        f"DATABASE_URL={_u(f'app:{_PW}@localhost')}",
        f"conninfo = 'host=localhost {_PWKEY}={_PW} dbname=a_test'",
        f"conninfo = \"{_PWKEY}='{_PW}' host=/tmp\"",
        "POSTGRES_" + f"PASSWORD: {_PW}",
        "POSTGRES_" + f'PASSWORD: "{_PW}"',
        "- POSTGRES_" + "PASS" + f"WORD={_PW}",
    ],
)
def test_scanner_flags_credentials_and_remote_hosts(text: str) -> None:
    assert find_violations(text)


@pytest.mark.parametrize(
    "text",
    [
        _u("localhost", "/db"),
        _u("127.0.0.1:5432", "/weightspace_test"),
        _u("[::1]:5432", "/weightspace_test"),
        _u("", "/weightspace_test?host=/tmp/wspg"),
        _u("app:<password>@127.0.0.1:5432", "/weightspace"),
        _u("app:${POSTGRES_PASSWORD}@postgres-staging:5432", "/w_staging"),
        _u("app:...@postgres", "/w"),
        f"`{_SCHEME}://...?sslmode=require`",
        f"({_SCHEME}://...).",
        "POSTGRES_" + "PASSWORD: ${POSTGRES_PASSWORD:?set it in .env}",
        "POSTGRES_" + "PASSWORD=<password>",
        "POSTGRES_" + "PASSWORD=",
        "conninfo = 'host=/tmp password=<password> dbname=a_test'",
        "github_client_secret='test-client-secret'",
    ],
)
def test_scanner_accepts_placeholders_and_local_hosts(text: str) -> None:
    assert find_violations(text) == []
