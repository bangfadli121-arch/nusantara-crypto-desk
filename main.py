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
"""

from __future__ import annotations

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


def main() -> int:
    source = find_source()
    os.makedirs(os.path.dirname(OUTPUT_PATH), exist_ok=True)
    # copyfile moves the exact bytes: the receipt signature inside the
    # JSON must survive untouched, so nothing is parsed or rewritten.
    shutil.copyfile(source, OUTPUT_PATH)
    return 0


if __name__ == "__main__":
    sys.exit(main())
