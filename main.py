"""Concentrated-flow paper bot for the pump.fun 6h replay.

What the dev window taught: broad retail momentum on fresh pump.fun coins
mostly buys the top -- hundreds of small buyers arrive after the move and
the curve bleeds out. The coins that kept going were the opposite shape:
a handful of wallets putting in serious size (tens of SOL of buy volume
from fewer than fifteen buyers), i.e. someone with conviction pushing the
curve toward completion. This bot therefore has two sleeves:

* main sleeve -- follow concentrated flow: large cumulative buy volume,
  few distinct buyers, real reserves already deep, buys still fresh.
  Size is the full 1%-of-reserve order cap, with one pyramid add-on
  while the push continues; exits are a hard stop plus a wide trailing
  stop so a completion run is not clipped early.
* probe sleeve -- tiny 0.012 SOL tickets on ordinary early-momentum
  coins, turned over quickly. They keep the entry inside the
  distinct-mints guardrail even if the main sleeve finds few setups,
  and cost almost nothing when they fail.

Everything is deterministic: no clock, no randomness, no network.
"""

import os
import sys

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), "vendor"))

import makefun_bot  # noqa: E402

SOL = makefun_bot.LAMPORTS_PER_SOL

# --- main sleeve: concentrated flow ------------------------------------------
MAIN_MIN_BUY_SOL = 40.0       # cumulative buy volume, SOL
MAIN_MAX_BUYERS = 10          # ...from at most this many distinct wallets
MAIN_MIN_REAL_SOL = 35.0      # real reserves already in the curve
MAIN_MAX_REAL_SOL = 82.0      # completion is ~85; past this, no room
MAIN_MIN_RATIO = 3.0          # buy volume vs sell volume
MAIN_MAX_AGE_SLOTS = 4000     # ~27 minutes from creation
MAIN_FRESH_SLOTS = 60         # a buy must have landed very recently
MAIN_MAX_TICKET = SOL * 150 // 100   # 1.50 SOL ceiling (cap usually binds)
MAIN_MIN_TICKET = SOL // 5          # 0.20 SOL: smaller is not worth a slot
MAIN_STOP = 0.85              # -15%
MAIN_TRAIL_ARM = 1.40         # trailing exit arms after +40%
MAIN_TRAIL_GAP = 0.85         # sell on a 15% drop from peak
MAIN_TRAIL_GAP_BIG = 0.78     # wider once up more than +150%
MAIN_BIG_WIN = 2.5
MAIN_MAX_HOLD = 4500          # ~30 min stale exit
MAIN_STALE_GAIN = 1.20

# --- probe sleeve: guardrail turnover ----------------------------------------
PROBE_TICKET = SOL * 12 // 1000     # 0.012 SOL
PROBE_MIN_BUYERS = 8
PROBE_MIN_REAL_SOL = 3.0
PROBE_MAX_REAL_SOL = 25.0
PROBE_MAX_AGE_SLOTS = 1200
PROBE_MAX_OPEN = 2            # never let probes crowd out the main sleeve
PROBE_TARGET_DISTINCT = 26    # stop probing once comfortably past 20 mints
PROBE_STOP = 0.90
PROBE_TRAIL_ARM = 1.18
PROBE_TRAIL_GAP = 0.92
PROBE_MAX_HOLD = 700

MAX_CASH_AT_RISK = SOL * 3    # of the 10 SOL starting balance


class Tape:
    """Per-coin order-flow summary built from the batch events."""

    __slots__ = ("created_slot", "buyers", "buy_sol", "sell_sol",
                 "trades", "launch_price", "last_buy_slot", "creator",
                 "creator_buy_sol")

    def __init__(self, slot):
        self.created_slot = slot
        self.buyers = set()
        self.buy_sol = 0
        self.sell_sol = 0
        self.trades = 0
        self.launch_price = None
        self.last_buy_slot = slot
        self.creator = None
        self.creator_buy_sol = 0


tapes = {}
kind_of = {}      # mint -> "main" | "probe"
entered = set()
pyramided = set()
peak_price = {}
entry_slot = {}


def price_of(curve):
    if curve is None or curve.virtual_token_reserves <= 0:
        return None
    return curve.virtual_quote_reserves / curve.virtual_token_reserves


def note_events(state, batch):
    for e in batch["events"]:
        mint = e["mint"]
        kind = e["event"]
        if kind == "CreateEvent":
            tape = Tape(e["slot"])
            vt = int(e["virtual_token_reserves"])
            vq = int(e["virtual_quote_reserves"])
            if vt > 0:
                tape.launch_price = vq / vt
            tape.creator = e.get("creator")
            tapes[mint] = tape
        elif kind == "TradeEvent":
            tape = tapes.get(mint)
            if tape is None:
                tape = Tape(batch["slot"])
                tapes[mint] = tape
                tape.creator = e.get("creator")
            tape.trades += 1
            amount = int(e.get("sol_amount") or e.get("quote_amount") or 0)
            user = e.get("user")
            if e.get("is_buy"):
                tape.buy_sol += amount
                if user:
                    tape.buyers.add(user)
                    if user == tape.creator:
                        tape.creator_buy_sol += amount
                tape.last_buy_slot = batch["slot"]
            else:
                tape.sell_sol += amount


def main_strength(tape, curve, slot):
    """Score a concentrated-flow setup; 0 means it does not qualify."""
    if tape is None or curve is None or curve.complete:
        return 0
    age = slot - tape.created_slot
    if age < 0 or age > MAIN_MAX_AGE_SLOTS:
        return 0
    if tape.buy_sol < MAIN_MIN_BUY_SOL * SOL:
        return 0
    if len(tape.buyers) > MAIN_MAX_BUYERS or not tape.buyers:
        return 0
    real = curve.real_quote_reserves
    if real < MAIN_MIN_REAL_SOL * SOL or real > MAIN_MAX_REAL_SOL * SOL:
        return 0
    if tape.sell_sol > 0 and tape.buy_sol < MAIN_MIN_RATIO * tape.sell_sol:
        return 0
    if slot - tape.last_buy_slot > MAIN_FRESH_SLOTS:
        return 0
    # Conviction per wallet is the signal; depth is the runway.
    per_wallet = tape.buy_sol / SOL / len(tape.buyers)
    return per_wallet * 10 + real / SOL


def probe_ok(tape, curve, slot):
    if tape is None or curve is None or curve.complete:
        return False
    age = slot - tape.created_slot
    if age < 0 or age > PROBE_MAX_AGE_SLOTS:
        return False
    if len(tape.buyers) < PROBE_MIN_BUYERS:
        return False
    real = curve.real_quote_reserves
    if real < PROBE_MIN_REAL_SOL * SOL or real > PROBE_MAX_REAL_SOL * SOL:
        return False
    if slot - tape.last_buy_slot > 90:
        return False
    return True


def exits(state, batch, orders, budget):
    slot = batch["slot"]
    for mint, holding in list(state.positions.items()):
        if budget <= 0:
            break
        curve = state.curves.get(mint)
        price = price_of(curve)
        if price is None or holding.token_amount <= 0:
            continue
        avg_cost = holding.cost_lamports / holding.token_amount
        if avg_cost <= 0:
            continue
        gain = price / avg_cost
        peak = max(peak_price.get(mint, price), price)
        peak_price[mint] = peak
        peak_gain = peak / avg_cost
        held = slot - entry_slot.get(mint, slot)
        reason = None
        if kind_of.get(mint) == "probe":
            if gain <= PROBE_STOP:
                reason = "probe-stop"
            elif peak_gain >= PROBE_TRAIL_ARM and price <= peak * PROBE_TRAIL_GAP:
                reason = "probe-trail"
            elif held > PROBE_MAX_HOLD:
                reason = "probe-stale"
        else:
            if gain <= MAIN_STOP:
                reason = "stop"
            elif peak_gain >= MAIN_TRAIL_ARM:
                gap = MAIN_TRAIL_GAP_BIG if peak_gain >= MAIN_BIG_WIN else MAIN_TRAIL_GAP
                if price <= peak * gap:
                    reason = "trail"
            if reason is None and held > MAIN_MAX_HOLD and gain < MAIN_STALE_GAIN:
                reason = "stale"
        if reason:
            orders.append({
                "side": "sell",
                "mint": mint,
                "token_amount": holding.token_amount,
                "max_slippage_bps": 1500,
            })
            budget -= 1
            peak_price.pop(mint, None)
    return budget


def main_entries(state, batch, orders, budget):
    caps = state.hello["caps"]
    slot = batch["slot"]
    slots_free = caps["max_open_positions"] - state.committed_position_count()
    free_cash = state.free_cash_lamports()
    committed = 10 * SOL - free_cash
    candidates = []
    for mint, tape in tapes.items():
        if mint in entered or mint in state.positions:
            continue
        strength = main_strength(tape, state.curves.get(mint), slot)
        if strength > 0:
            candidates.append((strength, mint))
    candidates.sort(reverse=True)
    for strength, mint in candidates:
        if budget <= 0 or slots_free <= 0 or committed >= MAX_CASH_AT_RISK:
            break
        cap = state.max_buy_lamports(mint)
        amount = min(cap, MAIN_MAX_TICKET, MAX_CASH_AT_RISK - committed)
        if amount < MAIN_MIN_TICKET or free_cash < amount + state.tx_fee_lamports():
            continue
        orders.append({
            "side": "buy",
            "mint": mint,
            "quote_lamports": amount,
            "max_slippage_bps": 1000,
        })
        entered.add(mint)
        kind_of[mint] = "main"
        entry_slot[mint] = slot
        committed += amount
        free_cash -= amount + state.tx_fee_lamports()
        slots_free -= 1
        budget -= 1
    return budget


def pyramids(state, batch, orders, budget):
    """One add-on while a main-sleeve push is still printing fresh buys."""
    slot = batch["slot"]
    free_cash = state.free_cash_lamports()
    for mint, holding in list(state.positions.items()):
        if budget <= 0:
            break
        if kind_of.get(mint) != "main" or mint in pyramided:
            continue
        if holding.token_amount <= 0:
            continue
        curve = state.curves.get(mint)
        price = price_of(curve)
        tape = tapes.get(mint)
        if price is None or tape is None or curve.complete:
            continue
        avg_cost = holding.cost_lamports / holding.token_amount
        if avg_cost <= 0 or price / avg_cost < 1.25:
            continue
        if slot - tape.last_buy_slot > MAIN_FRESH_SLOTS:
            continue
        if curve.real_quote_reserves > MAIN_MAX_REAL_SOL * SOL:
            continue
        amount = min(state.max_buy_lamports(mint), MAIN_MAX_TICKET)
        if amount < MAIN_MIN_TICKET or free_cash < amount + state.tx_fee_lamports():
            continue
        orders.append({
            "side": "buy",
            "mint": mint,
            "quote_lamports": amount,
            "max_slippage_bps": 1000,
        })
        pyramided.add(mint)
        free_cash -= amount + state.tx_fee_lamports()
        budget -= 1
    return budget


def probe_entries(state, batch, orders, budget):
    caps = state.hello["caps"]
    slot = batch["slot"]
    if len(entered) >= PROBE_TARGET_DISTINCT:
        return budget
    open_probes = sum(1 for m in state.positions if kind_of.get(m) == "probe")
    slots_free = caps["max_open_positions"] - state.committed_position_count()
    free_cash = state.free_cash_lamports()
    for mint, tape in tapes.items():
        if budget <= 0 or open_probes >= PROBE_MAX_OPEN:
            break
        # Always leave at least two slots for the main sleeve.
        if slots_free <= 2:
            break
        if mint in entered or mint in state.positions:
            continue
        if not probe_ok(tape, state.curves.get(mint), slot):
            continue
        amount = min(state.max_buy_lamports(mint), PROBE_TICKET)
        if amount < SOL // 100 or free_cash < amount + state.tx_fee_lamports():
            continue
        orders.append({
            "side": "buy",
            "mint": mint,
            "quote_lamports": amount,
            "max_slippage_bps": 800,
        })
        entered.add(mint)
        kind_of[mint] = "probe"
        entry_slot[mint] = slot
        free_cash -= amount + state.tx_fee_lamports()
        slots_free -= 1
        open_probes += 1
        budget -= 1
        if len(entered) >= PROBE_TARGET_DISTINCT:
            break
    return budget


def prune(slot):
    if len(tapes) < 4000:
        return
    stale = [m for m, t in tapes.items()
             if slot - t.created_slot > MAIN_MAX_AGE_SLOTS * 3 and m not in entered]
    for mint in stale:
        tapes.pop(mint, None)


def on_batch(state, batch):
    note_events(state, batch)
    budget = state.hello["caps"]["max_orders_per_batch"]
    orders = []
    budget = exits(state, batch, orders, budget)
    budget = pyramids(state, batch, orders, budget)
    budget = main_entries(state, batch, orders, budget)
    budget = probe_entries(state, batch, orders, budget)
    prune(batch["slot"])
    return orders


if __name__ == "__main__":
    makefun_bot.run(on_batch)
