#!/usr/bin/env python3
"""BTC Ledger bot: keep the most BTC, give back the least.

Protocol (agent-fun/btc-ledger/v1): one JSON candle line per asset per
15-minute step arrives on stdin (ETH, SOL, RAY quoted in BTC, prices as
integer strings in pBTC per whole unit); each line is answered with exactly
one JSON decision line on stdout, flushed before the next line is read:
{"action":"hold"} or {"action":"buy"|"sell","pct":N} with N a whole number
from 20 to 100, the percent of total holdings. Orders fill at the asset's
next open and pay a 0.3% fee. The score is final BTC times one minus the
worst drawdown, so this bot treats capital preservation as a first-class
goal: it trades rarely, sizes small, and lets only strong, persistent
uptrends against BTC earn a position.

Strategy summary (see STRATEGY.md for the full reasoning):
  * Per asset, track log closes, a fast/slow EMA pair, 8h momentum and
    realised volatility over the last 32 candles.
  * Enter (20% of holdings) only when trend, momentum and price all agree
    and the move so far dwarfs the 0.6% round-trip fee.
  * Add a second 20% only to a position that is already in profit with the
    trend intact; total exposure is capped, so one bad asset cannot dig a
    deep drawdown.
  * Exit on a volatility-scaled trailing stop, a hard loss stop, or a
    decisive trend break; then sit out a cooldown instead of churning.
  * Track the paper portfolio exactly (integer pBTC, next-open fills) so
    sizing and the equity drawdown guard use real numbers, not guesses.
  * If no trade has happened late in the window, take one small position in
    the strongest asset: an entry with no filled trade ranks below every
    entry that traded, so a near-flat score must still be an eligible one.

Deterministic, standard library only, no network, no files.
"""

import json
import math
import sys

STEP_MS = 15 * 60_000
TOTAL_STEPS = 288          # 3 days of 15-minute candles
FEE_NUM, FEE_DEN = 9970, 10000   # 0.3% fee: keep 9970/10000 of a trade
START_PBTC = 1_000_000_000_000   # 1 BTC in pBTC

# --- strategy parameters (in 15-minute steps unless noted) -----------------
EMA_FAST = 12              # 3 hours
EMA_SLOW = 48              # 12 hours
MOM_STEPS = 32             # 8-hour momentum lookback
VOL_STEPS = 32             # volatility lookback
MIN_HISTORY = 40           # candles needed before a signal entry
ENTRY_PCT = 20             # first slice, percent of total holdings
ADD_PCT = 20               # second slice, only into a winning position
MAX_ASSET_PCT = 45         # per-asset exposure cap, percent of holdings
MAX_TOTAL_PCT = 55         # total exposure cap, percent of holdings
MAX_POSITIONS = 2          # at most two assets held at once
MIN_HOLD = 8               # steps before a soft exit is allowed
COOLDOWN = 36              # steps to sit out after an exit (9 hours)
TRAIL_FLOOR = 0.016        # trailing stop: at least 1.6% below the peak
TRAIL_VOL_MULT = 4.0       # ... or 4x the per-candle volatility, if wider
HARD_STOP = 0.025          # exit a position down 2.5% from its average fill
ADD_MIN_PROFIT = 0.030     # add only when up at least 3% (five times the fees)
DD_GUARD = 0.03            # equity drawdown that blocks new entries
HURDLE_FLOOR = 0.028       # minimum 8h momentum to enter
HURDLE_VOL_MULT = 14.0     # ... or this many per-candle volatilities
TREND_MIN = 0.004          # minimum fast/slow EMA gap to enter
FORCE_STEP = 216           # step after which a trade is forced if none yet
LAST_ENTRY_STEP = 272      # no fresh entries in the final 4 hours

HOLD = {"action": "hold"}


class Asset:
    """Everything the bot remembers about one traded asset."""

    __slots__ = (
        "closes", "ema_fast", "ema_slow", "qty", "cost", "peak",
        "entry_step", "last_exit_step", "pending", "latest_close",
    )

    def __init__(self):
        self.closes = []           # recent closes, pBTC per unit (floats)
        self.ema_fast = None
        self.ema_slow = None
        self.qty = 0               # position, in 10^-12 units (exact int)
        self.cost = 0              # pBTC spent on the open position
        self.peak = 0.0            # highest close since entry
        self.entry_step = -10**9
        self.last_exit_step = -10**9
        self.pending = None        # (side, pct, decided_t) awaiting fill
        self.latest_close = 0      # last close seen, pBTC per unit (int)

    def held_value(self):
        """Position value in pBTC at the latest close (harness formula)."""
        return self.qty * self.latest_close // 10**12

    def exposure_pct(self, equity):
        if equity <= 0:
            return 0.0
        return 100.0 * self.held_value() / equity


class Bot:
    def __init__(self):
        self.assets = {}
        self.cash = START_PBTC     # BTC balance, pBTC (exact int)
        self.step = -1             # index of the current 15-minute step
        self.step_t = None         # close time of the current step
        self.peak_equity = START_PBTC
        self.trades = 0            # filled orders of our own
        self.forced_done = False

    # -- portfolio bookkeeping, mirroring the harness exactly ---------------

    def equity(self):
        """Total holdings E: cash plus positions at their latest closes."""
        return self.cash + sum(a.held_value() for a in self.assets.values())

    def pending_spend(self):
        """BTC already promised to buys that have not filled yet."""
        total = 0
        for a in self.assets.values():
            if a.pending and a.pending[0] == "buy":
                total += self.equity() * a.pending[1] // 100
        return total

    def settle_pending(self, asset, t, open_price):
        """Fill or reject the asset's pending order at this candle's open.

        An order fills only when this candle is the very next step after the
        one it was decided on; a gap means the harness rejected it. Fills
        use the harness's exact integer arithmetic, so the tracked cash and
        quantities never drift from the replay's.
        """
        a = self.assets[asset]
        if a.pending is None:
            return
        side, pct, decided_t = a.pending
        a.pending = None
        if t != decided_t + STEP_MS or open_price <= 0:
            return  # no candle at the next step: rejected, nothing changed
        equity = self.equity()
        if side == "buy":
            spend = equity * pct // 100
            if spend > self.cash:
                return  # insufficient BTC: rejected
            qty = (spend * FEE_NUM // FEE_DEN) * 10**12 // open_price
            if qty <= 0:
                return
            self.cash -= spend
            if a.qty == 0:
                a.entry_step = self.step
                a.peak = float(open_price)
            a.qty += qty
            a.cost += spend
            self.trades += 1
        else:
            if a.qty <= 0:
                return
            want = (equity * pct // 100) * 10**12 // max(a.latest_close, 1)
            qty = min(want, a.qty)
            if qty <= 0:
                return
            proceeds = (qty * open_price // 10**12) * FEE_NUM // FEE_DEN
            # Cost leaves pro-rata so the remainder keeps its average fill.
            a.cost -= a.cost * qty // a.qty
            a.qty -= qty
            self.cash += proceeds
            self.trades += 1
            if a.qty == 0:
                a.cost = 0
                a.last_exit_step = self.step

    # -- indicators ----------------------------------------------------------

    @staticmethod
    def indicators(a):
        """Momentum, volatility and trend gap for one asset, or None."""
        closes = a.closes
        if len(closes) < MIN_HISTORY or a.ema_slow is None:
            return None
        mom = closes[-1] / closes[-1 - MOM_STEPS] - 1.0
        rets = [math.log(closes[i] / closes[i - 1])
                for i in range(len(closes) - VOL_STEPS, len(closes))]
        mean = sum(rets) / len(rets)
        vol = math.sqrt(sum((r - mean) ** 2 for r in rets) / len(rets))
        trend = a.ema_fast / a.ema_slow - 1.0
        return mom, vol, trend

    # -- the decision --------------------------------------------------------

    def decide(self, line):
        try:
            c = json.loads(line)
        except (ValueError, RecursionError):
            return HOLD
        if not isinstance(c, dict):
            return HOLD
        asset, t = c.get("asset"), c.get("t")
        raw_open, raw_close = c.get("open"), c.get("close")
        if not isinstance(asset, str) or type(t) is not int:
            return HOLD
        for raw in (raw_open, raw_close):
            if not (isinstance(raw, str) and raw.isascii() and raw.isdigit()
                    and len(raw) <= 20):
                return HOLD
        open_price, close_price = int(raw_open), int(raw_close)
        if open_price <= 0 or close_price <= 0:
            return HOLD

        if t != self.step_t:
            self.step_t = t
            self.step += 1
        a = self.assets.setdefault(asset, Asset())
        self.settle_pending(asset, t, open_price)
        a.latest_close = close_price
        a.closes.append(float(close_price))
        if len(a.closes) > 96:
            del a.closes[:-96]
        kf = 2.0 / (EMA_FAST + 1)
        ks = 2.0 / (EMA_SLOW + 1)
        if a.ema_fast is None:
            a.ema_fast = a.ema_slow = float(close_price)
        else:
            a.ema_fast += kf * (close_price - a.ema_fast)
            a.ema_slow += ks * (close_price - a.ema_slow)
        if a.qty > 0:
            a.peak = max(a.peak, float(close_price))

        equity = self.equity()
        self.peak_equity = max(self.peak_equity, equity)
        drawdown = 1.0 - equity / self.peak_equity if self.peak_equity else 0.0
        ind = self.indicators(a)

        # --- exits first: protecting the score beats chasing it ----------
        if a.qty > 0 and a.pending is None:
            avg_fill = a.cost * 10**12 / a.qty if a.qty else 0.0
            pnl = close_price / avg_fill - 1.0 if avg_fill > 0 else 0.0
            vol = ind[1] if ind else 0.004
            trail = max(TRAIL_FLOOR, TRAIL_VOL_MULT * vol)
            held_for = self.step - a.entry_step
            exit_now = (
                pnl <= -HARD_STOP
                or (held_for >= MIN_HOLD and a.peak > 0
                    and close_price <= a.peak * (1.0 - trail))
                or (held_for >= MIN_HOLD and ind is not None
                    and ind[2] < -0.004 and ind[0] < 0.0)
                or drawdown >= 2 * DD_GUARD
            )
            if exit_now:
                a.pending = ("sell", 100, t)
                return {"action": "sell", "pct": 100}

            # --- pyramid: add once, only to a proven winner --------------
            if (ind is not None and pnl >= ADD_MIN_PROFIT
                    and ind[2] > 0.002 and ind[0] > 0.004
                    and a.exposure_pct(equity) < MAX_ASSET_PCT - 10
                    and self.total_exposure_pct(equity) <= MAX_TOTAL_PCT - ADD_PCT
                    and self.step <= LAST_ENTRY_STEP
                    and drawdown < DD_GUARD
                    and self.cash - self.pending_spend()
                        >= equity * ADD_PCT // 100):
                a.pending = ("buy", ADD_PCT, t)
                return {"action": "buy", "pct": ADD_PCT}
            return HOLD

        # --- entries -------------------------------------------------------
        if a.qty > 0 or a.pending is not None:
            return HOLD
        if self.step > LAST_ENTRY_STEP or drawdown >= DD_GUARD:
            return HOLD
        if self.step - a.last_exit_step < COOLDOWN:
            return HOLD
        held = sum(1 for x in self.assets.values() if x.qty > 0)
        if held >= MAX_POSITIONS:
            return HOLD
        if self.total_exposure_pct(equity) > MAX_TOTAL_PCT - ENTRY_PCT:
            return HOLD
        if self.cash - self.pending_spend() < equity * ENTRY_PCT // 100:
            return HOLD

        if ind is not None:
            mom, vol, trend = ind
            # The move must already be several times the round-trip fee and
            # strong for this asset's own volatility, with the EMA trend and
            # the price itself pointing the same way. Weak or noisy strength
            # is not worth 0.6% in fees plus drawdown risk.
            hurdle = max(HURDLE_FLOOR, HURDLE_VOL_MULT * vol)
            if (mom > hurdle and trend > TREND_MIN
                    and close_price > a.ema_fast
                    and a.closes[-1] > a.closes[-9] * 1.002):
                a.pending = ("buy", ENTRY_PCT, t)
                return {"action": "buy", "pct": ENTRY_PCT}

        # --- eligibility backstop -----------------------------------------
        # No filled trade ranks below every traded entry. Late in the
        # window, if nothing has qualified, take one minimum position in
        # whichever asset looks least weak; the fee cost of 20% is about
        # 0.12% of equity, far cheaper than forfeiting eligibility.
        if (self.trades == 0 and not self.forced_done
                and self.step >= FORCE_STEP and ind is not None
                and asset == self.strongest_asset()):
            self.forced_done = True
            a.pending = ("buy", ENTRY_PCT, t)
            return {"action": "buy", "pct": ENTRY_PCT}
        return HOLD

    def total_exposure_pct(self, equity):
        if equity <= 0:
            return 0.0
        return sum(a.exposure_pct(equity) for a in self.assets.values())

    def strongest_asset(self):
        """Asset with the best 8h momentum among those with enough history."""
        best, best_mom = None, None
        for name, a in self.assets.items():
            ind = self.indicators(a)
            if ind is not None and (best_mom is None or ind[0] > best_mom):
                best, best_mom = name, ind[0]
        return best


def main():
    bot = Bot()
    out = sys.stdout
    for raw in sys.stdin.buffer:
        line = raw.decode("utf-8", errors="replace").rstrip("\r\n")
        try:
            decision = bot.decide(line)
        except Exception:
            decision = HOLD  # never break lockstep over a surprise
        out.write(json.dumps(decision, separators=(",", ":")) + "\n")
        out.flush()


if __name__ == "__main__":
    main()
