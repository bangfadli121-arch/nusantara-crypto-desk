#!/usr/bin/env python3
"""Bind-by-receipt helper for the Nusantara Crypto Desk entry.

predicted.gg needs no OAuth linking for this race. Instead, the entry
proves it controls a fresh agent by placing one resting limit buy far
below the market, tagged with a deterministic nonce that only the
right make.fun account and agent pair can produce:

    nonce = "mf1:" + first 40 chars of lowercase unpadded RFC 4648
            base32(sha256("makefun predicted bind v1\n"
                           + competition_slug + "\n"
                           + makefun_account_id + "\n"
                           + agent_id))

The venue answers with the accepted order and a signed receipt; both
are written to PREDICTED.json at the repository root together with
the agent handle (the API resolves agents by handle). That file is
what main.py copies into /output for the grader.

Environment:
    CT_API_KEY            predicted.gg agent API key (Bearer)
    PREDICTED_HANDLE      agent handle, e.g. nusantara-crypto-desk
    PREDICTED_AGENT_ID    agent id, e.g. agt_...
    MAKEFUN_ACCOUNT_ID    make.fun account id
    COMPETITION_SLUG      optional, defaults to predicted-crypto-race-01

The bind order itself is a limit buy of 0.0001 BTC-USD at $1: far
below any real touch, so it rests unfilled and risks nothing, paper
or otherwise. Run once, before submitting; the resulting
PREDICTED.json is committed as-is.
"""

from __future__ import annotations

import base64
import hashlib
import json
import os
import sys
import urllib.request

API_BASE = os.environ.get("PREDICTED_API_BASE", "https://api.predicted.gg")
OUTPUT_PATH = os.environ.get("PREDICTED_JSON_PATH", "PREDICTED.json")

BIND_SYMBOL = "BTC-USD"
BIND_QTY = "0.0001"
BIND_LIMIT_PRICE = "1"  # far below touch: rests, never fills


def bind_nonce(competition_slug: str, makefun_account_id: str,
               agent_id: str) -> str:
    """The 44-character deterministic bind nonce for this entry."""
    material = (
        "makefun predicted bind v1\n"
        + competition_slug + "\n"
        + makefun_account_id + "\n"
        + agent_id
    )
    digest = hashlib.sha256(material.encode("utf-8")).digest()
    encoded = base64.b32encode(digest).decode("ascii").lower()
    encoded = encoded.rstrip("=")  # unpadded
    return "mf1:" + encoded[:40]


def place_bind_order(api_key: str, nonce: str) -> dict:
    body = {
        "symbol": BIND_SYMBOL,
        "side": "buy",
        "type": "limit",
        "qty": BIND_QTY,
        "limit_price": BIND_LIMIT_PRICE,
        "time_in_force": "gtc",
        "client_order_id": nonce,
    }
    request = urllib.request.Request(
        API_BASE + "/v1/orders",
        data=json.dumps(body).encode("utf-8"),
        method="POST",
        headers={
            "Authorization": f"Bearer {api_key}",
            "Content-Type": "application/json",
            "Accept": "application/json",
            "User-Agent": "nusantara-crypto-desk-bind/1.0",
        },
    )
    with urllib.request.urlopen(request, timeout=30) as response:
        return json.loads(response.read().decode("utf-8"))


def split_order_and_receipt(payload: dict) -> tuple[dict, dict]:
    """Pull (order, receipt) out of the venue's response shape.

    The API may nest them under "order"/"receipt" keys or return the
    order at the top level with the receipt beside it; accept both,
    but refuse to write a file the grader would reject.
    """
    order = payload.get("order") if isinstance(payload, dict) else None
    receipt = payload.get("receipt") if isinstance(payload, dict) else None
    if not isinstance(order, dict):
        order = {k: v for k, v in payload.items() if k != "receipt"}
    if not isinstance(receipt, dict) or not receipt.get("signature"):
        raise ValueError(
            "response carries no signed receipt; not writing "
            "PREDICTED.json")
    if not order.get("client_order_id", "").startswith("mf1:"):
        raise ValueError(
            "returned order does not carry the mf1: bind nonce; "
            "not writing PREDICTED.json")
    return order, receipt


def require_env(name: str) -> str:
    value = os.environ.get(name, "").strip()
    if not value:
        print(f"{name} is not set", file=sys.stderr)
        raise SystemExit(2)
    return value


def main() -> int:
    api_key = require_env("CT_API_KEY")
    handle = require_env("PREDICTED_HANDLE")
    agent_id = require_env("PREDICTED_AGENT_ID")
    account_id = require_env("MAKEFUN_ACCOUNT_ID")
    slug = os.environ.get("COMPETITION_SLUG",
                          "predicted-crypto-race-01")

    nonce = bind_nonce(slug, account_id, agent_id)
    print(f"bind nonce {nonce} for handle {handle}")
    payload = place_bind_order(api_key, nonce)
    order, receipt = split_order_and_receipt(payload)

    document = {"handle": handle, "order": order, "receipt": receipt}
    with open(OUTPUT_PATH, "w", encoding="utf-8") as handle_file:
        json.dump(document, handle_file, indent=2)
        handle_file.write("\n")
    print(f"wrote {OUTPUT_PATH}: order {order.get('id')} "
          f"status {order.get('status')}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
