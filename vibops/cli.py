"""``vibops`` on the command line — today, checking audit artefacts offline.

    vibops audit verify-export  <file> [--public-key <pem|json|url>] [--witness <file>] [--json]
    vibops audit verify-receipt <file> [--public-key <pem|json|url>] [--json]

Exit code 0 when the artefact verifies (content and statement), 1 when it does
not or could not be established, 2 for a file that cannot be read.
"""
from __future__ import annotations

import argparse
import json
import sys

from vibops import __version__
from vibops.verify import load_artefact, load_public_keys, load_witness, verify_export, verify_receipt

KEY_HELP = ("the instance's public key: a PEM file, the JSON saved from GET /api/v1/audit/public-key, "
            "or that URL (fetched once, the only network access)")


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(prog="vibops", description="VibOps command line.")
    parser.add_argument("--version", action="version", version=f"vibops {__version__}")
    groups = parser.add_subparsers(dest="group", required=True)

    audit = groups.add_parser("audit", help="check what a VibOps instance handed you, without asking it")
    commands = audit.add_subparsers(dest="command", required=True)

    export = commands.add_parser(
        "verify-export",
        help="a JSON audit export: rows against the digest, signature against the key, anchors against the witness",
    )
    export.add_argument("file", help="the export (JSON; a CEF/LEEF file is reduced to its manifest)")
    export.add_argument("--public-key", metavar="SOURCE", help=KEY_HELP)
    export.add_argument("--witness", metavar="FILE",
                        help="the vibops.audit.anchor events exported from your SIEM (JSON array, JSON lines, Splunk or Datadog export)")
    export.add_argument("--json", action="store_true", help="machine-readable report")

    receipt = commands.add_parser("verify-receipt", help="an intervention receipt: signature against the key")
    receipt.add_argument("file", help="the receipt as JSON (GET /api/v1/receipts/{id})")
    receipt.add_argument("--public-key", metavar="SOURCE", help=KEY_HELP)
    receipt.add_argument("--json", action="store_true", help="machine-readable report")
    return parser


def main(argv: list[str] | None = None) -> int:
    args = build_parser().parse_args(argv)
    try:
        keys = load_public_keys(args.public_key) if args.public_key else None
        doc = load_artefact(args.file)
        if args.command == "verify-export":
            witness = load_witness(args.witness) if args.witness else None
            report = verify_export(doc, keys, witness)
        else:
            report = verify_receipt(doc, keys)
    except (OSError, ValueError) as exc:  # json.JSONDecodeError is a ValueError
        print(f"vibops: {exc}", file=sys.stderr)
        return 2
    print(json.dumps(report.as_dict(), indent=2, ensure_ascii=False) if args.json else report.render())
    return 0 if report.verified else 1


if __name__ == "__main__":  # pragma: no cover
    sys.exit(main())
