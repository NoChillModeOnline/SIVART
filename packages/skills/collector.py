import os
import re
import subprocess
from collections.abc import Sequence
from pathlib import Path

from pydantic import BaseModel, ConfigDict

MAX_CHANGED = 50
MAX_COMMITS = 10
MAX_BLOCKERS = 10
MAX_BLOCKER_CHARS = 160
_NOTE_BYTES = 200_000
_GIT_TIMEOUT_SECONDS = 20
_MARKER = re.compile(r"\b(TODO|FIXME|BLOCKED)\b", re.IGNORECASE)
_NOTE_FILES = ("README.md", "TODO.md")

# Repo config can name programs git runs (fsmonitor, filter.*.clean, gpg, textconv, ssh). A denylist
# misses some, so the repo's own config must contain only these inert keys or the repo is refused.
_SAFE_CONFIG_KEY = re.compile(
    r"^(core\.(repositoryformatversion|filemode|bare|logallrefupdates|symlinks|ignorecase"
    r"|precomposeunicode|autocrlf|eol|safecrlf|longpaths|fscache|preloadindex|quotepath"
    r"|trustctime|checkstat|untrackedcache|sparsecheckout|commentchar|abbrev)"
    r"|remote\..+\.(url|fetch|pushurl|tagopt|prune)"
    r"|branch\..+\.(remote|merge|rebase|description|pushremote)"
    r"|branch\.(autosetupmerge|autosetuprebase)"
    r"|(push|pull|fetch|gc|maintenance|color|advice|merge|rebase|rerere|status|init|user)\.[^.]+"
    r"|user\.(name|email))$",
    re.IGNORECASE,
)

# Defence in depth on top of the allowlist: nothing inherited from system or user config.
_SAFE_GIT_FLAGS = (
    "--no-optional-locks",
    "-c",
    "core.fsmonitor=false",
    "-c",
    f"core.hooksPath={os.devnull}",
    "-c",
    f"core.attributesFile={os.devnull}",
    "-c",
    "log.showSignature=false",
)


class CollectorError(RuntimeError):
    """Collecting repo facts failed. Carries a reason code only; never a path or git output."""

    def __init__(self, reason: str) -> None:
        super().__init__(reason)
        self.reason = reason


class CommitFact(BaseModel):
    model_config = ConfigDict(frozen=True, extra="forbid")

    sha: str
    subject: str


class RepoFacts(BaseModel):
    """Facts gathered by code. Only `blockers` carries repo-authored text, and it is data."""

    model_config = ConfigDict(frozen=True, extra="forbid")

    branch: str | None
    head: str | None
    changed: list[str]
    changed_count: int
    untracked_count: int
    recent_commits: list[CommitFact]
    blockers: list[str]


def _scrubbed_env(*, isolate_config: bool = True) -> dict[str, str]:
    keep = ("PATH", "SYSTEMROOT", "TEMP", "TMP", "HOME", "USERPROFILE")
    env = {k: v for k, v in os.environ.items() if k in keep}
    env["GIT_TERMINAL_PROMPT"] = "0"
    env["GIT_ATTR_NOSYSTEM"] = "1"
    if isolate_config:
        env["GIT_CONFIG_NOSYSTEM"] = "1"
        env["GIT_CONFIG_GLOBAL"] = os.devnull
    return env


def _inherited_autocrlf(git: str) -> str | None:
    """The user's line-ending mode (global, else system), from a fixed set. Without it, CRLF
    checkouts look dirty; Git for Windows sets it in the system config."""
    for scope in ("--global", "--system"):
        try:
            done = subprocess.run(  # noqa: S603 - fixed argv, no shell
                [git, "config", scope, "--get", "core.autocrlf"],
                stdin=subprocess.DEVNULL,  # never share our stdin with git (hangs on Windows)
                capture_output=True,
                text=True,
                timeout=_GIT_TIMEOUT_SECONDS,
                env=_scrubbed_env(isolate_config=False),
                check=False,
            )
        except (OSError, subprocess.TimeoutExpired):
            return None
        value = done.stdout.strip().lower()
        if value in {"true", "false", "input"}:
            return value
    return None


def _run_git(git: str, root: Path, *args: str, autocrlf: str | None = None) -> str:
    extra = ("-c", f"core.autocrlf={autocrlf}") if autocrlf else ()
    argv = [git, *_SAFE_GIT_FLAGS, *extra, "-C", str(root), *args]
    try:
        done = subprocess.run(  # noqa: S603 - fixed argv, no shell, scrubbed environment
            argv,
            stdin=subprocess.DEVNULL,  # never share our stdin with git (hangs on Windows)
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            timeout=_GIT_TIMEOUT_SECONDS,
            env=_scrubbed_env(),
            check=False,
        )
    except FileNotFoundError as exc:
        raise CollectorError("git_unavailable") from exc
    except subprocess.TimeoutExpired as exc:
        raise CollectorError("git_timeout") from exc
    except OSError as exc:
        raise CollectorError("git_unavailable") from exc
    if done.returncode != 0:
        raise CollectorError("not_a_git_repo")
    return done.stdout


def _parse_status(text: str) -> tuple[str | None, str | None, list[str], int]:
    branch: str | None = None
    head: str | None = None
    changed: list[str] = []
    untracked = 0
    for line in text.splitlines():
        if line.startswith("# branch.head "):
            branch = line.removeprefix("# branch.head ")
        elif line.startswith("# branch.oid "):
            oid = line.removeprefix("# branch.oid ")
            head = oid if len(oid) == 40 else None
        elif line.startswith("? "):
            untracked += 1
        elif line.startswith("1 "):
            changed.append(line.split(" ", 8)[8])
        elif line.startswith("2 "):
            changed.append(line.split(" ", 9)[9].split("\t", 1)[0])
        elif line.startswith("u "):
            changed.append(line.split(" ", 10)[10])
    return branch, head, changed, untracked


def _blockers(root: Path) -> list[str]:
    found: list[str] = []
    for name in _NOTE_FILES:
        path = root / name
        if path.is_symlink() or not path.is_file():
            continue
        with path.open("rb") as handle:
            text = handle.read(_NOTE_BYTES).decode("utf-8", errors="replace")
        for line in text.splitlines():
            if _MARKER.search(line):
                found.append(line.strip()[:MAX_BLOCKER_CHARS])
                if len(found) == MAX_BLOCKERS:
                    return found
    return found


def _require_inert_config(git: str, root: Path) -> set[str]:
    # --local lists only this repo's .git/config and does not follow includes, so `include.*` shows
    # up as a key and fails the allowlist. Listing config never executes anything.
    listing = _run_git(git, root, "config", "--local", "--list", "--name-only")
    keys = {key.lower() for key in listing.splitlines() if key}
    if not all(_SAFE_CONFIG_KEY.match(key) for key in keys):
        raise CollectorError("unsafe_repo_config")
    return keys


def _require_git_dirs_inside(git: str, root: Path, allowed_roots: Sequence[Path]) -> None:
    """A `.git` file can say `gitdir: <anywhere>`; the repo git really reads must be inside too."""
    listing = _run_git(
        git, root, "rev-parse", "--absolute-git-dir", "--path-format=absolute", "--git-common-dir"
    )
    approved = [Path(os.path.abspath(r)).resolve() for r in allowed_roots]
    for line in listing.splitlines():
        real = Path(line.strip()).resolve()
        if not any(real.is_relative_to(base) for base in approved):
            raise CollectorError("gitdir_outside_roots")


def collect_facts(
    root: Path, *, git: str = "git", allowed_roots: Sequence[Path] | None = None
) -> RepoFacts:
    """Read-only repo facts for an already-approved root (see `resolve_within`).

    With `allowed_roots`, the repository git actually reads (its git directory and, for a linked
    worktree, the main repository) must also sit inside them.
    """
    keys = _require_inert_config(git, root)
    if allowed_roots is not None:
        _require_git_dirs_inside(git, root, allowed_roots)
    autocrlf = None if "core.autocrlf" in keys else _inherited_autocrlf(git)
    status = _run_git(
        git,
        root,
        "status",
        "--porcelain=v2",
        "--branch",
        "--ignore-submodules=all",
        autocrlf=autocrlf,
    )
    branch, head, changed, untracked = _parse_status(status)
    commits: list[CommitFact] = []
    if head is not None:
        log = _run_git(
            git, root, "log", "--no-show-signature", f"-n{MAX_COMMITS}", "--format=%H%x1f%s"
        )
        for line in log.splitlines():
            sha, _, subject = line.partition("\x1f")
            commits.append(CommitFact(sha=sha, subject=subject))
    return RepoFacts(
        branch=branch,
        head=head,
        changed=changed[:MAX_CHANGED],
        changed_count=len(changed),
        untracked_count=untracked,
        recent_commits=commits,
        blockers=_blockers(root),
    )
