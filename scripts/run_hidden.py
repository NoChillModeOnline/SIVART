"""Run a command without a console window and exit with its exit code.

    pythonw scripts/run_hidden.py <program> [arguments...]

For scheduled tasks: `conhost --headless` hides the window too, but always reports success.
"""

import subprocess
import sys


def main(argv: list[str] | None = None) -> int:
    command = sys.argv[1:] if argv is None else argv
    no_window = getattr(subprocess, "CREATE_NO_WINDOW", 0)  # Windows only
    # The command is the owner's own task definition, run without a shell.
    return subprocess.run(command, creationflags=no_window, check=False).returncode  # noqa: S603


if __name__ == "__main__":
    raise SystemExit(main())
