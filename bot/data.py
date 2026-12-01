"""Universum (welke aandelen de bot scant), koppeling met Trading 212 en koersdata."""
from __future__ import annotations

import io
import time
from pathlib import Path

import pandas as pd
import requests

from . import config as C

ROOT = Path(__file__).resolve().parent.parent
UNIVERSE_CSV = ROOT / "universe.csv"

_WIKI = "https://en.wikipedia.org/wiki/"
_UA = {"User-Agent": "Mozilla/5.0 (weekly-momentum-bot; personal use)"}

# (pagina, tabel-index, kolom met ticker, suffix als die ontbreekt, markt)
_SOURCES = [
    ("List_of_S%26P_500_companies", 0, "Symbol", "", "US"),
    ("List_of_S%26P_400_companies", 0, "Symbol", "", "US"),
    ("List_of_S%26P_600_companies", 0, "Symbol", "", "US"),
    ("AEX_index", None, "Ticker", ".AS", "EU"),
    ("AMX_index", None, "Ticker symbol", ".AS", "EU"),
    ("CAC_40", None, "Ticker", ".PA", "EU"),
    ("DAX", None, "Ticker", ".DE", "EU"),
]

# Yahoo-beurssuffix -> letter die Trading 212 achter de ticker zet (bv. ASMLa_EQ, MCp_EQ, SAPd_EQ)
EU_SUFFIX = {".AS": "a", ".PA": "p", ".DE": "d"}


def _norm_us(sym: str) -> str:
    return sym.upper().replace(".", "").replace("-", "").replace("/", "")


def build_universe() -> pd.DataFrame:
    rows = []
    for page, idx, col, suffix, market in _SOURCES:
        html = requests.get(_WIKI + page, headers=_UA, timeout=30).text
        tables = pd.read_html(io.StringIO(html))
        cands = [tables[idx]] if idx is not None else [t for t in tables if col in t.columns]
        if not cands:
            raise RuntimeError(f"Geen tabel gevonden op {page}")
        for sym in cands[0][col].dropna().astype(str):
            sym = sym.strip().split()[0]
            if market == "US":
                sym = sym.replace(".", "-")  # Yahoo: BRK-B
            elif "." not in sym:
                sym = sym + suffix
            rows.append({"yahoo": sym, "market": market})
    df = pd.DataFrame(rows).drop_duplicates("yahoo")
    if len(df) < 1000:
        raise RuntimeError(f"Universum verdacht klein ({len(df)})")
    return df


def load_universe(log) -> pd.DataFrame:
    """Probeer een verse lijst van Wikipedia; val terug op universe.csv."""
    try:
        df = build_universe()
        df.to_csv(UNIVERSE_CSV, index=False)
        log(f"Universum ververst: {len(df)} aandelen")
        return df
    except Exception as e:  # noqa: BLE001
        log(f"Universum verversen mislukt ({e}); gebruik opgeslagen lijst")
        return pd.read_csv(UNIVERSE_CSV)


def map_to_t212(universe: pd.DataFrame, instruments: list[dict]) -> dict[str, dict]:
    """Koppel Yahoo-symbolen aan Trading 212-instrumenten. Geeft {yahoo: instrument}."""
    us, eu = {}, {}
    for ins in instruments:
        if ins.get("type") != "STOCK" or ins.get("currencyCode") not in C.ALLOWED_CURRENCIES:
            continue
        t, short = ins.get("ticker", ""), ins.get("shortName", "")
        if t.endswith("_US_EQ") and ins["currencyCode"] == "USD":
            us[_norm_us(short)] = ins
        elif ins["currencyCode"] == "EUR":
            eu[t] = ins
    out = {}
    for sym in universe["yahoo"]:
        if "." in sym and sym[sym.index("."):] in EU_SUFFIX:
            base, suf = sym.split(".", 1)
            ins = eu.get(f"{base.replace('-', '')}{EU_SUFFIX['.' + suf]}_EQ")
        else:
            ins = us.get(_norm_us(sym))
        if ins:
            out[sym] = ins
    return out


def download_prices(symbols: list[str], log, chunk: int = 150):
    """Dagkoersen (1 jaar + marge) via Yahoo Finance. Geeft (close_df, volume_df)."""
    import yfinance as yf

    closes, vols = [], []
    for i in range(0, len(symbols), chunk):
        part = symbols[i:i + chunk]
        for attempt in range(3):
            try:
                df = yf.download(part, period="14mo", interval="1d", auto_adjust=True,
                                 progress=False, threads=True, group_by="column")
                if df is None or df.empty:
                    raise RuntimeError("lege download")
                closes.append(df["Close"] if len(part) > 1 else df[["Close"]].set_axis(part, axis=1))
                vols.append(df["Volume"] if len(part) > 1 else df[["Volume"]].set_axis(part, axis=1))
                break
            except Exception as e:  # noqa: BLE001
                log(f"Download blok {i // chunk + 1} poging {attempt + 1} mislukt: {e}")
                time.sleep(10 * (attempt + 1))
        time.sleep(1)
    if not closes:
        raise RuntimeError("Geen koersdata kunnen downloaden")
    close = pd.concat(closes, axis=1)
    vol = pd.concat(vols, axis=1)
    close = close.loc[:, ~close.columns.duplicated()]
    vol = vol.loc[:, ~vol.columns.duplicated()]
    return close, vol


def eurusd(log) -> float:
    """Hoeveel USD is 1 EUR."""
    import yfinance as yf

    try:
        s = yf.download("EURUSD=X", period="10d", interval="1d", progress=False, auto_adjust=True)["Close"]
        val = float(s.dropna().iloc[-1].squeeze())
        if 0.5 < val < 2.5:
            return val
    except Exception as e:  # noqa: BLE001
        log(f"Wisselkoers ophalen mislukt: {e}")
    raise RuntimeError("Geen betrouwbare EUR/USD-koers; bot stopt voor de veiligheid")
