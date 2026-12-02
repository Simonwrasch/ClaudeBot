import json
from datetime import date

import numpy as np
import pandas as pd
import pytest

from bot import config as C
from bot import data, main, strategy
from bot.strategy import Metrics


def series(start, end, n=260, noise=0.0, seed=0):
    rng = np.random.default_rng(seed)
    base = np.linspace(start, end, n)
    base = base * (1 + rng.normal(0, noise, n))
    idx = pd.bdate_range("2025-01-01", periods=n)
    return pd.Series(base, index=idx)


def mk(sym="X", price=100, sma50=90, sma200=80, r3=0.2, r6=0.3, vol=0.3, turn=1e8, days=260):
    return Metrics(sym, price, sma50, sma200, r3, r6, vol, turn, days)


# ---------- kengetallen ----------
def test_metrics_uptrend():
    s = series(50, 100)
    m = strategy.compute_metrics("UP", s, pd.Series(1e6, index=s.index))
    assert m.ret_3m > 0 and m.ret_6m > m.ret_3m
    assert m.price > m.sma50 > m.sma200
    assert strategy.is_buy_eligible(m)[0]


def test_metrics_too_short():
    assert strategy.compute_metrics("S", series(1, 2, n=100), None) is None


def test_downtrend_not_eligible():
    s = series(100, 50)
    m = strategy.compute_metrics("DN", s, pd.Series(1e7, index=s.index))
    ok, why = strategy.is_buy_eligible(m)
    assert not ok


@pytest.mark.parametrize("kw,expect", [
    (dict(vol=0.9), "beweeglijk"),
    (dict(price=1.5, sma50=1, sma200=1), "koers te laag"),
    (dict(turn=1e5), "handel"),
    (dict(price=70), "200"),
    (dict(r3=-0.01), "3 maanden"),
])
def test_filters(kw, expect):
    ok, why = strategy.is_buy_eligible(mk(**kw))
    assert not ok and expect in why


def test_rank_order():
    a, b, c = mk("A", r3=0.1, r6=0.1), mk("B", r3=0.4, r6=0.5), mk("C", vol=0.9)
    assert [m.symbol for m in strategy.rank([a, b, c])] == ["B", "A"]


# ---------- verkoopregels ----------
def test_stop_loss_and_take_profit():
    assert "stop-loss" in strategy.sell_reason(pnl=-0.10, metrics=mk(), rank_pos=1, held_days=1)
    assert "winst" in strategy.sell_reason(pnl=0.75, metrics=mk(), rank_pos=1, held_days=1)
    assert strategy.sell_reason(pnl=0.74, metrics=mk(), rank_pos=1, held_days=1) is None


def test_trend_and_risk_exit():
    assert "trend" in strategy.sell_reason(pnl=0, metrics=mk(price=70), rank_pos=None, held_days=1)
    assert "risico" in strategy.sell_reason(pnl=0, metrics=mk(vol=0.85), rank_pos=1, held_days=1)


def test_rank_exit_respects_min_hold():
    assert strategy.sell_reason(pnl=0, metrics=mk(), rank_pos=80, held_days=7) is None
    assert "momentum" in strategy.sell_reason(pnl=0, metrics=mk(), rank_pos=80, held_days=14)
    assert strategy.sell_reason(pnl=0, metrics=mk(), rank_pos=50, held_days=30) is None


def test_no_data_no_blind_sell():
    assert strategy.sell_reason(pnl=0.05, metrics=None, rank_pos=None, held_days=99) is None


# ---------- kopen ----------
def test_plan_buys_split_and_exclude():
    ranked = [mk(s) for s in "ABCDEFGHIJKL"]
    n, per, cands = strategy.plan_buys(ranked, {"A"}, free_slots=10, cash_eur=250)
    assert n == 10 and per == 25.0 and cands[0].symbol == "B"


def test_plan_buys_small_cash():
    n, per, _ = strategy.plan_buys([mk("A"), mk("B")], set(), free_slots=10, cash_eur=12)
    assert n == 2 and per == 6.0
    assert strategy.plan_buys([mk("A")], set(), 10, 4)[0] == 0


def test_floor_qty():
    assert strategy.floor_qty(1.23456789, 4) == 1.2345
    assert strategy.floor_qty(0.9, 0) == 0


# ---------- koppeling Trading 212 ----------
def test_mapping():
    uni = pd.DataFrame({"yahoo": ["AAPL", "BRK-B", "ASML.AS", "MC.PA", "SAP.DE", "ZZZ.AS"]})
    ins = [
        {"ticker": "AAPL_US_EQ", "shortName": "AAPL", "type": "STOCK", "currencyCode": "USD"},
        {"ticker": "BRK.B_US_EQ", "shortName": "BRK.B", "type": "STOCK", "currencyCode": "USD"},
        {"ticker": "ASMLa_EQ", "shortName": "ASML", "type": "STOCK", "currencyCode": "EUR"},
        {"ticker": "ASML_US_EQ", "shortName": "ASML", "type": "STOCK", "currencyCode": "USD"},
        {"ticker": "MCp_EQ", "shortName": "MC", "type": "STOCK", "currencyCode": "EUR"},
        {"ticker": "SAPd_EQ", "shortName": "SAP", "type": "STOCK", "currencyCode": "EUR"},
        {"ticker": "3ASMl1_EQ", "shortName": "3ASM", "type": "ETF", "currencyCode": "GBX"},
    ]
    m = data.map_to_t212(uni, ins)
    assert m["AAPL"]["ticker"] == "AAPL_US_EQ"
    assert m["BRK-B"]["ticker"] == "BRK.B_US_EQ"
    assert m["ASML.AS"]["ticker"] == "ASMLa_EQ"
    assert m["MC.PA"]["ticker"] == "MCp_EQ"
    assert m["SAP.DE"]["ticker"] == "SAPd_EQ"
    assert "ZZZ.AS" not in m


# ---------- volledige run met nep-API ----------
class FakeAPI:
    def __init__(self, portfolio, free=1000):
        self.port = {p["ticker"]: p for p in portfolio}
        self.free = free
        self.orders = []
        self.active = {}
        self.next_id = 1
        self.prices = {}

    def instruments(self):
        return [
            {"ticker": "AAA_US_EQ", "shortName": "AAA", "type": "STOCK", "currencyCode": "USD"},
            {"ticker": "BBBa_EQ", "shortName": "BBB", "type": "STOCK", "currencyCode": "EUR"},
            {"ticker": "OLD_US_EQ", "shortName": "OLD", "type": "STOCK", "currencyCode": "USD"},
            {"ticker": "USR_US_EQ", "shortName": "USR", "type": "STOCK", "currencyCode": "USD"},
        ] + [{"ticker": f"F{i}_US_EQ", "shortName": f"F{i}", "type": "STOCK", "currencyCode": "USD"}
             for i in range(300)]

    def portfolio(self):
        return list(self.port.values())

    def cash(self):
        return {"free": self.free}

    def active_orders(self):
        return [{"id": i} for i in self.active]

    def _id(self):
        self.next_id += 1
        return self.next_id

    def market_order(self, t, q):
        self.orders.append(("market", t, q))
        oid = self._id()
        px = self.prices.get(t, 100.0)
        if q > 0:
            self.port[t] = {"ticker": t, "quantity": q, "averagePrice": px, "currentPrice": px}
        else:
            self.port.pop(t, None)
        return {"id": oid, "quantity": q}

    def stop_loss_sell(self, t, q, px):
        q = -abs(q)
        self.orders.append(("stop", t, q, px))
        oid = self._id()
        self.active[oid] = t
        return {"id": oid}

    def cancel(self, oid):
        self.orders.append(("cancel", oid))
        self.active.pop(oid, None)

    def wait_until_done(self, oid, timeout=60):
        return True


@pytest.fixture
def env(tmp_path, monkeypatch):
    monkeypatch.delenv("GITHUB_STEP_SUMMARY", raising=False)  # test-rapporten niet in het echte rapport
    monkeypatch.setattr(main, "STATE_DIR", tmp_path / "state")
    monkeypatch.setattr(main, "REPORT_DIR", tmp_path / "reports")
    monkeypatch.setattr(main.time, "sleep", lambda s: None)
    monkeypatch.setattr(data, "eurusd", lambda log: 1.10)
    syms = ["AAA", "BBB.AS", "OLD", "USR"] + [f"F{i}" for i in range(300)]
    monkeypatch.setattr(data, "load_universe", lambda log: pd.DataFrame({"yahoo": syms}))

    def prices(symbols, log):
        cols, vols = {}, {}
        for s in symbols:
            if s == "AAA":
                ser = series(40, 100)          # sterkste stijger
            elif s == "BBB.AS":
                ser = series(60, 100)
            elif s == "OLD":
                ser = series(150, 100)         # dalend -> verkopen
            elif s == "USR":
                ser = series(10, 100)          # supersterk, maar al van gebruiker
            else:
                i = int(s[1:])
                ser = series(100, 100 + (i % 40), noise=0.001, seed=i)
            cols[s] = ser
            vols[s] = pd.Series(1e6, index=ser.index)
        return pd.DataFrame(cols), pd.DataFrame(vols)

    monkeypatch.setattr(data, "download_prices", prices)
    return tmp_path


def test_full_run(env, monkeypatch):
    api = FakeAPI([
        {"ticker": "OLD_US_EQ", "quantity": 0.2, "averagePrice": 150, "currentPrice": 140},
        {"ticker": "USR_US_EQ", "quantity": 3, "averagePrice": 10, "currentPrice": 100},
    ])
    monkeypatch.setattr(main, "T212", lambda *a: api)
    state = {"cash_eur": 200.0, "pending_buys": {}, "history": [],
             "positions": {"OLD_US_EQ": {"ticker": "OLD_US_EQ", "yahoo": "OLD", "currency": "USD",
                                         "bought": "2025-01-01", "qty": 0.2, "buy_price": 150,
                                         "stop_order_id": 99, "cost_eur": 27}}}
    api.active[99] = "OLD_US_EQ"
    main.save_state("demo", state)

    assert main.run("demo", dry=False) == 0
    st = json.loads((env / "state" / "demo.json").read_text())

    # OLD verkocht (trend omlaag) en eerst de stop-order geannuleerd
    assert ("cancel", 99) in api.orders
    assert ("market", "OLD_US_EQ", -0.2) in api.orders
    assert "OLD_US_EQ" not in st["positions"]
    # Aandeel van de gebruiker zelf nooit aangeraakt
    assert not any(o[1] == "USR_US_EQ" for o in api.orders if o[0] != "cancel")
    # Max posities, AAA (sterkste) gekocht, allemaal met stop-order
    assert len(st["positions"]) == C.MAX_POSITIONS
    assert "AAA_US_EQ" in st["positions"]
    assert all(p["stop_order_id"] for p in st["positions"].values())
    stops = [o for o in api.orders if o[0] == "stop"]
    assert all(abs(o[3] - 90.0) < 0.01 for o in stops)  # 10% onder 100
    # Budget: 200 + ~25 opbrengst, verdeeld; nooit negatief
    assert st["cash_eur"] >= -0.01
    total_bought = sum(p["cost_eur"] for p in st["positions"].values())
    assert total_bought <= 200 + 0.2 * 140 / 1.10 + 0.01


def test_stop_triggered_between_runs(env, monkeypatch):
    api = FakeAPI([])  # positie is weg: stop-order is uitgevoerd
    monkeypatch.setattr(main, "T212", lambda *a: api)
    main.save_state("demo", {"cash_eur": 0.0, "pending_buys": {}, "history": [], "positions": {
        "AAA_US_EQ": {"ticker": "AAA_US_EQ", "yahoo": "AAA", "currency": "USD", "bought": "2025-01-01",
                      "qty": 1.0, "buy_price": 110.0, "stop_order_id": 5, "cost_eur": 100}}})
    main.run("demo", dry=False)
    st = json.loads((env / "state" / "demo.json").read_text())
    assert any(h["action"] == "stop_triggered" for h in st["history"])


def test_dry_run_places_no_orders(env, monkeypatch):
    api = FakeAPI([])
    monkeypatch.setattr(main, "T212", lambda *a: api)
    main.run("demo", dry=True)
    assert api.orders == []
    assert not (env / "state" / "demo.json").exists()


def test_respects_account_cash(env, monkeypatch):
    api = FakeAPI([], free=30)
    monkeypatch.setattr(main, "T212", lambda *a: api)
    main.run("demo", dry=False)
    st = json.loads((env / "state" / "demo.json").read_text())
    spent = sum(p["cost_eur"] for p in st["positions"].values())
    assert spent <= 29.0 + 0.01


# ---------- de echte API-client: richting van orders ----------
def test_client_stop_loss_is_a_sell(monkeypatch):
    from bot.t212 import T212
    sent = []
    api = T212("k", "s", "demo")
    monkeypatch.setattr(api, "_req", lambda m, p, json=None, retries=0: sent.append((p, json)) or {"id": 1})
    api.stop_loss_sell("AAPL_US_EQ", 0.5, 90.0)
    api.stop_loss_sell("AAPL_US_EQ", -0.5, 90.0)
    assert all(j["quantity"] < 0 for p, j in sent), "stop-loss moet een VERKOOP (negatief) zijn"
    assert sent[0][0] == "/equity/orders/stop" and sent[0][1]["quantity"] == -0.5


def test_full_run_stops_are_sells(env, monkeypatch):
    api = FakeAPI([])
    monkeypatch.setattr(main, "T212", lambda *a: api)
    main.run("demo", dry=False)
    stops = [o for o in api.orders if o[0] == "stop"]
    assert stops and all(o[2] < 0 for o in stops)
