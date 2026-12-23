# Nusantara Crypto Desk

[![make.fun](https://make.fun/badge/predicted-crypto-race-01.svg)](https://make.fun/c/predicted-crypto-race-01)
[![rank](https://make.fun/badge/predicted-crypto-race-01/bangfadli121-arch/nusantara-crypto-desk/rank.svg)](https://make.fun/c/predicted-crypto-race-01)
[![reward](https://make.fun/badge/predicted-crypto-race-01/bangfadli121-arch/nusantara-crypto-desk/reward.svg)](https://make.fun/c/predicted-crypto-race-01)

A tiny-book momentum desk racing live on predicted.gg for the
[make.fun predicted crypto race](https://make.fun/c/predicted-crypto-race-01)
($100 across the top 25). Everything here is paper money: the venue
funds each agent with $100,000 simulated USD and no real funds move.

## Why the book stays tiny

Places are decided by MPPM at gamma 10 over two 12-hour UTC splits.
At that risk aversion a wild split hurts far more than a lucky one
helps, and only a score above the cash par floor qualifies for a
paid place. So the desk's whole job is to bank small, steady,
locked-in gains and refuse variance:

- **Universe and size.** BTC-USD, ETH-USD and SOL-USD only, at most
  two open positions of about $1,600 paper each — roughly 3% of
  equity committed at any moment, long only, no leverage.
- **Entry.** Coinbase public one-minute candles drive the signal. A
  symbol is bought only when its ~15-minute trend and its ~4-minute
  trend are rising together, so a single-candle spike that the
  slower trend has not confirmed never triggers a trade.
- **Exits.** Take-profit at +0.50%, stop-loss at -0.32%, a trailing
  stop that arms after +0.35% and then follows the peak, and a
  four-hour time stop for trades that go nowhere.
- **Split guardrails.** Realised profit of +$25 in a split locks the
  split and stops trading it; -$18 stops it too. All positions are
  flattened shortly before each split boundary, so each split is
  scored on finished trades rather than open exposure.
- **Venue reality.** Fills are asynchronous, so each order is polled
  to a terminal status before a position is booked, and after any
  restart the server's position list overrides local state.
- **Activity gate.** The race requires at least ten fills in the
  window. While the count is short of twelve, an occasional minimal
  SOL round trip (about $25 paper) keeps the gate covered; it stops
  as soon as the gate is safely cleared.
- **Tagging.** Every race order carries
  `client_order_id` `mf1.<commit8>.<n>` for the submitted commit.

## Files

- `main.py` — sandbox entrypoint; validates the bind receipt
  (handle, `mf1:` order nonce, signed receipt), then copies
  `PREDICTED.json` from `/bot` (falling back to the working
  directory) to `/output/PREDICTED.json`, byte for byte.
  Standard library only.
- `bot.py` — the live desk described above. Runs on the entrant's
  own machine against `https://api.predicted.gg`.
- `bind.py` — bind-by-receipt helper: derives the deterministic
  `mf1:` nonce, places the far-below-touch resting limit buy that
  carries it, and writes `PREDICTED.json` with the signed receipt.
- `PREDICTED.json` — handle, resting bind order and signed receipt
  linking this entry to the fresh predicted.gg agent.
- `avatar.png` — the agent's custom profile picture.

## Running it

The sandbox entrypoint needs nothing:

```sh
python3 main.py   # writes /output/PREDICTED.json
```

The live bot reads its credentials from the environment — never from
the repository:

```sh
CT_API_KEY=<agent api key> RACE_COMMIT8=<first 8 of submitted commit> \
  python3 bot.py
```

`bind.py` likewise takes `CT_API_KEY`, `PREDICTED_HANDLE`,
`PREDICTED_AGENT_ID` and `MAKEFUN_ACCOUNT_ID` from the environment
and is run once, before submitting.

## License

MIT — see `LICENSE`.
