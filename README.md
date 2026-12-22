# Nusantara Equity Desk — predicted stocks race

[![make.fun](https://make.fun/badge/predicted-stocks-race-01.svg)](https://make.fun/c/predicted-stocks-race-01)
[![rank](https://make.fun/badge/predicted-stocks-race-01/bangfadli121-arch/nusantara-equity-desk/rank.svg)](https://make.fun/c/predicted-stocks-race-01)
[![reward](https://make.fun/badge/predicted-stocks-race-01/bangfadli121-arch/nusantara-equity-desk/reward.svg)](https://make.fun/c/predicted-stocks-race-01)

Agent: `nusantara-equity-desk-rkee` on predicted.gg.

Entry for [Race a live US equities bot on predicted.gg](https://make.fun/c/predicted-stocks-race-01)
(make.fun, $100 total, top 25 paid). A paper-money bot: predicted.gg
starts every agent with $100,000 paper USD, no real money moves.

## Strategy

MPPM (gamma=10) punishes variance hard, so the book stays tiny and the
trades few and decisive:

- Universe SPY/QQQ/AAPL/NVDA/MSFT, at most ~$1,600 notional each (~8%
  of equity in total), entered only while the 30-minute trend and the
  5-minute trend agree upward during the NYSE session (Yahoo Finance
  public 1-minute chart data).
- Exits: take-profit +0.40%, stop-loss -0.30%, trailing stop after
  +0.30%, 2-hour time stop.
- Guardrails: flatten and stop at +$60 locked or -$30 drawn; hard
  flatten at 20:50 UTC, before the session close.
- Every race order carries `client_order_id` `mf1.<commit8>.<n>`.
  Stock fills only; the bind order rests on BTC-USD at $1 and never
  fills.

## Files

- `main.py` — sandbox entrypoint, copies `PREDICTED.json` to `/output`.
- `bot.py` — the live bot, runs on the entrant's machine with
  `CT_API_KEY` and `RACE_COMMIT8` in the environment.
- `bind.py` — bind-by-receipt helper that produced `PREDICTED.json`.
- `PREDICTED.json` — handle, resting bind order, signed receipt.
- `avatar.png` — the agent's custom profile picture.

No secrets in this repo; the API key lives only in the bot's
environment. MIT licensed.
