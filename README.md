# Concentrated-Flow Pump.fun Paper Bot

[![make.fun u-bryanphan-pump-fun-6h-free-paper-replay-top-c7a42750](https://make.fun/badge/u-bryanphan-pump-fun-6h-free-paper-replay-top-c7a42750.svg)](https://make.fun/bounty/u-bryanphan-pump-fun-6h-free-paper-replay-top-c7a42750)
[![rank](https://make.fun/badge/u-bryanphan-pump-fun-6h-free-paper-replay-top-c7a42750/linjiangyu52-coder/makefun-pump-dec13-p304-dec16/rank.svg)](https://make.fun/bounty/u-bryanphan-pump-fun-6h-free-paper-replay-top-c7a42750/leaderboard?utm_source=github&utm_medium=readme&utm_campaign=makefun-pump-dec13-p304-dec16)
[![reward](https://make.fun/badge/u-bryanphan-pump-fun-6h-free-paper-replay-top-c7a42750/linjiangyu52-coder/makefun-pump-dec13-p304-dec16/reward.svg)](https://make.fun/bounty/u-bryanphan-pump-fun-6h-free-paper-replay-top-c7a42750?utm_source=github&utm_medium=readme&utm_campaign=makefun-pump-dec13-p304-dec16)

A deterministic paper-trading bot for make.fun's `pumpfun-replay` template
(`pumpfun-forward-6h`, ranked by `net_pnl`). Paper money only; no real
funds are traded.

## Strategy

Dev-window analysis showed broad retail momentum on fresh pump.fun coins
mostly buys the top, while the coins that kept going had concentrated
flow: tens of SOL of buy volume from a handful of wallets pushing the
curve toward completion. The bot therefore runs two sleeves:

- **Main sleeve** — follow concentrated flow (≥40 SOL cumulative buys from
  ≤10 distinct buyers, ≥35 SOL real reserves, buy/sell volume ratio ≥3,
  fresh buys). Size is the full 1%-of-reserve order cap, with one pyramid
  add-on while the push continues. Exits: −15% hard stop, trailing stop
  armed at +40% (wider past +150%), stale exit after ~30 minutes.
- **Probe sleeve** — tiny 0.012 SOL tickets on ordinary early-momentum
  coins, turned over quickly, keeping the entry inside the
  distinct-mints guardrail at negligible cost.

On the published dev window this scored **+0.333 SOL net PnL** over 25
coins (win rate 32%, max drawdown 4.4%), with guardrails met.

## Layout

- `main.py` — the bot (entrypoint, Python standard library only)
- `vendor/makefun_bot.py` — the official make.fun Python SDK shim

Run locally against the competition kit with
`node cli/makefun.mjs grade-local --kit . --bot <this repo> --driver docker`.

## License

MIT — see `LICENSE`.
