"""Command-line utilities.

Offline commands: schema, validate-input, annotate and config.
Live inference is available through the authorized Django management command.
"""
from __future__ import annotations

import argparse
import json
import os
import sys
from pathlib import Path

from .config import config_from_panelsight
from .contracts import engine_input_from_acquisition, validate_engine_input
from .exceptions import EngineError
from .schemas import PerceptionResult, perception_json_schema


def _load_input(acquisition: str, image: str, scope: str | None):
    data = json.loads(Path(acquisition).read_text(encoding="utf-8"))
    return engine_input_from_acquisition(data, Path(image).read_bytes(), authorization_scope=scope)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="python -m inspection_engine")
    sub = parser.add_subparsers(dest="command", required=True)
    sub.add_parser("schema", help="Print the panelsight.perception.v1 JSON schema")
    sub.add_parser("config", help="Print the effective configuration from PANELSIGHT_* (secrets hidden)")
    v = sub.add_parser("validate-input", help="Validate an AcquisitionOutput JSON and crop PNG offline")
    v.add_argument("acquisition"), v.add_argument("image")
    a = sub.add_parser("annotate", help="Render an annotated PNG for a stored result")
    a.add_argument("acquisition"), a.add_argument("image"), a.add_argument("result"), a.add_argument("output")
    args = parser.parse_args(argv)

    try:
        if args.command == "schema":
            print(json.dumps(perception_json_schema(), indent=2))
            return 0
        config = config_from_panelsight(os.environ)
        if args.command == "config":
            print(json.dumps(config.redacted(), indent=2, default=str))
            return 0
        if args.command == "validate-input":
            image = validate_engine_input(_load_input(args.acquisition, args.image, None), config.limits)
            print(json.dumps({"valid": True, "width": image.width, "height": image.height, "sha256": image.sha256}))
            return 0
        if args.command == "annotate":
            from .annotation import annotate_png
            item = _load_input(args.acquisition, args.image, None)
            image = validate_engine_input(item, config.limits)
            result = PerceptionResult.model_validate_json(Path(args.result).read_text(encoding="utf-8"))
            if result.cropped_sha256 != image.sha256:
                print("Result does not belong to this image.", file=sys.stderr)
                return 2
            with Path(args.output).open("xb") as output:
                output.write(annotate_png(image.rgb, result))
            return 0
    except EngineError as exc:
        print(f"{exc.code}: {exc}", file=sys.stderr)
        return 2
    return 2  # pragma: no cover


if __name__ == "__main__":  # pragma: no cover
    raise SystemExit(main())
