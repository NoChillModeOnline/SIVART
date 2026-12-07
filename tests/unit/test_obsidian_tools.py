from pathlib import Path

import pytest
from pydantic import ValidationError

from packages.policy.engine import Decision, PolicyEngine
from packages.skills.paths import PathDeniedError
from packages.tools.calls import ToolCall
from packages.tools.obsidian import (
    OBSIDIAN_READ,
    OBSIDIAN_SEARCH,
    OBSIDIAN_WRITE,
    ObsidianConflictError,
    ObsidianReadArgs,
    ObsidianReadHandler,
    ObsidianSearchArgs,
    ObsidianSearchHandler,
    ObsidianWriteArgs,
    ObsidianWriteHandler,
    vault_tools,
)
from packages.tools.registry import RiskTier, ToolRegistry
from tests.skips import make_symlink


@pytest.fixture
def vault(tmp_path: Path) -> Path:
    root = tmp_path / "vault"
    (root / "Daily").mkdir(parents=True)
    (root / ".obsidian").mkdir()
    (root / "Daily" / "2026-11-03.md").write_text("# Tuesday\nShip the Obsidian bridge.\n", "utf-8")
    (root / "Ideas.md").write_text("alpha beta\nGamma delta\n", "utf-8")
    (root / ".obsidian" / "secret.md").write_text("hidden plugin data bridge", "utf-8")
    (root / "image.png").write_bytes(b"bridge")
    return root


def _search(vault: Path, query: str, limit: int = 10) -> list[dict[str, str]]:
    import asyncio

    out = asyncio.run(
        ObsidianSearchHandler(vault)(ObsidianSearchArgs(query=query, limit=limit), None)
    )
    return out["matches"]  # type: ignore[no-any-return]


def _read(vault: Path, path: str) -> dict[str, object]:
    import asyncio

    return asyncio.run(ObsidianReadHandler(vault)(ObsidianReadArgs(path=path), None))


def _write(
    vault: Path, path: str, content: str, mode: str, key: str | None = "k1"
) -> dict[str, object]:
    import asyncio

    args = ObsidianWriteArgs(path=path, content=content, mode=mode)  # type: ignore[arg-type]
    return asyncio.run(ObsidianWriteHandler(vault)(args, key))


# --- specs and policy ---------------------------------------------------------------------------


def test_tiers_reads_are_read_and_write_is_an_external_effect() -> None:
    assert OBSIDIAN_SEARCH.risk_tier is RiskTier.READ
    assert OBSIDIAN_READ.risk_tier is RiskTier.READ
    assert OBSIDIAN_WRITE.risk_tier is RiskTier.EXTERNAL_EFFECT
    assert OBSIDIAN_WRITE.requires_idempotency_key


def test_policy_allows_reads_and_always_asks_before_a_write() -> None:
    engine = PolicyEngine(ToolRegistry(vault_tools(Path("."))))
    read = engine.evaluate(ToolCall(tool="obsidian.read", arguments={"path": "Ideas.md"}))
    write = engine.evaluate(
        ToolCall(
            tool="obsidian.write",
            arguments={"path": "New.md", "content": "x", "mode": "create"},
            idempotency_key="k",
        )
    )
    assert read.decision is Decision.ALLOW
    assert write.decision is Decision.REQUIRE_APPROVAL


def test_policy_denies_a_write_with_no_idempotency_key() -> None:
    engine = PolicyEngine(ToolRegistry(vault_tools(Path("."))))
    result = engine.evaluate(
        ToolCall(
            tool="obsidian.write", arguments={"path": "New.md", "content": "x", "mode": "create"}
        )
    )
    assert result.decision is Decision.DENY


def test_a_write_can_never_be_allowlisted() -> None:
    with pytest.raises(ValueError, match="only write_internal"):
        PolicyEngine(
            ToolRegistry(vault_tools(Path("."))), internal_write_allowlist=["obsidian.write"]
        )


def test_arguments_forbid_extra_fields_and_bad_modes() -> None:
    with pytest.raises(ValidationError):
        ObsidianReadArgs.model_validate({"path": "a.md", "idempotency_key": "x"})
    with pytest.raises(ValidationError):
        ObsidianWriteArgs.model_validate({"path": "a.md", "content": "x", "mode": "overwrite"})
    with pytest.raises(ValidationError):
        ObsidianSearchArgs(query="x", limit=500)


# --- search ---------------------------------------------------------------------------------------


def test_search_finds_notes_by_content_and_by_name(vault: Path) -> None:
    assert [m["path"] for m in _search(vault, "bridge")] == ["Daily/2026-11-03.md"]
    assert [m["path"] for m in _search(vault, "ideas")] == ["Ideas.md"]
    assert "Obsidian bridge" in _search(vault, "BRIDGE")[0]["snippet"]


def test_search_never_looks_in_hidden_folders_or_at_non_markdown(vault: Path) -> None:
    paths = [m["path"] for m in _search(vault, "bridge")]
    assert not any(p.startswith(".obsidian") or p.endswith(".png") for p in paths)


def test_search_respects_the_limit(vault: Path) -> None:
    for i in range(5):
        (vault / f"n{i}.md").write_text("needle", "utf-8")
    assert len(_search(vault, "needle", limit=3)) == 3


def _search_truncated(vault: Path, query: str) -> bool:
    import asyncio

    out = asyncio.run(ObsidianSearchHandler(vault)(ObsidianSearchArgs(query=query), None))
    return bool(out["truncated"])


def test_search_reports_when_the_file_cap_cut_the_scan_short(
    vault: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    for i in range(3):
        (vault / f"n{i}.md").write_text("filler", "utf-8")
    monkeypatch.setattr("packages.tools.obsidian.MAX_FILES_SCANNED", 3)  # vault holds 5 notes

    assert _search_truncated(vault, "zzz-not-there") is True


def test_search_is_not_truncated_when_every_note_was_scanned(
    vault: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr("packages.tools.obsidian.MAX_FILES_SCANNED", 2)  # exactly the 2 notes

    assert _search_truncated(vault, "zzz-not-there") is False
    assert _search_truncated(vault, "bridge") is False


def test_search_skips_symlinked_notes(vault: Path, tmp_path: Path) -> None:
    outside = tmp_path / "outside.md"
    outside.write_text("needle outside", "utf-8")
    make_symlink(vault / "link.md", outside)
    assert _search(vault, "needle") == []


# --- read -----------------------------------------------------------------------------------------


def test_read_returns_the_note(vault: Path) -> None:
    out = _read(vault, "Daily/2026-11-03.md")
    assert out["path"] == "Daily/2026-11-03.md"
    assert "Ship the Obsidian bridge." in str(out["content"])
    assert out["truncated"] is False


def test_read_truncates_a_huge_note(vault: Path) -> None:
    (vault / "big.md").write_text("x" * 200_000, "utf-8")
    out = _read(vault, "big.md")
    assert out["truncated"] is True
    assert len(str(out["content"])) <= 50_000


@pytest.mark.parametrize(
    "bad",
    [
        "../outside.md",
        "Daily/../../outside.md",
        "/etc/passwd",
        "C:\\Windows\\win.ini",
        ".obsidian/secret.md",
        "Ideas.txt",
        "image.png",
        "missing.md",
        "Daily",
        "",
    ],
)
def test_read_denies_anything_but_a_visible_markdown_note_in_the_vault(
    vault: Path, bad: str
) -> None:
    with pytest.raises((PathDeniedError, ValidationError)):
        _read(vault, bad)


def test_the_denial_message_never_echoes_the_path(vault: Path) -> None:
    with pytest.raises(PathDeniedError) as caught:
        _read(vault, "../secret-name.md")
    assert "secret-name" not in str(caught.value)


# --- write ----------------------------------------------------------------------------------------


def test_create_makes_a_new_note(vault: Path) -> None:
    out = _write(vault, "Daily/new.md", "hello\n", "create")
    assert out == {"path": "Daily/new.md", "created": True}
    assert (vault / "Daily" / "new.md").read_text("utf-8") == "hello\n"


def test_create_is_idempotent_for_the_same_content_and_refuses_to_overwrite_different(
    vault: Path,
) -> None:
    _write(vault, "n.md", "same", "create")
    assert _write(vault, "n.md", "same", "create")["created"] is False
    with pytest.raises(ObsidianConflictError):
        _write(vault, "n.md", "different", "create")
    assert (vault / "n.md").read_text("utf-8") == "same"


def test_a_create_that_fails_midway_leaves_no_partial_note_and_can_be_retried(
    vault: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    def broken(*_args: object, **_kwargs: object) -> None:
        raise OSError("disk went away")

    with monkeypatch.context() as patched:
        patched.setattr("packages.tools.obsidian.os.link", broken)
        with pytest.raises(OSError, match="disk went away"):
            _write(vault, "half.md", "whole note", "create")

    assert not (vault / "half.md").exists()
    assert [p.name for p in vault.iterdir() if p.name.startswith(".sivart-")] == []
    assert _write(vault, "half.md", "whole note", "create")["created"] is True


def test_create_never_overwrites_an_existing_note(vault: Path) -> None:
    before = (vault / "Ideas.md").read_text("utf-8")
    with pytest.raises(ObsidianConflictError):
        _write(vault, "Ideas.md", "clobber", "create")
    assert (vault / "Ideas.md").read_text("utf-8") == before


def test_append_adds_once_per_key_so_a_retry_does_not_duplicate(vault: Path) -> None:
    assert _write(vault, "Ideas.md", "- added", "append", key="run-1")["appended"] is True
    assert _write(vault, "Ideas.md", "- added", "append", key="run-1")["appended"] is False
    text = (vault / "Ideas.md").read_text("utf-8")
    assert text.count("- added") == 1
    assert text.startswith("alpha beta\nGamma delta\n")
    assert _write(vault, "Ideas.md", "- again", "append", key="run-2")["appended"] is True


def test_append_needs_an_existing_note_and_a_clean_key(vault: Path) -> None:
    with pytest.raises(PathDeniedError):
        _write(vault, "nope.md", "x", "append")
    with pytest.raises(ValueError, match="idempotency"):
        _write(vault, "Ideas.md", "x", "append", key=None)
    with pytest.raises(ValueError, match="idempotency"):
        _write(vault, "Ideas.md", "x", "append", key="--> <script>")


@pytest.mark.parametrize(
    "bad",
    [
        "../escape.md",
        "Daily/../../escape.md",
        "/escape.md",
        ".obsidian/x.md",
        ".hidden.md",
        "notes.txt",
        "missing-folder/x.md",
        "Daily",
    ],
)
def test_write_denies_escapes_hidden_places_other_types_and_new_folders(
    vault: Path, bad: str
) -> None:
    with pytest.raises((PathDeniedError, ValidationError)):
        _write(vault, bad, "x", "create")
    assert not (vault.parent / "escape.md").exists()
    assert not (vault / ".obsidian" / "x.md").exists()


def test_write_refuses_to_follow_a_symlinked_folder(vault: Path, tmp_path: Path) -> None:
    outside = tmp_path / "outside"
    outside.mkdir()
    make_symlink(vault / "Linked", outside, directory=True)
    with pytest.raises(PathDeniedError):
        _write(vault, "Linked/x.md", "x", "create")
    assert list(outside.iterdir()) == []


def test_vault_tools_are_absent_without_a_vault_and_present_with_one() -> None:
    assert vault_tools(None) == ()
    assert [t.name for t in vault_tools(Path("."))] == [
        "obsidian.search",
        "obsidian.read",
        "obsidian.write",
    ]
