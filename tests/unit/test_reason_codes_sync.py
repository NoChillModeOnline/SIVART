"""Every reason code the server can record must have text in the browser's reasons table."""

import re
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]


def _read(relative: str) -> str:
    return (ROOT / relative).read_text(encoding="utf-8")


def _server_codes() -> set[str]:
    collector = _read("packages/skills/collector.py")
    service = _read("packages/runs/service.py")
    codes = set(re.findall(r'CollectorError\("(\w+)"\)', collector))
    codes |= set(re.findall(r'return "(\w+)", type\(exc\)', service))
    codes |= set(re.findall(r'_fail\(run\.id, "(\w+)"', service))
    return codes


def _browser_codes() -> set[str]:
    source = _read("apps/web/src/lib/reasons.ts")
    block = source.split("const REASONS", 1)[1].split("};", 1)[0]
    return set(re.findall(r"^\s+(\w+):", block, flags=re.MULTILINE))


def test_the_scan_finds_the_codes_it_is_meant_to_find() -> None:
    # Guards against a refactor that makes the patterns above silently match nothing.
    assert {
        "path_denied",
        "unsafe_repo_config",
        "gitdir_outside_roots",
        "not_a_git_repo",
        "git_timeout",
        "timeout",
        "internal_error",
        "manifest_changed",
        "worker_restarted",
    } <= _server_codes()


def test_every_server_reason_code_has_text_in_the_browser() -> None:
    missing = _server_codes() - _browser_codes()
    assert not missing, f"add these to apps/web/src/lib/reasons.ts: {sorted(missing)}"
