import os
from collections.abc import Iterable
from pathlib import Path


class PathDeniedError(ValueError):
    """A path is outside the approved roots. The message never echoes the path."""


_DENIED = "path is not inside an approved root"


def _is_link(path: Path) -> bool:
    return path.is_symlink() or os.path.isjunction(path)


def resolve_within(candidate: str | os.PathLike[str], roots: Iterable[Path]) -> Path:
    """Return the real path of ``candidate`` if it sits inside an approved root.

    Denies traversal, missing paths, and any symlink or NTFS junction between the root and the
    target, even one that points back inside the root: skills only ever see what the owner approved.
    """
    target = Path(os.path.abspath(candidate))
    for root in roots:
        abs_root = Path(os.path.abspath(root))
        if not target.is_relative_to(abs_root):
            continue
        current = abs_root
        for part in target.relative_to(abs_root).parts:
            current = current / part
            if _is_link(current):
                raise PathDeniedError(_DENIED)
        try:
            resolved = target.resolve(strict=True)
        except (OSError, RuntimeError) as exc:
            raise PathDeniedError(_DENIED) from exc
        if not resolved.is_relative_to(abs_root.resolve()):
            raise PathDeniedError(_DENIED)
        return resolved
    raise PathDeniedError(_DENIED)
