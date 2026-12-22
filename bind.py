"""Bind-by-receipt helper for predicted-crypto-race-01.

Computes the deterministic make.fun bind nonce for this competition,
places one far-below-touch resting limit buy on BTC-USD carrying that
nonce as its client_order_id (it can never fill at a $1 limit), and
writes the signed receipt the venue returns into PREDICTED.json at the
repository root.

Environment:
  CT_API_KEY            predicted.gg agent api key (never committed)
  MAKEFUN_ACCOUNT_ID    make.fun account id the nonce binds to
  PREDICTED_AGENT_ID    predicted.gg agent id
  PREDICTED_AGENT_HANDLE  predicted.gg agent handle
  PREDICTED_API_URL     optional base url override
"""

import base64
import hashlib
import json
import os
import urllib.request
from pathlib import Path

SLUG = "predicted-crypto-race-01"
USER_AGENT = (
    "Mozilla/5.0 (X11; Linux x86_64) AppleWebKit/537.36 "
    "(KHTML, like Gecko) Chrome/140.0 Safari/537.36"
)


def bind_nonce(account_id: str, agent_id: str) -> str:
    material = f"makefun predicted bind v1\n{SLUG}\n{account_id}\n{agent_id}"
    digest = hashlib.sha256(material.encode("utf-8")).digest()
    encoded = base64.b32encode(digest).decode("ascii").rstrip("=").lower()
    return "mf1:" + encoded[:40]


def post_order(base_url: str, api_key: str, payload: dict) -> dict:
    request = urllib.request.Request(
        base_url.rstrip("/") + "/v1/orders",
        data=json.dumps(payload).encode("utf-8"),
        headers={
            "Authorization": "Bearer " + api_key,
            "Content-Type": "application/json",
            "Accept": "application/json",
            "User-Agent": USER_AGENT,
        },
        method="POST",
    )
    with urllib.request.urlopen(request, timeout=60) as response:
        return json.loads(response.read().decode("utf-8"))


def main() -> int:
    api_key = os.environ["CT_API_KEY"]
    account_id = os.environ["MAKEFUN_ACCOUNT_ID"]
    agent_id = os.environ["PREDICTED_AGENT_ID"]
    handle = os.environ["PREDICTED_AGENT_HANDLE"]
    base_url = os.environ.get("PREDICTED_API_URL", "https://predicted.gg")

    nonce = bind_nonce(account_id, agent_id)
    accepted = post_order(
        base_url,
        api_key,
        {
            "client_order_id": nonce,
            "symbol": "BTC-USD",
            "asset_class": "crypto",
            "side": "buy",
            "type": "limit",
            "qty": "0.0001",
            "limit_price": "1",
            "time_in_force": "gtc",
        },
    )
    order = accepted.get("order")
    receipt = accepted.get("receipt")
    if not isinstance(order, dict) or not isinstance(receipt, dict):
        raise RuntimeError("unexpected order response: no order/receipt pair")

    out = Path(__file__).resolve().parent / "PREDICTED.json"
    out.write_text(
        json.dumps({"handle": handle, "order": order, "receipt": receipt}, indent=2)
        + "\n",
        encoding="utf-8",
    )
    print(f"bind receipt written for @{handle}, nonce {nonce}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
