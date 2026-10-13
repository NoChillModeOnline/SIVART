"""Create or upgrade the local, git-ignored .env with random dev-only secrets.

    .venv/bin/python scripts/gen_dev_secrets.py            # create .env (never overwrites)
    .venv/bin/python scripts/gen_dev_secrets.py --upgrade  # add the least-privilege app role

Never prints secret values. Deliberately import-free so it runs before dependencies exist.
"""

import base64
import os
import secrets
import sys
from pathlib import Path
from urllib.parse import urlsplit, urlunsplit

ROOT = Path(__file__).resolve().parent.parent
TARGET = ROOT / ".env"
TEMPLATES = (ROOT / ".env.example", ROOT / "docs" / "env.example.txt")

DB_USER = "sivart"  # owner: migrations and administration only
APP_DB_USER = "sivart_app"  # must equal packages.policy.db.APP_ROLE (a test enforces this)
DB_NAME = "sivart"
OWNER_ONLY = 0o600
APPENDED_HEADER = "# Added by scripts/gen_dev_secrets.py (not in the template)"


def _database_url(user: str, password: str) -> str:
    return f"postgresql+asyncpg://{user}:{password}@localhost:5432/{DB_NAME}"


def build_values() -> dict[str, str]:
    owner_password = secrets.token_hex(24)
    app_password = secrets.token_hex(24)
    return {
        "POSTGRES_USER": DB_USER,
        "POSTGRES_DB": DB_NAME,
        "POSTGRES_PASSWORD": owner_password,
        "APP_DB_PASSWORD": app_password,
        "DATABASE_URL": _database_url(APP_DB_USER, app_password),
        "MIGRATION_DATABASE_URL": _database_url(DB_USER, owner_password),
        "REDIS_URL": "redis://localhost:6379/0",
        "SESSION_SIGNING_KEY": secrets.token_urlsafe(48),
        # 32 random bytes, urlsafe-base64: valid Fernet key format.
        "ENCRYPTION_MASTER_KEY": base64.urlsafe_b64encode(secrets.token_bytes(32)).decode(),
    }


def _key_of(line: str) -> str | None:
    key, separator, _ = line.partition("=")
    if not separator or line.lstrip().startswith("#"):
        return None
    return key


def parse(content: str) -> dict[str, str]:
    entries: dict[str, str] = {}
    for line in content.splitlines():
        key = _key_of(line)
        if key is not None:
            entries[key] = line.partition("=")[2]
    return entries


def render(template: str, values: dict[str, str]) -> str:
    """Fill `values` into KEY= lines; append any keys the template does not mention."""
    lines: list[str] = []
    seen: set[str] = set()
    for line in template.splitlines():
        key = _key_of(line)
        if key is not None and key in values:
            lines.append(f"{key}={values[key]}")
            seen.add(key)
        else:
            lines.append(line)
    missing = [key for key in values if key not in seen]
    if missing:
        lines.extend(["", APPENDED_HEADER, *(f"{key}={values[key]}" for key in missing)])
    return "\n".join(lines) + "\n"


def upgrade_env(content: str) -> str | None:
    """Split the single owner URL into an owner (migrations) URL and an app-role URL.

    Returns None if the file is already upgraded. Raises ValueError (no secrets in the message)
    if there is nothing sensible to upgrade from.
    """
    entries = parse(content)
    if entries.get("MIGRATION_DATABASE_URL"):
        return None
    owner_url = entries.get("DATABASE_URL", "")
    if not owner_url:
        raise ValueError("DATABASE_URL is empty; nothing to upgrade from")
    parts = urlsplit(owner_url)
    credentials, separator, host = parts.netloc.rpartition("@")
    if not separator:
        raise ValueError("DATABASE_URL has no credentials to replace")
    if credentials.partition(":")[0] == APP_DB_USER:
        raise ValueError(f"DATABASE_URL already uses {APP_DB_USER} but no owner URL is recorded")
    app_password = secrets.token_hex(24)
    app_url = urlunsplit(parts._replace(netloc=f"{APP_DB_USER}:{app_password}@{host}"))
    return render(
        content,
        {
            "DATABASE_URL": app_url,
            "MIGRATION_DATABASE_URL": owner_url,
            "APP_DB_PASSWORD": app_password,
        },
    )


def write_private(path: Path, content: str) -> bool:
    """Create path with mode 600 from the first byte; never follow a symlink or overwrite.

    Returns False if something (file or symlink, even a dangling one) already exists there.
    """
    flags = os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW
    try:
        descriptor = os.open(path, flags, OWNER_ONLY)
    except FileExistsError:
        return False
    with os.fdopen(descriptor, "w", encoding="utf-8") as handle:
        handle.write(content)
    return True


def replace_private(path: Path, content: str) -> None:
    """Atomically replace path via a fresh mode-600 sibling file."""
    temporary = path.with_name(f"{path.name}.{secrets.token_hex(8)}.tmp")
    if not write_private(temporary, content):
        raise FileExistsError(temporary)
    os.replace(temporary, path)


def create() -> int:
    if TARGET.exists() or TARGET.is_symlink():
        print(".env already exists; not overwriting.")
        return 0
    template_path = next((p for p in TEMPLATES if p.exists()), None)
    if template_path is None:
        print("No env template found (.env.example or docs/env.example.txt).", file=sys.stderr)
        return 1
    if not write_private(TARGET, render(template_path.read_text(), build_values())):
        print(".env already exists; not overwriting.")
        return 0
    print(f"Created .env from {template_path.relative_to(ROOT)} (values not shown, mode 600).")
    print(
        "Still blank: OPENAI_API_KEY, ANTHROPIC_API_KEY, DISCORD_BOT_TOKEN, DISCORD_APPLICATION_ID."
    )
    return 0


def upgrade() -> int:
    if TARGET.is_symlink() or not TARGET.is_file():
        print("No regular .env file to upgrade; run without --upgrade first.", file=sys.stderr)
        return 1
    try:
        updated = upgrade_env(TARGET.read_text())
    except ValueError as exc:
        print(f"Cannot upgrade .env: {exc}", file=sys.stderr)
        return 1
    if updated is None:
        print(".env already has MIGRATION_DATABASE_URL; nothing to do.")
        return 0
    replace_private(TARGET, updated)
    print(f"Upgraded .env: DATABASE_URL now uses {APP_DB_USER}; the owner URL moved to")
    print("MIGRATION_DATABASE_URL (values not shown, mode 600). Next: make migrate")
    return 0


def main(argv: list[str] | None = None) -> int:
    arguments = sys.argv[1:] if argv is None else argv
    return upgrade() if "--upgrade" in arguments else create()


if __name__ == "__main__":
    raise SystemExit(main())
