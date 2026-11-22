"""The dbt project (dbt/) must rebuild the original SQL pipeline exactly, and its tests must catch bad loads.

Needs `pip install -r requirements-dbt.txt` (Python 3.10+); skipped when dbt isn't installed.
"""
import json
import os
import shutil
import subprocess
import sys
from pathlib import Path

import duckdb
import pytest

import pipeline

DBT = shutil.which("dbt", path=str(Path(sys.executable).parent)) or shutil.which("dbt")
pytestmark = pytest.mark.skipif(DBT is None, reason="dbt is not installed (pip install -r requirements-dbt.txt)")

PROJECT = pipeline.ROOT / "dbt"

# Original table -> dbt model. Every other table keeps its name.
RENAMED = {
    "tickets": "fct_tickets",
    "qa_long": "fct_qa_criterion_results",
    "qa_scored": "fct_qa_evaluations",
    "calibration_long": "fct_calibration_judgements",
    "calibration_consensus": "fct_calibration_consensus",
}
TABLES = [*RENAMED, "rubric", *pipeline.EXPORT_TABLES]


def dbt_build(raw_dir: Path, work: Path) -> tuple:
    """Run `dbt build` on raw_dir into a fresh database. Returns (exit code, {test or model name: status})."""
    env = {**os.environ, "DBT_RAW_DIR": str(raw_dir), "DBT_DUCKDB_PATH": str(work / "dbt.duckdb")}
    proc = subprocess.run(
        [DBT, "build", "--project-dir", str(PROJECT), "--profiles-dir", str(PROJECT),
         "--target-path", str(work / "target"), "--log-path", str(work / "logs")],
        env=env, capture_output=True, text=True)
    results = json.loads((work / "target" / "run_results.json").read_text())["results"]
    # unique_id is "<type>.<project>.<name>[.<hash>]"
    return proc.returncode, {r["unique_id"].split(".")[2]: r["status"] for r in results}, proc.stdout


@pytest.fixture(scope="module")
def built(raw_dir, tmp_path_factory):
    work = tmp_path_factory.mktemp("dbt")
    code, statuses, log = dbt_build(raw_dir, work)
    con = duckdb.connect(str(work / "dbt.duckdb"), read_only=True)
    yield code, statuses, log, con
    con.close()


def test_dbt_build_passes_every_model_and_test(built):
    code, statuses, log, _ = built
    assert code == 0, log[-3000:]
    assert set(statuses.values()) <= {"success", "pass", "no-op"}   # exposures are listed as no-op
    assert {k for k, s in statuses.items() if s == "no-op"} == {"support_dashboard", "ask_the_data_agent"}
    assert sum(s == "pass" for s in statuses.values()) >= 70     # data tests
    assert {"reconcile_raw_to_clean_tickets", "reconcile_ticket_totals_across_reports",
            "reconcile_qa_evaluation_totals", "reconcile_data_quality_counts"} <= set(statuses)


@pytest.mark.parametrize("table", TABLES)
def test_dbt_output_matches_the_original_sql(built, full, table):
    """Same columns, types, values and row order as the original pipeline: the migration changed nothing."""
    _, _, _, con = built
    original = full.table(table).df()
    migrated = con.table(RENAMED.get(table, table)).df()
    assert list(migrated.columns) == list(original.columns)
    assert list(migrated.dtypes) == list(original.dtypes)
    assert migrated.equals(original)


def test_dbt_tests_catch_a_bad_load(raw_dir, tmp_path):
    """A load with a duplicated QA evaluation and an unknown channel must fail the build, on the right tests."""
    bad = tmp_path / "raw"
    shutil.copytree(raw_dir, bad)
    qa = (bad / "qa_evaluations.csv").read_text().splitlines()
    (bad / "qa_evaluations.csv").write_text("\n".join(qa + [qa[1]]) + "\n")
    tickets = (bad / "tickets.csv").read_text().splitlines()
    tickets[1] = tickets[1].replace(",chat,", ",fax,", 1)
    (bad / "tickets.csv").write_text("\n".join(tickets) + "\n")

    code, statuses, _ = dbt_build(bad, tmp_path)
    assert code != 0
    assert statuses["unique_stg_qa_evaluations_evaluation_id"] == "fail"
    channel_test = next(k for k in statuses if k.startswith("accepted_values_fct_tickets_channel"))
    assert statuses[channel_test] == "fail"
