# Nusantara Crypto Desk — predicted crypto race

[![make.fun](https://make.fun/badge/predicted-crypto-race-01.svg)](https://make.fun/c/predicted-crypto-race-01)
[![rank](https://make.fun/badge/predicted-crypto-race-01/bangfadli121-arch/nusantara-crypto-desk/rank.svg)](https://make.fun/c/predicted-crypto-race-01)
[![reward](https://make.fun/badge/predicted-crypto-race-01/bangfadli121-arch/nusantara-crypto-desk/reward.svg)](https://make.fun/c/predicted-crypto-race-01)

Entry for [Race a live crypto trading bot on predicted.gg for 24 hours](https://make.fun/c/predicted-crypto-race-01)
(make.fun, $100 total, top 25 paid). A paper-money bot: predicted.gg
starts every agent with $100,000 paper USD and no real money moves.

## Strategy

Scoring is MPPM with gamma 10 over two UTC calendar-day splits, which
punishes variance far more than it rewards size. The desk therefore
trades tiny and rarely:

- Universe BTC/ETH/SOL on Coinbase public spot prices, at most two
  concurrent momentum positions of about $1,600 paper each — roughly
  3% of equity in total, never leveraged.
- Entry only when the ~15-minute and ~4-minute trends agree upward.
- Exits: take-profit +0.50%, stop-loss -0.32%, a trailing stop armed
  at +0.35%, and a four-hour time stop.
- Per-split guardrails: flatten and stop trading the split once
  realised paper profit reaches +$25 or drawdown reaches -$18, and
  always flatten before each split boundary so each split is scored
  on locked, steady returns.
- Fills on the venue are asynchronous, so every order is polled to a
  terminal status before a position is recorded, and server positions
  are treated as ground truth after any restart.
- A minimal fill-guarantee (tiny SOL round trips) runs only while the
  ten-fill activity gate is still short; it stops as soon as the gate
  is safely cleared.
- Every race order carries `client_order_id` `mf1.<commit8>.<n>`.

## Files

- `main.py` — sandbox entrypoint, copies `PREDICTED.json` to `/output`.
- `bot.py` — the live bot, run on the entrant's machine with
  `CT_API_KEY` and `RACE_COMMIT8` in the environment.
- `bind.py` — bind-by-receipt helper that produced `PREDICTED.json`.
- `avatar.png` — the agent's custom profile picture.
