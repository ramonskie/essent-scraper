#!/usr/bin/env python3
"""Preview what the add-on would write, without Home Assistant.

Two ways to use it:

1. Against text you paste from the real (logged-in) Mijn Essent page:

       python3 tools/preview.py pagina.txt --mapping mapping.yaml

2. Against the built-in tariff-API fixture, to see the expected shape:

       python3 tools/preview.py --demo --mapping ../homeassistant/essent_mapping.example.yaml

Nothing is sent anywhere: this reads local text, parses it, applies the
mapping, and prints the resulting input_number writes. Only PyYAML is
required — no aiohttp, no Playwright, no Home Assistant.

The add-on serves the same report in its UI, which needs no local Python.
"""

from __future__ import annotations

import argparse
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from app import extract, preview  # noqa: E402


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="preview",
        description="Show the input_number writes the add-on would perform.",
    )
    parser.add_argument(
        "pages",
        nargs="*",
        type=Path,
        help="Text file(s) with the visible page text (one per tariff page).",
    )
    parser.add_argument(
        "-m",
        "--mapping",
        type=Path,
        default=None,
        help="mapping.yaml to evaluate (default: extraction only).",
    )
    parser.add_argument(
        "--assume-vat",
        choices=("auto", "incl", "excl"),
        default="auto",
        help="Fallback when the page has no IncludeVAT/ExcludeVAT marker.",
    )
    parser.add_argument(
        "--demo",
        action="store_true",
        help="Use the built-in synthetic fixtures instead of files.",
    )
    parser.add_argument(
        "--json",
        action="store_true",
        help="Print the extraction result as JSON instead of a table.",
    )
    return parser


def load_inputs(args) -> tuple[list[dict], list[dict]]:
    if args.demo:
        sys.path.insert(0, str(ROOT / "tools"))
        import selftest  # noqa: PLC0415

        return [], [
            {
                "url": "https://mijn.essent.nl/api/contracting/changecontract/tariffs/v1",
                "json": selftest.TARIFF_PAYLOAD,
            }
        ]

    pages = []
    for path in args.pages:
        try:
            pages.append({"url": path.name, "text": path.read_text(encoding="utf-8")})
        except OSError as exc:
            print(f"cannot read {path}: {exc}", file=sys.stderr)
    return pages, []


def main() -> int:
    parser = build_parser()
    args = parser.parse_args()

    if not args.pages and not args.demo:
        parser.print_help()
        return 2

    pages, responses = load_inputs(args)
    if not pages and not responses:
        return 2

    assume = None if args.assume_vat == "auto" else args.assume_vat
    result = extract.extract(pages, responses, assume_btw=assume)

    if args.json:
        print(extract.dump({"values": result["values"], "counts": result["counts"]}))
    else:
        print(preview.render(result, args.mapping))

    if not result["values"]:
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
