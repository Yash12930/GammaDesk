"""Algo engine: legs plus custom entry and exit rules, checked every second against live prices.

An algo is either
- enter:  it places orders. Legs are optional: new trades (ordered at entry) and positions you already hold
          ("held": what you hold is adopted at Start for P&L). Every leg's order is sent at entry exactly as
          typed. Or
- watch:  an alert (the Alerts tab): no orders at all, ever; it can't be turned into an enter algo. A TRUE rule
          only notifies, up to N times (an order / basket rule names its orders). Legs are optional, for
          the target and stops: a held position's P&L, or any instrument's from its price at Start.

Rules are "when this formula is TRUE, then ...". Each list (entry rules, exit rules) is joined by OR (each rule
acts on its own) or AND (every rule acts once all of them are TRUE at the same time).
- Entry rules (checked from Start): enter (place the legs' orders), send orders, or execute a basket.
  No entry rules: it enters at Start. No rule that enters: it enters once every entry rule has fired.
- Exit rules (checked after entry): exit (square off every leg), send orders, or execute a basket.
  No exit rules: it is done once the entry orders fill, and your positions are left as they are.
- A list can have a trigger ("entry_trigger", "exit_trigger": a formula): none of its rules is checked until that has been
  TRUE once ("met", saved with the algo). The entry trigger is watched from Start, the exit trigger from entry, an alert's
  (its exit_trigger) from Start. An entry trigger without entry rules: it enters when the trigger is TRUE.
So: entry + exit, entry only, exit only, or neither (direct: the legs' orders go out at Start).

An order rule fires up to N times; after firing it waits for its condition to go FALSE before it can fire
again. Orders go to the broker as they are and the broker nets them into your positions; an order on one of
the algo's legs also updates that leg once it fills. TAKEPROFIT(), STOPLOSS(), TRAILSTOP() and
LOCKPROFIT() go by this algo's P&L (older rules: ALGOPNL(), and ALGOPEAK(), its highest since entry). For TOP(), BOTTOM()
and FALLFROMTOP() ... the algo keeps the first, highest and lowest value of each instrument or formula ("marks"), and each leg its best
price ("best"): from Start for the entry rules, anew from entry for the exit rules, saved with the algo. The marks also begin
anew when a trigger is TRUE.

A new leg is either one contract, or an ATM leg ("atm": underlying, CE / PE, strike steps from ATM, an expiry or the
nearest): its contract follows the underlying until entry and is worked out once more right before the orders go
out, then stays. Its LIMIT order is at that contract's LTP at that moment. LEG(n) in a formula, and a rule's order on
the leg, go by the contract it has then.
An LTP leg is the same with a premium in place of the steps ("op" and "price" in "atm"): of the options whose LTP is
>, >=, < or <= that price, the one closest to it. At entry, options not traded today, and ones whose LTP is far from
their bid / ask (an old trade), are passed over.

Safety
- The legs' orders at entry, and each rule's orders or basket, go out as one batch (batch.py): hedges first, a SELL
  only once the BUYs before it have filled, a refused order tried 3 times; if one still fails, the unfilled ones are
  cancelled and the filled ones reversed at market. At entry the algo then stops. Meanwhile the exit rules are still
  checked: one that exits ends the batch.
- If an ATM / LTP leg's contract or price can't be worked out at entry, or two new legs come out as the same contract, no
  leg's order is sent and the algo stops.
- Orders go through the same path as manual orders (paper by default; live needs BROKER=kite and
  ALLOW_LIVE_ORDERS=true).
- A leg's own order type (MARKET, LIMIT, SL, SL-M) is used for its entry order; exits are always at market.
- Each leg has its own product: an adopted leg the product of the position it adopted, a new leg the algo's.
  Its orders (entry, exit, a rule's order on it) go in that product.
- Square off (one algo): cancels its unfilled orders, then exits its open legs at market (and legs a finished
  algo left open). Going to exit, done or stopped also cancels its resting rule orders.
- Before exiting, open positions are re-read (no exit while they can't be) and each leg is only squared off up
  to the quantity still held in its product, less what other exits on that contract already take, so a leg
  you closed by hand is never reversed. A long leg is sold only once the short legs on its underlying are bought
  back; if one can't be, the long legs are kept as its hedge. An exit not filled in EXIT_WAIT seconds is cancelled
  and sent again, MAX_EXIT_RETRIES in all.
- Start is refused if a formula has a mistake (a rule must be TRUE or FALSE, not a number), or (with no entry
  rules or trigger) if a rule that exits is already TRUE and no trigger holds it back.
- Orders are sent without holding the engine lock, so a slow broker call doesn't block Stop or Square off, nor (a
  batch) the other algos.
  Those bump the algo's generation: a step already sending sends nothing more. Edit / Delete wait for it.
- An order missing from the broker's order book for 5 reads in a row counts as failed.
- What a cancelled order had filled counts.
- An order above the exchange freeze quantity goes out as several orders (slices): a leg's or a rule's order is
  then a list of ids. It is filled once every slice is; if one fails, the others still open are cancelled and
  the slices that filled count (the leg keeps that part open, so an exit closes it).

The files: engine.py (the class and its loop) is made of store.py, edit.py, contracts.py, control.py, pnl.py, rules.py,
orders.py and legs.py; common.py, atm.py and migrate.py are plain functions.
"""
from .atm import clean_atm, live_expiries
from .common import AlgoError
from .engine import AlgoEngine

__all__ = ["AlgoEngine", "AlgoError", "clean_atm", "live_expiries"]
