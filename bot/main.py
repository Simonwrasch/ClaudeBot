"""Wekelijkse momentum-bot voor Trading 212.

Gebruik:
    python -m bot.main --env demo
    python -m bot.main --env live
    python -m bot.main --env demo --dry-run   # alleen laten zien wat hij zou doen
"""
from __future__ import annotations

import argparse
import json
import os
import sys
import time
from datetime import date, datetime, timezone
from pathlib import Path

from . import config as C
from . import data
from .strategy import compute_metrics, days_between, floor_qty, plan_buys, rank, sell_reason
import requests

from .t212 import T212, T212Error

ROOT = Path(__file__).resolve().parent.parent
STATE_DIR = ROOT / "state"
REPORT_DIR = ROOT / "reports"


class Report:
    def __init__(self, env: str, dry: bool):
        self.lines = [f"# Bot-rapport {date.today().isoformat()} ({env}{', proefrun' if dry else ''})", ""]

    def log(self, msg: str):
        print(msg, flush=True)

    def add(self, msg: str = ""):
        print(msg, flush=True)
        self.lines.append(msg)

    def text(self) -> str:
        return "\n".join(self.lines) + "\n"


def load_state(env: str) -> dict:
    p = STATE_DIR / f"{env}.json"
    if p.exists():
        return json.loads(p.read_text())
    return {"cash_eur": C.BUDGET_EUR, "positions": {}, "pending_buys": {}, "history": []}


def save_state(env: str, state: dict):
    STATE_DIR.mkdir(exist_ok=True)
    (STATE_DIR / f"{env}.json").write_text(json.dumps(state, indent=2, sort_keys=True))


def to_eur(amount: float, currency: str, fx: float) -> float:
    return amount / fx if currency == "USD" else amount


def from_eur(amount_eur: float, currency: str, fx: float) -> float:
    return amount_eur * fx if currency == "USD" else amount_eur


def run(env: str, dry: bool) -> int:
    rep = Report(env, dry)
    state = load_state(env)
    api = T212(os.environ.get("T212_API_KEY", ""), os.environ.get("T212_API_SECRET", ""), env)
    today = date.today()
    orders_left = C.MAX_ORDERS_PER_RUN

    def history(action: str, ticker: str, **kw):
        state["history"].append({"date": today.isoformat(), "action": action, "ticker": ticker, **kw})

    # ---------- 1. Account ophalen ----------
    instruments = api.instruments()
    portfolio = {p["ticker"]: p for p in api.portfolio()}
    cash = api.cash()
    active_ids = {o["id"] for o in api.active_orders()}
    ins_by_ticker = {i["ticker"]: i for i in instruments}
    fx = data.eurusd(rep.log)
    rep.add(f"Vrij geld in je Trading 212-account: €{float(cash.get('free') or 0):.2f} · "
            f"budget van de bot: €{state['cash_eur']:.2f} · EUR/USD {fx:.4f}")

    # ---------- 2. Administratie bijwerken ----------
    for t, pb in list(state["pending_buys"].items()):
        p = portfolio.get(t)
        if p and p.get("quantity", 0) > 0:
            state["positions"][t] = {**pb, "qty": p["quantity"], "buy_price": p["averagePrice"],
                                     "stop_order_id": None}
            del state["pending_buys"][t]
            rep.add(f"- Openstaande aankoop {t} is uitgevoerd.")
        elif pb.get("order_id") not in active_ids:
            state["cash_eur"] += pb.get("cost_eur", 0)
            del state["pending_buys"][t]
            rep.add(f"- Aankoop {t} is niet doorgegaan; bedrag terug in budget.")

    for t, pos in list(state["positions"].items()):
        p = portfolio.get(t)
        if not p or p.get("quantity", 0) <= 1e-9:
            # Verdwenen: waarschijnlijk is de stop-order uitgevoerd.
            stop_px = pos["buy_price"] * (1 + C.STOP_LOSS_PCT)
            proceeds = to_eur(pos["qty"] * stop_px, pos["currency"], fx)
            state["cash_eur"] += proceeds
            del state["positions"][t]
            history("stop_triggered", t, proceeds_eur=round(proceeds, 2))
            rep.add(f"- 🔻 {t} is verkocht door de stop-loss (ca. €{proceeds:.2f} terug).")
            continue
        if p["quantity"] > pos["qty"] * 1.02 + 1e-9:
            rep.add(f"- ⚠️ {t}: je hebt meer stuks ({p['quantity']}) dan de bot kocht ({pos['qty']}). "
                    f"Controleer je account; de bot rekent nu met het echte aantal.")
        pos["qty"] = p["quantity"]
        pos["buy_price"] = p["averagePrice"]
        if pos.get("stop_order_id") not in active_ids:
            pos["stop_order_id"] = None

    bot_tickers = set(state["positions"]) | set(state["pending_buys"])
    user_held = {t for t, p in portfolio.items() if t not in bot_tickers and p.get("quantity", 0) > 0}

    # ---------- 3. Markt scannen ----------
    universe = data.load_universe(rep.log)
    mapping = data.map_to_t212(universe, instruments)
    for pos in state["positions"].values():  # eigen posities altijd meenemen
        if pos["yahoo"] not in mapping and pos["ticker"] in ins_by_ticker:
            mapping[pos["yahoo"]] = ins_by_ticker[pos["ticker"]]
    rep.log(f"{len(mapping)} aandelen gekoppeld aan Trading 212")
    close, vol = data.download_prices(sorted(mapping), rep.log)
    metrics = {}
    for sym in close.columns:
        m = compute_metrics(sym, close[sym], vol[sym] if sym in vol.columns else None)
        if m:
            metrics[sym] = m
    ranked = rank(list(metrics.values()))
    rank_pos = {m.symbol: i + 1 for i, m in enumerate(ranked)}
    rep.log(f"{len(metrics)} met data, {len(ranked)} koopwaardig")
    if len(metrics) < 200:
        raise RuntimeError("Te weinig koersdata; bot stopt voor de veiligheid")

    # ---------- 4. Verkopen ----------
    rep.add("")
    rep.add("## Verkopen")
    sold_any = False
    for t, pos in list(state["positions"].items()):
        p = portfolio[t]
        pnl = p["currentPrice"] / p["averagePrice"] - 1 if p["averagePrice"] else 0.0
        reason = sell_reason(pnl=pnl, metrics=metrics.get(pos["yahoo"]), rank_pos=rank_pos.get(pos["yahoo"]),
                             held_days=days_between(pos["bought"], today))
        if not reason:
            continue
        if orders_left <= 0:
            rep.add(f"- ⚠️ Noodrem: max. aantal orders bereikt, {t} niet verkocht.")
            continue
        qty = p["quantity"]
        if p.get("maxSell") is not None:
            qty = min(qty, p["maxSell"])
        proceeds = to_eur(qty * p["currentPrice"], pos["currency"], fx)
        if not dry:
            try:
                if pos.get("stop_order_id"):
                    api.cancel(pos["stop_order_id"])
                    time.sleep(1)
                o = api.market_order(t, -qty)
                orders_left -= 1
                api.wait_until_done(o["id"])
            except T212Error as e:
                rep.add(f"- ❌ Verkoop {t} mislukt: {e}")
                continue
            except requests.RequestException as e:
                rep.add(f"- ❌ Verbindingsfout bij verkoop {t} ({e}); bot stopt met handelen. Controleer je account.")
                orders_left = 0
                continue
        state["cash_eur"] += proceeds
        del state["positions"][t]
        history("sell", t, reason=reason, pnl=round(pnl, 4), proceeds_eur=round(proceeds, 2))
        rep.add(f"- Verkocht **{t}** ({pnl:+.1%}), ca. €{proceeds:.2f}. Reden: {reason}")
        sold_any = True
    if not sold_any:
        rep.add("- Niets verkocht.")

    # ---------- 5. Kopen ----------
    rep.add("")
    rep.add("## Kopen")
    free_slots = C.MAX_POSITIONS - len(state["positions"]) - len(state["pending_buys"])
    account_free = float(cash.get("free") or 0) - C.CASH_BUFFER_EUR
    budget = max(0.0, min(state["cash_eur"], account_free if not dry else state["cash_eur"]))
    yahoo_of = {ins["ticker"]: sym for sym, ins in mapping.items()}
    exclude = {pos["yahoo"] for pos in state["positions"].values()}
    exclude |= {pb["yahoo"] for pb in state["pending_buys"].values()}
    exclude |= {yahoo_of[t] for t in user_held if t in yahoo_of}
    n_buys, per_eur, candidates = plan_buys(ranked, exclude, free_slots, budget)
    if n_buys == 0:
        rep.add(f"- Niets gekocht (vrije plekken: {free_slots}, beschikbaar budget: €{budget:.2f}).")
    new_buys = {}
    for m in candidates:
        if len(new_buys) >= n_buys or orders_left <= 0:
            break
        ins = mapping[m.symbol]
        t, ccy = ins["ticker"], ins["currencyCode"]
        if t in user_held or t in state["positions"]:
            continue
        raw_qty = from_eur(per_eur, ccy, fx) / m.price
        order = None
        for dec in (6, 4, 2, 0):
            q = floor_qty(raw_qty, dec)
            if q <= 0:
                break
            if dry:
                order = {"id": None, "quantity": q}
                break
            try:
                order = api.market_order(t, q)
                orders_left -= 1
                break
            except requests.RequestException as e:
                rep.add(f"- ❌ Verbindingsfout bij kopen {t} ({e}); bot stopt met handelen. Controleer je account.")
                orders_left = 0
                break
            except T212Error as e:
                if e.status != 400:
                    rep.log(f"Kopen {t} mislukt: {e}")
                    break
                rep.log(f"Kopen {t} met {dec} decimalen geweigerd: {e.body[:120]}")
        if not order:
            continue
        cost_eur = to_eur(order["quantity"] * m.price, ccy, fx)
        state["cash_eur"] -= cost_eur
        new_buys[t] = {"ticker": t, "yahoo": m.symbol, "currency": ccy, "bought": today.isoformat(),
                       "cost_eur": round(cost_eur, 2), "order_id": order["id"]}
        history("buy", t, cost_eur=round(cost_eur, 2), score=round(m.score, 4))
        rep.add(f"- Gekocht **{t}** voor ca. €{cost_eur:.2f}. Stijging 3 mnd {m.ret_3m:+.0%}, "
                f"6 mnd {m.ret_6m:+.0%}, beweeglijkheid {m.vol_ann:.0%}, plek {rank_pos[m.symbol]}.")
        if not dry and order["id"] is not None:
            api.wait_until_done(order["id"], timeout=30)

    # Nieuwe aankopen verwerken (uitgevoerd -> positie, anders openstaand)
    if new_buys and not dry:
        time.sleep(5)
        portfolio = {p["ticker"]: p for p in api.portfolio()}
    for t, nb in new_buys.items():
        p = portfolio.get(t)
        if not dry and p and p.get("quantity", 0) > 0:
            state["positions"][t] = {**nb, "qty": p["quantity"], "buy_price": p["averagePrice"],
                                     "stop_order_id": None}
        elif not dry:
            state["pending_buys"][t] = nb
            rep.add(f"- {t} is nog niet uitgevoerd (beurs dicht?); wordt volgende week verwerkt.")

    # ---------- 6. Stop-loss-orders plaatsen ----------
    rep.add("")
    rep.add("## Stop-loss bij Trading 212")
    for t, pos in state["positions"].items():
        if pos.get("stop_order_id") or dry or orders_left <= 0:
            continue
        stop_px = round(pos["buy_price"] * (1 + C.STOP_LOSS_PCT), 2)
        try:
            o = api.stop_loss_sell(t, pos["qty"], stop_px)
            orders_left -= 1
            pos["stop_order_id"] = o["id"]
            rep.add(f"- Stop-order {t} op {stop_px} {pos['currency']}")
        except (T212Error, requests.RequestException) as e:
            rep.add(f"- ⚠️ Stop-order {t} niet gelukt ({getattr(e, 'status', e)}); volgende run probeert de bot het opnieuw.")
        time.sleep(3)

    # ---------- 7. Overzicht ----------
    rep.add("")
    rep.add("## Huidige posities van de bot")
    total_eur = 0.0
    if not state["positions"]:
        rep.add("- Geen.")
    for t, pos in sorted(state["positions"].items()):
        p = portfolio.get(t)
        if not p:
            continue
        val = to_eur(p["quantity"] * p["currentPrice"], pos["currency"], fx)
        total_eur += val
        pnl = p["currentPrice"] / p["averagePrice"] - 1 if p["averagePrice"] else 0
        rep.add(f"- {t}: €{val:.2f} ({pnl:+.1%}), sinds {pos['bought']}")
    rep.add("")
    rep.add(f"**Waarde posities:** ca. €{total_eur:.2f} · **Budget over:** €{state['cash_eur']:.2f} · "
            f"**Totaal:** ca. €{total_eur + state['cash_eur']:.2f} (start €{C.BUDGET_EUR:.2f})")

    state["last_run"] = datetime.now(timezone.utc).isoformat()
    if not dry:
        save_state(env, state)
    REPORT_DIR.mkdir(exist_ok=True)
    text = rep.text()
    (REPORT_DIR / f"{today.isoformat()}-{env}{'-proef' if dry else ''}.md").write_text(text)
    summary = os.environ.get("GITHUB_STEP_SUMMARY")
    if summary:
        with open(summary, "a") as f:
            f.write(text)
    return 0


def main(argv=None) -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--env", choices=["demo", "live"], required=True)
    ap.add_argument("--dry-run", action="store_true")
    a = ap.parse_args(argv)
    return run(a.env, a.dry_run)


if __name__ == "__main__":
    sys.exit(main())
