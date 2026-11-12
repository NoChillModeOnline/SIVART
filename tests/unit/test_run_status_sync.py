"""Run statuses hand-mirrored in the web app, desktop app and Rust poller must match RunStatus."""

import re
from pathlib import Path

from packages.runs.models import ACTIVE, TERMINAL, RunStatus

ROOT = Path(__file__).resolve().parents[2]
WORD = r'"([a-z_]+)"'


def _read(relative: str) -> str:
    return (ROOT / relative).read_text(encoding="utf-8")


def _quoted(text: str) -> set[str]:
    return set(re.findall(WORD, text))


def _after(source: str, start: str, end: str) -> str:
    """Text between the first `start` and the next `end` after it."""
    return source.split(start, 1)[1].split(end, 1)[0]


def _web_union() -> set[str]:
    return _quoted(_after(_read("apps/web/src/lib/types.ts"), "export type RunStatus =", ";"))


def _web_array(name: str) -> set[str]:
    source = _read("apps/web/src/lib/types.ts")
    return _quoted(_after(source, f"export const {name}", ";").split("=", 1)[1])


def _desktop_tone_keys() -> set[str]:
    source = _read("apps/desktop/src/components/center/RunsPanel.tsx")
    block = _after(source, "const STATUS_TONE", "};")
    return set(re.findall(r"^\s+([a-z_]+):", block, flags=re.MULTILINE))


def _desktop_terminal() -> set[str]:
    source = _read("apps/desktop/src/components/center/RunsPanel.tsx")
    return _quoted(re.search(r"\[([^\]]*)\]\.includes\(selected\.status\)", source).group(1))  # type: ignore[union-attr]


def _rust_arms(function: str, end: str) -> set[str]:
    return _quoted(_after(_read("apps/desktop/src-tauri/src/poll.rs"), f"fn {function}", end))


def _rust_statuses() -> set[str]:
    # Only the match arms: drop the `Some(("SCANNER", "running"))` results after each `=>`.
    body = _after(_read("apps/desktop/src-tauri/src/poll.rs"), "fn map_status", "\n}\n")
    arms = [line.split("=>", 1)[0] for line in body.splitlines() if "=>" in line]
    return {word for arm in arms for word in _quoted(arm)}


def _rust_terminal() -> set[str]:
    return _rust_arms("is_terminal", "}")


STATUSES = {s.value for s in RunStatus}
TERMINAL_VALUES = {s.value for s in TERMINAL}
ACTIVE_VALUES = {s.value for s in ACTIVE}


def test_the_scan_finds_the_statuses_it_is_meant_to_find() -> None:
    # Guards against a reformat that makes the patterns above silently match nothing.
    assert {"queued", "succeeded", "cancelled"} <= _web_union()
    assert {"queued", "cancelling"} <= _web_array("ACTIVE")
    assert {"succeeded", "cancelled"} <= _web_array("TERMINAL")
    assert {"queued", "succeeded"} <= _desktop_tone_keys()
    assert {"succeeded", "cancelled"} <= _desktop_terminal()
    assert {"queued", "succeeded"} <= _rust_statuses()
    assert {"succeeded", "cancelled"} <= _rust_terminal()


def test_every_mirror_lists_exactly_the_server_statuses() -> None:
    assert _web_union() == STATUSES
    assert _desktop_tone_keys() == STATUSES
    assert _rust_statuses() == STATUSES


def test_every_mirror_has_the_same_terminal_set() -> None:
    assert _web_array("TERMINAL") == TERMINAL_VALUES
    assert _desktop_terminal() == TERMINAL_VALUES
    assert _rust_terminal() == TERMINAL_VALUES


def test_the_web_active_set_matches() -> None:
    assert _web_array("ACTIVE") == ACTIVE_VALUES
