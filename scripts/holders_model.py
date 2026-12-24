"""Holder strength: a 0-100 read of what a token's holders did over a window (a day, a week or 30 days), from its
holder state (holders_state.py).

Holders are wallets (EOAs, EIP-7702 wallets and small wallet proxies) holding the token; pools, the Uniswap v4 pool
manager, other contracts, the token itself, burn addresses and the addresses listed under "not_holders" in
data/universe_rules.json (treasuries, launchpads, lockers that look like wallets) are left out. Balances at the end
of past days are rebuilt from the state's balance less each later day's net movement.

Three parts, each 0-100, all over the window picked, on fixed scales so a score means the same thing for every token:
  Top holders (40%)        what the 50 largest wallets hold now against what the 50 largest held at the start of the
                           window. Over 7 days -10% or worse -> 0, flat -> 50, +10% or better -> 100; the range is
                           3% over a day and 25% over 30 days (TOP_RANGE).
  Breadth (30%)            holders worth $10+ now against the start of the window, both at today's price. Over 7 days
                           -8% -> 0, flat -> 50, +8% -> 100; 2% over a day, 20% over 30 days (HOLD_RANGE).
  Adding vs cutting (30%)  of the wallets whose holding changed by $10+ over the window, the share that added.
                           30% -> 0, half -> 50, 70% -> 100. With under MIN_MOVERS such wallets it is pulled toward 50.
A token nobody touches scores 50 on every part: the score reads what holders do, so supply that only sits there is
neutral. (Until Dec 2026 the score was a level, 35% of it the share of supply untouched for 30+ days. That could not
tell conviction from wallets nobody uses, was the same in every window, and kept a token with parked supply on top.)

Facts shown beside the score, not part of it (`standing`): the share of holder supply at rest for 30+ days, the top
10 wallets' share, and where holders stand: each holder's entry is the price on the day of their last top-up.
`stand` splits holder supply into down 50%+, down less than 50%, up less than 2x, and up 2x or more against that
entry; `avg_pl` is today's price against the supply-weighted average entry.
"""
import datetime as dt, gzip, heapq, json, os

WALLET_KINDS = {"eoa", "7702", "c62", "c46"}
BURN = {"0x0000000000000000000000000000000000000000", "0x000000000000000000000000000000000000dead"}
WEIGHTS = {"top": 0.40, "breadth": 0.30, "lean": 0.30}
LABELS = {"top": "Top holders", "breadth": "Breadth", "lean": "Adding vs cutting"}
WINDOWS = (("1d", 1), ("7d", 7), ("30d", 30))
AGO = {"1d": "a day ago", "7d": "a week ago", "30d": "30 days ago"}
SPAN = {"1d": "on the day", "7d": "this week", "30d": "in 30 days"}
TOP_RANGE = {"1d": 3.0, "7d": 10.0, "30d": 25.0}     # +/- % change in the 50 largest wallets' holdings that scores 100 / 0
HOLD_RANGE = {"1d": 2.0, "7d": 8.0, "30d": 20.0}     # +/- % change in holders worth $10+ that scores 100 / 0
LEAN_LO, LEAN_HI = 30.0, 70.0                        # share of changed wallets that added: 0 and 100
MIN_MOVERS = 40                                      # fewer wallets changing than this: the part is pulled toward 50
MOVE_USD = 10.0                                      # a holder is worth this much; a change counts from this much


def _not_holders():
    """Addresses the rules file says are not holders (lower case), whatever their code looks like."""
    try:
        p = os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "data", "universe_rules.json")
        with open(p) as f:
            return {str(a).strip().lower() for a in (json.load(f).get("not_holders") or [])}
    except (OSError, ValueError, AttributeError):
        return set()


NOT_HOLDERS = _not_holders()


def lin(x, lo, hi):
    return max(0.0, min(100.0, (x - lo) / (hi - lo) * 100))


def shift(d, n):
    return (dt.date.fromisoformat(d) + dt.timedelta(days=n)).isoformat()


def load(path):
    with gzip.open(path, "rt") as f:
        return json.load(f)


def balances_at(st, d):
    """Balance of every address at the end of UTC day d (d no later than the state's day)."""
    out = {}
    for a, (bal, _fi, _li, _lo, daily) in st["addrs"].items():
        b = bal - sum(v for k, v in daily.items() if k > d)
        if b > 0:
            out[a] = b
    return out


def price_on(closes, d):
    if d in closes:
        return closes[d]
    prev = [k for k in closes if k <= d]
    return closes[max(prev)] if prev else (closes[min(closes)] if closes else None)


def holder_test(st):
    """The test for 'this address is a holder' of the state's token."""
    kinds, pools, tok = st["kinds"], st.get("pools_set") or set(st["pools"]), st["token"]
    return lambda a: (a not in BURN and a != tok and a not in pools and a not in NOT_HOLDERS
                      and kinds.get(a, "eoa") in WALLET_KINDS)


def window(st, d, wid, n, price):
    """What holders did from the end of day d-n to the end of day d: the score, its three parts and the figures
    behind them. None if nobody held at the start."""
    dec = 10 ** st["decimals"]
    ok = holder_test(st)
    now = {a: b for a, b in balances_at(st, d).items() if ok(a)}
    was = {a: b for a, b in balances_at(st, shift(d, -n)).items() if ok(a)}
    ten = MOVE_USD / price * dec
    top50 = lambda m: sum(heapq.nlargest(50, m.values()))
    t0 = top50(was)
    h_now = sum(1 for b in now.values() if b >= ten)
    h_was = sum(1 for b in was.values() if b >= ten)
    if not t0 or not h_was:
        return None
    top_chg = (top50(now) / t0 - 1) * 100
    growth = (h_now / h_was - 1) * 100
    added = cut = 0
    for a in now.keys() | was.keys():
        diff = now.get(a, 0) - was.get(a, 0)
        if diff >= ten:
            added += 1
        elif -diff >= ten:
            cut += 1
    movers = added + cut
    share = added / movers * 100 if movers else None
    lean = 50 + (lin(share, LEAN_LO, LEAN_HI) - 50) * min(1.0, movers / MIN_MOVERS) if movers else 50.0
    sc = {"top": lin(top_chg, -TOP_RANGE[wid], TOP_RANGE[wid]), "breadth": lin(growth, -HOLD_RANGE[wid], HOLD_RANGE[wid]),
          "lean": lean}
    return {"score": round(sum(sc[k] * w for k, w in WEIGHTS.items()), 1), "parts": {k: round(v, 1) for k, v in sc.items()},
            "facts": {"top_chg": round(top_chg, 1), "holders": h_now, "holders_chg": round(growth, 1), "added": added,
                      "cut": cut, "share": round(share, 1) if share is not None else None}}


def standing(st, d, price):
    """Facts about the holders as of day d that are shown beside the score and are not part of it."""
    ok = holder_test(st)
    now = {a: b for a, b in balances_at(st, d).items() if ok(a)}
    supply = sum(now.values()) or 1
    d30 = shift(d, -30)
    then = balances_at(st, d30)
    rest = 0
    for a, b in now.items():
        b30 = then.get(a, 0)
        if b30 <= 0:
            continue
        if any(d30 < k <= d and v < 0 for k, v in st["addrs"][a][4].items()):
            continue
        rest += min(b, b30)
    prof = 0
    stand, known, cost = [0, 0, 0, 0], 0, 0.0
    for a, b in now.items():
        _bal, fi, li, _lo, daily = st["addrs"][a]
        tops = [k for k, v in daily.items() if v > 0 and k <= d]
        when = max(tops) if tops else (li if li and li <= d else fi)
        p = price_on(st["closes"], when) if when else None
        if p and p <= price:
            prof += b
        if p and price:
            r = price / p
            stand[0 if r < 0.5 else 1 if r < 1 else 2 if r < 2 else 3] += b
            known += b; cost += b * p
    avg_pl = (price / (cost / known) - 1) * 100 if known and cost else None
    ten = MOVE_USD / price * 10 ** st["decimals"]
    return {"rest": round(rest / supply * 100, 1), "in_profit": round(prof / supply * 100, 1),
            "top10": round(sum(heapq.nlargest(10, now.values())) / supply * 100, 1),
            "holders": sum(1 for b in now.values() if b >= ten),
            "stand": [round(x / known * 100, 1) for x in stand] if known else None,
            "avg_pl": round(avg_pl, 1) if avg_pl is not None else None}


def priced(st):
    """Enough daily closes to value holders: 30+ days of them, the latest within 3 days of the state's day."""
    ks = [k for k in st["closes"] if k <= st["asof"]]
    return len(ks) >= 30 and max(ks) >= shift(st["asof"], -3)


def token(st):
    """A token's read: a score for each window it has traded through (`w`), the facts beside it and the price move."""
    st["pools_set"] = set(st["pools"])
    d = st["asof"]
    if not priced(st):
        return None
    p_now = price_on(st["closes"], d)
    if not p_now:
        return None
    first = min(st["closes"])
    w, chg = {}, {}
    for wid, n in WINDOWS:
        dn = shift(d, -n)
        pn = price_on(st["closes"], dn) if first <= dn else None       # no window from before the token traded
        w[wid] = window(st, d, wid, n, p_now) if pn else None
        chg[wid] = round((p_now / pn - 1) * 100, 1) if pn and w[wid] else None
    if not any(w.values()):
        return None
    return {"symbol": st["symbol"], "token": st["token"], "category": st["category"], "price": p_now, "asof": d,
            "w": w, "facts": standing(st, d, p_now), "price_chg": chg, "transfers": st.get("transfers")}


def what_moved(t, wid="7d"):
    """One sentence on the part that pushed the window's score furthest from 50."""
    x = t["w"][wid]
    if x is None:
        return ""
    pull = {k: (x["parts"][k] - 50) * WEIGHTS[k] for k in WEIGHTS}
    k = max(pull, key=lambda q: abs(pull[q]))
    f = x["facts"]
    if abs(pull[k]) < 2:
        return f"Little changed {SPAN[wid]}."
    if k == "top":
        return f"The 50 largest wallets hold {abs(f['top_chg']):.1f}% {'more' if f['top_chg'] > 0 else 'less'} than {AGO[wid]}."
    if k == "breadth":
        return f"Holders worth $10+ {'grew' if f['holders_chg'] > 0 else 'shrank'} {abs(f['holders_chg']):.1f}% {SPAN[wid]}, to {f['holders']:,}."
    return f"{f['added']:,} wallets added {SPAN[wid]} and {f['cut']:,} cut."
