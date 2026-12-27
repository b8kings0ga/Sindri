from __future__ import annotations

import argparse
import json
from pathlib import Path

from .reconstruct import reconstruct_capture, validate_capture


def main() -> int:
    parser = argparse.ArgumentParser(prog="sindri-space")
    commands = parser.add_subparsers(dest="command", required=True)
    validate = commands.add_parser("validate-capture")
    validate.add_argument("capture", type=Path)
    reconstruct = commands.add_parser("reconstruct")
    reconstruct.add_argument("capture", type=Path)
    reconstruct.add_argument("--out", type=Path, required=True)
    reconstruct.add_argument("--confirmations", type=Path)
    arguments = parser.parse_args()
    if arguments.command == "validate-capture":
        result = validate_capture(arguments.capture)
    else:
        result = reconstruct_capture(arguments.capture, arguments.out, arguments.confirmations)
    print(json.dumps(result, ensure_ascii=False))
    return 0
