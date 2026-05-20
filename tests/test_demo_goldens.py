import os
import subprocess
import sys
from pathlib import Path

import pytest


pytestmark = pytest.mark.integration


def test_demo_golden_answers_validate():
    if os.getenv("RUN_DB_TESTS") != "1":
        pytest.skip("Set RUN_DB_TESTS=1 to run live database checks")

    root = Path(__file__).resolve().parents[1]
    db_config = root / "config" / "db.toml"
    cmd = [
        sys.executable,
        "scripts/generate_demo_answers.py",
        "--validate",
        "--db-config",
        str(db_config),
    ]
    completed = subprocess.run(
        cmd,
        cwd=root,
        check=False,
        capture_output=True,
        text=True,
        encoding="utf-8",
        env={**os.environ, "PYTHONIOENCODING": "utf-8"},
    )
    if completed.returncode != 0:
        raise AssertionError(completed.stderr or completed.stdout)
