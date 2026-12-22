import shutil
import subprocess
import sys
from pathlib import Path

import pytest

SCRIPT = Path(__file__).resolve().parents[2] / "scripts" / "start-sivart.ps1"
SHELL = shutil.which("pwsh") or shutil.which("powershell")


@pytest.mark.skipif(sys.platform != "win32" or SHELL is None, reason="Windows launcher")
def test_the_launcher_refuses_to_run_from_the_staging_copy(tmp_path: Path) -> None:
    scripts = tmp_path / "SIVART-staging" / "scripts"
    scripts.mkdir(parents=True)
    shutil.copy(SCRIPT, scripts)

    done = subprocess.run(  # noqa: S603 - fixed argv, a copy of our own script
        [
            str(SHELL),
            "-NoProfile",
            "-ExecutionPolicy",
            "Bypass",
            "-File",
            str(scripts / SCRIPT.name),
        ],
        input="\n",
        capture_output=True,
        text=True,
        timeout=60,
        check=False,
    )

    assert done.returncode == 1
    assert "staging copy" in done.stdout
    assert "==> Database" not in done.stdout
