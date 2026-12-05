# Strategy

## The problem

The bot starts with 1 BTC of paper money, trades ETH, SOL and RAY against
BTC on 15-minute candles for 288 steps (three days), pays 0.3% on every
trade, and may only trade in slices of at least 20% of total holdings.
Orders fill at the next candle's open. The score is

    score = final BTC x (1 - worst drawdown)

Two consequences drive every choice below:

1. **Fees are the main opponent.** A round trip costs 0.6% of the traded
   slice. A typical 15-minute move in these ratios is 0.3-0.5%, so trading
   on single candles (like the momentum baseline) pays the fee many times
   over for moves smaller than the fee itself. The only trades worth
   making are ones expected to run for hours and move several percent.
2. **Drawdown is taxed at 100%.** A 5% peak-to-trough dip costs 5% of the
   score even if the bot fully recovers afterwards. Position size is
   therefore a score decision, not just a risk preference: a 20% position
   in an asset that drops 10% costs about 2% of score; a 100% position
   costs about 10%.

Holding BTC the whole way scores exactly 1.0 but is ineligible (no filled
trade ranks below every traded entry), so the bot must trade at least once
while risking as little of that 1.0 as the opportunity justifies.

## Signals

Per asset the bot keeps the recent closes and computes:

- **EMA trend**: 12-step (3h) vs 48-step (12h) exponential averages. Entry
  requires the fast EMA at least 0.4% above the slow one.
- **8-hour momentum**: close versus 32 steps ago. Entry requires it to
  clear a hurdle of at least 2.8%, scaled up with the asset's own realised
  volatility (fourteen times the per-candle volatility), so a noisy asset
  must prove more than a calm one. Eight hours of pure noise has a standard
  deviation of about 5.7 per-candle volatilities, so the hurdle sits near
  two and a half noise sigmas: ordinary chop almost never qualifies.
- **Price confirmation**: the close must sit above the fast EMA and above
  where it was 2 hours ago, so the bot does not buy the first bounce of a
  falling asset or a move that has already stalled.

All three must agree. In practice this fires a handful of times per window
at most, which is the point: each entry is a bet that a multi-hour trend
against BTC continues long enough to clear 0.6% in fees with room to spare.

## Sizing

- First slice: 20% of total holdings (the minimum allowed).
- Second slice: another 20%, only into a position already up at least
  3% (five times the round-trip fee) with trend and momentum still
  positive. Winners get bigger; losers never do.
- Caps: at most two assets held, at most ~45% in one asset, at most 55%
  total exposure. Nearly half of equity always sits in BTC, which bounds
  the worst drawdown a single asset crash can cause.

## Exits

- **Trailing stop**: exit when the close falls at least 1.6% (or four
  times the per-candle volatility, if wider) below the highest close since
  entry, after a minimum hold of 2 hours so ordinary noise does not shake
  the bot out immediately.
- **Hard stop**: exit a position down 2.5% from its average fill at once.
  At 20-40% sizing that is a 0.5-1.0% equity hit, survivable and final.
- **Trend break**: exit when the EMA trend is decisively negative and
  8-hour momentum has rolled over.
- **Drawdown guard**: no new entries once equity is 3% below its peak;
  everything is sold if the drawdown reaches 6%. Protecting the score
  multiplier beats hoping for a recovery.
- **Cooldown**: after any exit the asset is ignored for 9 hours. Re-entry
  churn is how fee-heavy formats bleed.

Positions still open at the end are sold by the harness at the last close
with the same 0.3% fee, so there is no reason to flatten early just to
"bank" a result; the trailing stop already handles giving gains back. No
fresh entries are opened in the final 4 hours, when there is no time for a
trend to pay its fees.

## Eligibility backstop

If nothing has qualified by step 216 (of 288), the bot buys 20% of the
asset with the strongest 8-hour momentum. The expected cost is roughly the
0.12% in fees on that slice, which buys eligibility for a near-1.0 score
instead of ranking below every traded entry.

## Bookkeeping

The bot mirrors the harness's accounting exactly: integer pBTC cash and
quantities, orders filling at the next step's open (rejected on a candle
gap), the 9970/10000 fee factor, sells capped at the position held. Sizing,
profit checks and the drawdown guard therefore use the same numbers the
replay uses, and a rejected order never corrupts the bot's view.

## What it deliberately does not do

- No mean-reversion dip buying: against BTC, a falling alt usually keeps
  falling for hours, and the drawdown tax punishes catching it early.
- No shorting (the format has none) and no leverage.
- No parameter fitting to the practice window: thresholds are round
  numbers derived from the fee and the drawdown formula, checked for sane
  behaviour on the practice candles and on synthetic up, down and choppy
  series rather than tuned to maximise one three-day sample.
