from packages.runs.db import artifacts_table, run_events_table


def test_run_children_must_name_their_run() -> None:
    # UNIQUE (run_id, seq) does not constrain NULLs, so a NULL run_id would dodge the ordering.
    assert run_events_table.c.run_id.nullable is False
    assert artifacts_table.c.run_id.nullable is False
