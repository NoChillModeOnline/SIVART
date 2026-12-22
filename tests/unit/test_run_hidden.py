import sys

import pytest

from scripts import run_hidden


@pytest.mark.parametrize("code", [0, 7])
def test_the_childs_exit_code_is_returned(code: int) -> None:
    assert run_hidden.main([sys.executable, "-c", f"raise SystemExit({code})"]) == code
