"""CI gate for `npm audit`: fail on any advisory that is not listed here with a reason.

`npm audit` cannot ignore a single advisory. When a build-tool advisory has no fix yet, the audit
job would stay red for every branch and hide any *new* problem behind it. This keeps it strict:

    npm audit --json | python3 scripts/check_npm_audit.py

It fails (exit 1) on any advisory not in ALLOWED, and fails (exit 1) when npm gave no usable
report (a broken audit must never pass silently). It prints a notice when a listed advisory no
longer appears, so the entry gets removed. Standard library only; it runs on the CI runner as is.

The CI job also runs `npm audit --omit=dev --audit-level=low` first, with no exceptions, so an
advisory that reaches anything the apps ship can never be hidden by this list.
"""

import json
import re
import sys
from dataclasses import dataclass, field
from typing import Any, cast

# Advisory id -> why it is accepted for now. Remove an entry when its package has a fixed release.
ALLOWED: dict[str, str] = {
    "GHSA-fc5q-39xc-vjpf": (
        "picomatch ReDoS via repeated extglobs: 4.0.7 (the newest release) is affected and no "
        "patch exists yet. It is a dev-time dependency of vite and vitest only: `npm audit "
        "--omit=dev` is clean, so it is in nothing either app ships, and the glob patterns it "
        "matches are the project's own config files, not input from outside. Revisit when "
        "picomatch publishes a fix."
    ),
}

# Exactly this, never a prefix or a lookalike.
_GHSA = r"GHSA-[a-z0-9]{4}-[a-z0-9]{4}-[a-z0-9]{4}"
_ADVISORY_URL = re.compile(rf"https://github\.com/advisories/({_GHSA})")


@dataclass
class Verdict:
    ok: bool = True
    problems: list[str] = field(default_factory=list[str])
    notes: list[str] = field(default_factory=list[str])


def _mapping(value: object) -> dict[str, Any] | None:
    """`value` as a JSON object, or None if it is anything else."""
    return cast("dict[str, Any]", value) if isinstance(value, dict) else None


def _sequence(value: object) -> list[object]:
    return cast("list[object]", value) if isinstance(value, list) else []


def _advisories(vulnerabilities: dict[str, Any]) -> list[tuple[str, str, str]]:
    """(id, package, severity) of each advisory itself; dependants name their cause as a string."""
    found: list[tuple[str, str, str]] = []
    for package, entry in vulnerabilities.items():
        for item in _sequence((_mapping(entry) or {}).get("via")):
            advisory = _mapping(item)
            if advisory is None:
                continue  # a package name: it is affected through another package
            url = advisory.get("url")
            match = _ADVISORY_URL.fullmatch(url) if isinstance(url, str) else None
            ident = match.group(1) if match else f"unidentified advisory in {package}"
            found.append((ident, package, str(advisory.get("severity", "unknown"))))
    return found


def check(text: str) -> Verdict:
    """Judge one `npm audit --json` report."""
    verdict = Verdict()
    try:
        report: object = json.loads(text)
    except ValueError:
        verdict.problems.append("npm audit did not print a JSON report, so nothing was checked")
        verdict.ok = False
        return verdict
    vulnerabilities = _mapping((_mapping(report) or {}).get("vulnerabilities"))
    if vulnerabilities is None:
        verdict.problems.append(
            "npm audit gave no vulnerabilities section (an error?), so nothing was checked"
        )
        verdict.ok = False
        return verdict

    seen: set[str] = set()
    for ident, package, severity in _advisories(vulnerabilities):
        if ident in ALLOWED:
            seen.add(ident)
            verdict.notes.append(f"allowed {ident} ({package}, {severity}): {ALLOWED[ident]}")
        else:
            verdict.problems.append(f"{ident} in {package} ({severity}) is not on the allowed list")
    for ident in ALLOWED:
        if ident not in seen:
            verdict.notes.append(f"{ident} is no longer reported: remove it from ALLOWED")
    verdict.ok = not verdict.problems
    return verdict


def main() -> int:
    verdict = check(sys.stdin.read())
    for note in verdict.notes:
        print(f"note: {note}")
    for problem in verdict.problems:
        print(f"FAIL: {problem}")
    if not verdict.ok:
        return 1
    print("npm audit: nothing outside the allowed list")
    return 0


if __name__ == "__main__":
    sys.exit(main())
