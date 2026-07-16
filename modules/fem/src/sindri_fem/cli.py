from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

from pydantic import ValidationError

from .analysis import analyze_model
from .models import load_model
from .reporting import write_html_report, write_json_report


EXIT_CODES = {"PASS": 0, "FAIL": 4, "UNVERIFIED": 3, "INVALID": 2}


def _parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(prog="sindri-fem", description="Sindri structural FEM module")
    subparsers = parser.add_subparsers(dest="command", required=True)
    validate = subparsers.add_parser("validate", help="Validate model schema and references")
    validate.add_argument("model", type=Path)
    analyze = subparsers.add_parser("analyze", help="Analyze a model and emit JSON/HTML reports")
    analyze.add_argument("model", type=Path)
    analyze.add_argument("--out", type=Path, required=True)
    return parser


def main(argv: list[str] | None = None) -> int:
    args = _parser().parse_args(argv)
    try:
        model = load_model(args.model)
    except (OSError, ValueError, ValidationError) as error:
        payload = {"status": "INVALID", "model": str(args.model), "error": str(error)}
        print(json.dumps(payload, ensure_ascii=False, indent=2), file=sys.stderr)
        return EXIT_CODES["INVALID"]

    if args.command == "validate":
        print(json.dumps({"status": "VALID", "model": str(args.model), "name": model.metadata.name}, ensure_ascii=False))
        return 0

    try:
        report = analyze_model(model)
        args.out.mkdir(parents=True, exist_ok=True)
        json_path = args.out / "report.json"
        html_path = args.out / "report.html"
        log_path = args.out / "solver.log"
        write_json_report(report, json_path)
        write_html_report(model, report, html_path)
        log_path.write_text(
            "\n".join(
                (
                    f"status={report['status']}",
                    f"solver={report['solver']['name']} {report['solver']['version']}",
                    f"runtime_seconds={report['solver']['runtime_seconds']:.6f}",
                    f"critical_case={report['summary']['max_deflection']['case']}",
                    f"critical_member={report['summary']['critical_member']['member']}",
                    f"critical_joint={report['summary']['critical_joint']['id']}",
                )
            )
            + "\n",
            encoding="utf-8",
        )
    except Exception as error:  # Solver failures must become explicit INVALID results.
        payload = {"status": "INVALID", "model": str(args.model), "error": f"{type(error).__name__}: {error}"}
        args.out.mkdir(parents=True, exist_ok=True)
        write_json_report(payload, args.out / "report.json")
        print(json.dumps(payload, ensure_ascii=False, indent=2), file=sys.stderr)
        return EXIT_CODES["INVALID"]

    print(
        json.dumps(
            {
                "status": report["status"],
                "report_json": str(json_path),
                "report_html": str(html_path),
                "runtime_seconds": report["solver"]["runtime_seconds"],
            },
            ensure_ascii=False,
        )
    )
    return EXIT_CODES[report["status"]]


if __name__ == "__main__":
    raise SystemExit(main())
