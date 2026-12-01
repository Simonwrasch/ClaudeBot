"""Pure rekenlogica: geen netwerk, daardoor goed te testen."""
from __future__ import annotations

import math
from dataclasses import dataclass
from datetime import date

import pandas as pd

from . import config as C


@dataclass
class Metrics:
    symbol: str          # Yahoo-symbool
    price: float
    sma50: float
    sma200: float
    ret_3m: float
    ret_6m: float
    vol_ann: float
    avg_turnover: float
    days: int

    @property
    def score(self) -> float:
        return 0.5 * self.ret_3m + 0.5 * self.ret_6m


def compute_metrics(symbol: str, close: pd.Series, volume: pd.Series | None) -> Metrics | None:
    """Bereken de kengetallen voor één aandeel uit dagkoersen."""
    close = close.dropna()
    if len(close) < max(C.MOMENTUM_WINDOWS) + 1:
        return None
    w3, w6 = C.MOMENTUM_WINDOWS
    price = float(close.iloc[-1])
    if not math.isfinite(price) or price <= 0:
        return None
    daily = close.pct_change().dropna()
    vol = float(daily.iloc[-63:].std() * math.sqrt(252)) if len(daily) >= 20 else float("nan")
    turnover = float("nan")
    if volume is not None:
        v = volume.reindex(close.index).fillna(0)
        turnover = float((close * v).iloc[-20:].mean())
    return Metrics(
        symbol=symbol,
        price=price,
        sma50=float(close.iloc[-50:].mean()),
        sma200=float(close.iloc[-200:].mean()) if len(close) >= 200 else float("nan"),
        ret_3m=price / float(close.iloc[-1 - w3]) - 1,
        ret_6m=price / float(close.iloc[-1 - w6]) - 1,
        vol_ann=vol,
        avg_turnover=turnover,
        days=len(close),
    )


def is_buy_eligible(m: Metrics) -> tuple[bool, str]:
    """Voldoet een aandeel aan de koopfilters? Geeft (ja/nee, reden)."""
    if m.days < C.MIN_HISTORY_DAYS:
        return False, "te weinig koersgeschiedenis"
    if m.price < C.MIN_PRICE:
        return False, "koers te laag"
    if not (m.avg_turnover >= C.MIN_AVG_TURNOVER):
        return False, "te weinig handel"
    if not (m.vol_ann <= C.MAX_VOLATILITY_BUY):
        return False, "te beweeglijk/risicovol"
    if not (m.price > m.sma200):
        return False, "onder 200-daags gemiddelde (trend omlaag)"
    if not (m.price > m.sma50):
        return False, "onder 50-daags gemiddelde"
    if m.ret_3m <= 0:
        return False, "geen stijging afgelopen 3 maanden"
    return True, ""


def rank(metrics: list[Metrics]) -> list[Metrics]:
    """Alle koopwaardige aandelen, hoogste score eerst."""
    ok = [m for m in metrics if is_buy_eligible(m)[0]]
    return sorted(ok, key=lambda m: m.score, reverse=True)


def sell_reason(
    *,
    pnl: float,
    metrics: Metrics | None,
    rank_pos: int | None,
    held_days: int,
) -> str | None:
    """Moet een positie van de bot verkocht worden? Geeft de reden, of None."""
    if pnl <= C.STOP_LOSS_PCT:
        return f"stop-loss: {pnl:+.1%}"
    if pnl >= C.TAKE_PROFIT_PCT:
        return f"winst nemen: {pnl:+.1%}"
    if metrics is None:
        # Geen data: liever niets doen dan blind verkopen.
        return None
    if math.isfinite(metrics.sma200) and metrics.price < metrics.sma200:
        return "trend gebroken: koers onder 200-daags gemiddelde"
    if math.isfinite(metrics.vol_ann) and metrics.vol_ann > C.MAX_VOLATILITY_HOLD:
        return f"risico te hoog: beweeglijkheid {metrics.vol_ann:.0%}"
    if held_days >= C.MIN_HOLD_DAYS_FOR_RANK_EXIT and (rank_pos is None or rank_pos > C.EXIT_RANK):
        where = "niet meer koopwaardig" if rank_pos is None else f"gezakt naar plek {rank_pos}"
        return f"zwak momentum: {where}"
    return None


def plan_buys(
    ranked: list[Metrics],
    exclude: set[str],
    free_slots: int,
    cash_eur: float,
) -> tuple[int, float, list[Metrics]]:
    """Bepaal hoeveel aankopen, welk bedrag per aankoop, en de kandidaten op volgorde.

    Geeft (aantal_aankopen, bedrag_per_aankoop_eur, kandidaten). De kandidatenlijst is
    langer dan het aantal aankopen, zodat de bot kan doorschuiven als een aankoop mislukt.
    """
    if free_slots <= 0 or cash_eur < C.MIN_ORDER_EUR:
        return 0, 0.0, []
    slots = min(free_slots, int(cash_eur // C.MIN_ORDER_EUR))
    if slots <= 0:
        return 0, 0.0, []
    per = math.floor(cash_eur / slots * 100) / 100
    candidates = [m for m in ranked if m.symbol not in exclude]
    return slots, per, candidates


def days_between(start_iso: str, today: date) -> int:
    try:
        return (today - date.fromisoformat(start_iso[:10])).days
    except ValueError:
        return 0


def floor_qty(qty: float, decimals: int) -> float:
    f = 10 ** decimals
    return math.floor(qty * f) / f
