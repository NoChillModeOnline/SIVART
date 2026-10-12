"""Create a local, git-ignored .env with random dev-only secrets.

Refuses to overwrite an existing .env. Never prints secret values.
Run: .venv/bin/python scripts/gen_dev_secrets.py
"""

import base64
import os
import secrets
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
TARGET = ROOT / ".env"
TEMPLATES = (ROOT / ".env.example", ROOT / "docs" / "env.example.txt")

DB_USER = "sivart"
DB_NAME = "sivart"
OWNER_ONLY = 0o600


def build_values() -> dict[str, str]:
    password = secrets.token_hex(24)
    return {
        "POSTGRES_USER": DB_USER,
        "POSTGRES_DB": DB_NAME,
        "POSTGRES_PASSWORD": password,
        "DATABASE_URL": f"postgresql+asyncpg://{DB_USER}:{password}@localhost:5432/{DB_NAME}",
        "REDIS_URL": "redis://localhost:6379/0",
        "SESSION_SIGNING_KEY": secrets.token_urlsafe(48),
        # 32 random bytes, urlsafe-base64: valid Fernet key format.
        "ENCRYPTION_MASTER_KEY": base64.urlsafe_b64encode(secrets.token_bytes(32)).decode(),
    }


def render(template: str, values: dict[str, str]) -> str:
    lines: list[str] = []
    for line in template.splitlines():
        key, sep, _ = line.partition("=")
        if sep and not line.lstrip().startswith("#") and key in values:
            lines.append(f"{key}={values[key]}")
        else:
            lines.append(line)
    return "\n".join(lines) + "\n"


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


def main() -> int:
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


if __name__ == "__main__":
    raise SystemExit(main())
