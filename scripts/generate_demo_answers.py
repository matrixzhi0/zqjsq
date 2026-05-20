from __future__ import annotations

import argparse
import json
import os
import subprocess
import sys
from pathlib import Path
from typing import Any


ROOT = Path(__file__).resolve().parents[1]
DEFAULT_MANIFEST = ROOT / "examples" / "demo_cases.json"


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(description="Generate or validate demo golden answers.")
    parser.add_argument("--db-config", default="config/db.toml", help="Database TOML config path")
    parser.add_argument("--manifest", type=Path, default=DEFAULT_MANIFEST, help="Demo case manifest JSON path")
    parser.add_argument("--case", action="append", help="Optional case id filter, repeatable")
    parser.add_argument("--validate", action="store_true", help="Validate against existing golden outputs instead of rewriting them")
    return parser.parse_args()


def load_manifest(path: Path) -> list[dict[str, Any]]:
    return json.loads(path.read_text(encoding="utf-8"))


def run_case(case: dict[str, Any], db_config: str) -> dict[str, Any]:
    cmd = [
        sys.executable,
        "-m",
        "china_bond_calculator.demo",
        "--db-config",
        db_config,
        *case["args"],
    ]
    env = os.environ.copy()
    env["PYTHONIOENCODING"] = "utf-8"
    proc = subprocess.run(
        cmd,
        cwd=ROOT,
        check=True,
        capture_output=True,
        text=True,
        encoding="utf-8",
        env=env,
    )
    return json.loads(proc.stdout)


def main() -> None:
    args = parse_args()
    cases = load_manifest(args.manifest)
    if args.case:
        allowed = set(args.case)
        cases = [case for case in cases if case["id"] in allowed]
    if not cases:
        raise SystemExit("No demo cases selected")

    mismatches: list[str] = []
    for case in cases:
        payload = run_case(case, args.db_config)
        output_path = ROOT / case["golden_output"]
        output_path.parent.mkdir(parents=True, exist_ok=True)
        if args.validate:
            if not output_path.exists():
                mismatches.append(f"{case['id']}: missing golden file {output_path}")
                continue
            expected = json.loads(output_path.read_text(encoding="utf-8"))
            if payload != expected:
                mismatches.append(f"{case['id']}: output differs from golden file {output_path}")
            continue
        output_path.write_text(json.dumps(payload, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
        print(f"WROTE {output_path.relative_to(ROOT)}")

    if args.validate:
        if mismatches:
            for item in mismatches:
                print(item, file=sys.stderr)
            raise SystemExit(1)
        print(f"Validated {len(cases)} demo cases")


if __name__ == "__main__":
    main()
