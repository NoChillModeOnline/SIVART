"""The npm audit gate: every advisory must be listed, with a reason, or the build fails.

`npm audit` has no way to ignore one advisory, so when a dev-tool advisory has no fix yet the whole
audit job would stay red and hide any new problem. This gate keeps the audit strict: it fails on any
advisory it does not know, fails if npm gave no report, and says so when a listed advisory is gone.
"""

import json

import pytest

from scripts import check_npm_audit
from scripts.check_npm_audit import ALLOWED, check

KNOWN = "GHSA-fc5q-39xc-vjpf"  # the picomatch ReDoS, listed in ALLOWED with its reason


def advisory(ghsa: str, name: str = "picomatch", severity: str = "high") -> dict[str, object]:
    return {
        "source": 1,
        "name": name,
        "dependency": name,
        "title": "something",
        "url": f"https://github.com/advisories/{ghsa}",
        "severity": severity,
        "range": "<=1.0.0",
    }


def report(**vulnerabilities: list[object]) -> str:
    return json.dumps(
        {
            "auditReportVersion": 2,
            "vulnerabilities": {
                name: {"name": name, "severity": "high", "via": via}
                for name, via in vulnerabilities.items()
            },
            "metadata": {},
        }
    )


def test_a_clean_report_passes() -> None:
    result = check(report())

    assert result.ok
    assert result.problems == []


def test_the_listed_advisory_alone_passes_and_says_why_it_is_allowed() -> None:
    # Dependants of the vulnerable package name it as a string; only the root has the advisory.
    result = check(report(picomatch=[advisory(KNOWN)], vite=["picomatch"], vitest=["vite"]))

    assert result.ok
    assert any(KNOWN in note and ALLOWED[KNOWN] in note for note in result.notes)


def test_any_other_advisory_fails_and_is_named() -> None:
    result = check(report(left_pad=[advisory("GHSA-aaaa-bbbb-cccc", "left_pad")]))

    assert not result.ok
    assert any("GHSA-aaaa-bbbb-cccc" in problem for problem in result.problems)


def test_a_new_advisory_beside_the_listed_one_still_fails() -> None:
    result = check(
        report(picomatch=[advisory(KNOWN)], other=[advisory("GHSA-zzzz-yyyy-xxxx", "other")])
    )

    assert not result.ok
    assert [p for p in result.problems if "GHSA-zzzz-yyyy-xxxx" in p]
    assert not [p for p in result.problems if KNOWN in p]  # the listed one is not the problem


def test_an_advisory_with_no_usable_id_fails_rather_than_passing() -> None:
    odd = {"source": 5, "name": "x", "title": "t", "severity": "high"}  # no url at all
    result = check(report(x=[odd]))

    assert not result.ok


@pytest.mark.parametrize(
    "url",
    [
        f"https://evil.example/advisories/{KNOWN}",  # another site
        f"https://github.com/advisories/{KNOWN}-extra",  # a longer id
        f"https://github.com/advisories/x{KNOWN}",  # a longer id the other way
        f"https://github.com/other/{KNOWN}",  # not an advisory page
        KNOWN,  # not a url
    ],
)
def test_only_the_exact_github_advisory_id_is_accepted(url: str) -> None:
    sneaky = {**advisory(KNOWN), "url": url}

    result = check(report(picomatch=[sneaky]))

    assert not result.ok


@pytest.mark.parametrize(
    "text",
    [
        "",
        "not json",
        "[]",
        "null",
        json.dumps({"error": {"code": "ENOTFOUND", "summary": "request failed"}}),
        json.dumps({"auditReportVersion": 2}),  # no vulnerabilities section
        json.dumps({"vulnerabilities": []}),  # the wrong shape
    ],
)
def test_no_usable_report_fails_so_a_broken_audit_never_passes_silently(text: str) -> None:
    result = check(text)

    assert not result.ok
    assert result.problems


def test_a_listed_advisory_that_is_gone_is_a_notice_not_a_failure() -> None:
    result = check(report())

    assert result.ok
    assert any(KNOWN in note and "no longer" in note for note in result.notes)


def test_every_listed_advisory_has_a_real_id_and_a_reason() -> None:
    assert ALLOWED
    for ghsa, reason in ALLOWED.items():
        assert ghsa.startswith("GHSA-")
        assert len(reason) > 40  # a reason a reviewer can weigh, not a placeholder


def test_main_reads_stdin_and_exits_nonzero_on_a_problem(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    import io

    monkeypatch.setattr("sys.stdin", io.StringIO(report(x=[advisory("GHSA-aaaa-bbbb-cccc", "x")])))
    assert check_npm_audit.main() == 1
    assert "GHSA-aaaa-bbbb-cccc" in capsys.readouterr().out

    monkeypatch.setattr("sys.stdin", io.StringIO(report(picomatch=[advisory(KNOWN)])))
    assert check_npm_audit.main() == 0
