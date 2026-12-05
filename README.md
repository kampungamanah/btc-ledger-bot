# btc-ledger-bot

![Bounty](https://make.fun/badge/u-elha-btc-ledger-trade-14-assets-keep-the-most-2f05f6c4.svg)
![Rank](https://make.fun/badge/u-elha-btc-ledger-trade-14-assets-keep-the-most-2f05f6c4/kampungamanah/btc-ledger-bot/rank.svg)
![Reward](https://make.fun/badge/u-elha-btc-ledger-trade-14-assets-keep-the-most-2f05f6c4/kampungamanah/btc-ledger-bot/reward.svg)

Bounty: [BTC Ledger: Trade 14 Assets, Keep the Most BTC](https://make.fun/bounty/u-elha-btc-ledger-trade-14-assets-keep-the-most-2f05f6c4)
on make.fun. Paper trading only — no real funds ever move.

## The game in one paragraph

You start with 1 BTC of pretend money. Every 15 minutes a candle arrives
for ETH, SOL and RAY, each priced in BTC, and you must answer buy, sell or
hold before the next one shows up. Trades are chunky (at least 20% of
everything you hold), they fill at the next candle's open, and each one
costs 0.3%. After 288 candles whatever is left gets sold off, and your
score is the BTC you finish with, discounted by the deepest peak-to-trough
dip you suffered along the way. Finish rich but with a scary dip in the
middle and the dip still counts against you.

## Why this bot mostly sits still

Two numbers shape the whole design. First, a round trip costs 0.6%, while
a single 15-minute candle in these markets typically moves 0.3-0.5% — so
reacting candle by candle, the way the kit's momentum baseline does, pays
more in fees than the moves are worth (on the practice window that
baseline ends near 0.79 BTC with a 21% drawdown). Second, drawdown is
taxed one-for-one in the score, so a big position that goes wrong hurts
twice: once in the dip, once in the multiplier.

So the bot waits. It buys only when an asset has already climbed at least
2.8% against BTC over eight hours — more for a volatile asset, since the
hurdle scales with realised volatility — with its 3-hour average clearly
above its 12-hour average and the price still rising. That combination is
rare in chop and common in a real trend, which is exactly the trade worth
paying 0.6% for. The first slice is the minimum 20%; a second 20% joins
only after the position is up 3% with the trend intact. Never more than
two assets, never more than 55% of equity invested.

Getting out matters as much as getting in: a trailing stop 1.6% under the
best close since entry, a hard stop 2.5% under the average fill, an exit
when the trend decisively breaks, and a nine-hour sit-out after every
sale so the bot cannot talk itself into fee-burning re-entries. If equity
slips 3% below its peak, new buying stops entirely. And because an entry
that never trades ranks below every entry that did, a bot that has found
nothing by step 216 buys a minimum slice of the strongest asset rather
than forfeit eligibility to save a tenth of a percent in fees.

Under the hood it keeps the books exactly the way the harness does —
integer pBTC, next-open fills, the 9970/10000 fee factor — so every sizing
and drawdown decision uses the replay's own numbers.

[STRATEGY.md](STRATEGY.md) walks through the reasoning in full.

## Talking to it

Stdin: one JSON object per candle. Stdout: one JSON decision per candle,
flushed at once. Prices are integer strings in pBTC per whole unit.

```json
{"asset":"SOL","t":1796084100000,"open":"1218359350000","high":"1219000000000","low":"1217000000000","close":"1218800000000","volume":"0"}
{"action":"hold"}
```

`pct` on a buy or sell is a whole number from 20 to 100, meaning percent
of total holdings. Anything unreadable is answered with a hold, so the
bot never falls out of lockstep.

## Running it

```sh
python3 main.py < candles.ndjson > decisions.ndjson
```

Standard library only, no network, no files, fully deterministic — feed it
the same candles twice and it makes the same decisions twice.

MIT licensed; see [LICENSE](LICENSE).
