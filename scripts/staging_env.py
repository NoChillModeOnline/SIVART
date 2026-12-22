"""Write the staging clone's .env: fresh secrets and its own database port, vault and token folder.

    python -m scripts.staging_env <staging root> <vault folder> <token folder>

Never overwrites an existing file and never prints a value.
"""

import sys
from pathlib import Path

from scripts import gen_dev_secrets

API_PORT = 8100
DB_PORT = 5433


def staging_values(vault: Path, tokens: Path) -> dict[str, str]:
    values = gen_dev_secrets.build_values()
    for key in ("DATABASE_URL", "MIGRATION_DATABASE_URL"):
        values[key] = values[key].replace("@127.0.0.1:5432/", f"@127.0.0.1:{DB_PORT}/")
    return values | {
        "COMPOSE_PROJECT_NAME": "sivart-staging",  # a bare `docker compose` stays on staging
        "BACKEND_NETWORK": "sivart_staging_backend",  # as scripts/compose.staging.yaml
        "POSTGRES_HOST_PORT": str(DB_PORT),
        "SIVART_API_URL": f"http://127.0.0.1:{API_PORT}",
        "OBSIDIAN_VAULT": vault.as_posix(),
        # Sign-in ids, tokens and the model pick must not be shared with the real install.
        "OUTLOOK_TOKEN_CACHE_DIR": tokens.as_posix(),
    }


def main(argv: list[str] | None = None) -> int:
    root, vault, tokens = (Path(arg) for arg in (sys.argv[1:] if argv is None else argv))
    template = (root / ".env.example").read_text(encoding="utf-8")
    content = gen_dev_secrets.render(template, staging_values(vault, tokens))
    if gen_dev_secrets.write_private(root / ".env", content):
        print("Created the staging .env (values not shown).")
    else:
        print("The staging .env already exists; not overwriting.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
