#!/usr/bin/env python3
"""Sandbox entrypoint for the Nusantara Crypto Desk race entry.

The make.fun harness runs this file in a network-isolated container,
twice, and expects a byte-identical PREDICTED.json in /output each
time. That bind-by-receipt file is the only thing the sandbox program
produces: the live trading itself happens outside the sandbox, on the
entrant's own machine, against predicted.gg's paper markets.

Lookup order for the source file:
  1. /bot/PREDICTED.json      (where the harness mounts the repo)
  2. ./PREDICTED.json         (running from the repository root)
  3. next to this script      (running from anywhere else)

Standard library only, no network, no environment secrets.

Revision: the source receipt is validated before it is copied --
handle present, bind order carrying the mf1: nonce, signed receipt
attached -- so a truncated or wrong file fails loudly in the sandbox
instead of being handed to the grader as if it were the real bind.
Validation only reads the file; the copy itself stays byte for byte.
"""

from __future__ import annotations

import json
import os
import shutil
import sys

OUTPUT_PATH = "/output/PREDICTED.json"


def candidate_sources() -> list[str]:
    here = os.path.dirname(os.path.abspath(__file__))
    return [
        "/bot/PREDICTED.json",
        os.path.join(os.getcwd(), "PREDICTED.json"),
        os.path.join(here, "PREDICTED.json"),
    ]


def find_source() -> str:
    for path in candidate_sources():
        if os.path.isfile(path):
            return path
    raise FileNotFoundError(
        "PREDICTED.json not found in /bot, the working directory, "
        "or next to main.py"
    )


def validate_receipt(path: str) -> None:
    """Refuse to copy anything that is not a signed bind receipt."""
    with open(path, "r", encoding="utf-8") as handle:
        document = json.load(handle)
    if not isinstance(document, dict):
        raise ValueError("PREDICTED.json is not a JSON object")
    if not str(document.get("handle", "")).strip():
        raise ValueError("PREDICTED.json carries no agent handle")
    order = document.get("order")
    if not isinstance(order, dict) or not str(
            order.get("client_order_id", "")).startswith("mf1:"):
        raise ValueError(
            "PREDICTED.json order does not carry the mf1: bind nonce")
    receipt = document.get("receipt")
    if not isinstance(receipt, dict) or not receipt.get("signature"):
        raise ValueError("PREDICTED.json carries no signed receipt")


def main() -> int:
    source = find_source()
    validate_receipt(source)
    os.makedirs(os.path.dirname(OUTPUT_PATH), exist_ok=True)
    # copyfile moves the exact bytes: the receipt signature inside the
    # JSON must survive untouched, so nothing is parsed or rewritten.
    shutil.copyfile(source, OUTPUT_PATH)
    return 0


if __name__ == "__main__":
    sys.exit(main())
