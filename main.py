"""Sandbox entrypoint for predicted-crypto-race-01.

The grader runs this offline with no secrets. Its only job is to hand
the signed bind receipt to the scorer: copy PREDICTED.json from the
repository root into /output, byte for byte, so the house can read the
agent handle and verify the receipt against predicted.gg.
"""

import shutil
from pathlib import Path


def main() -> int:
    here = Path(__file__).resolve().parent
    source = here / "PREDICTED.json"
    target_dir = Path("/output")
    target_dir.mkdir(parents=True, exist_ok=True)
    shutil.copyfile(source, target_dir / "PREDICTED.json")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
