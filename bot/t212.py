"""Kleine client voor de Trading 212 Public API (v0)."""
from __future__ import annotations

import base64
import time

import requests


class T212Error(Exception):
    def __init__(self, status: int, body: str):
        super().__init__(f"HTTP {status}: {body[:300]}")
        self.status = status
        self.body = body


class T212:
    def __init__(self, api_key: str, api_secret: str, env: str):
        if env not in ("demo", "live"):
            raise ValueError("env moet 'demo' of 'live' zijn")
        if not api_key or not api_secret:
            raise ValueError("API key en secret ontbreken (stel ze in als GitHub Secrets)")
        token = base64.b64encode(f"{api_key}:{api_secret}".encode()).decode()
        self.base = f"https://{env}.trading212.com/api/v0"
        self.s = requests.Session()
        self.s.headers.update({"Authorization": f"Basic {token}", "Content-Type": "application/json"})

    def _req(self, method: str, path: str, *, json=None, retries: int = 4):
        for attempt in range(retries + 1):
            r = self.s.request(method, self.base + path, json=json, timeout=30)
            if r.status_code == 429 and attempt < retries:
                reset = r.headers.get("x-ratelimit-reset")
                wait = 6.0
                if reset and reset.isdigit():
                    wait = max(1.0, min(65.0, int(reset) - time.time() + 0.5))
                time.sleep(wait)
                continue
            if r.status_code >= 400:
                raise T212Error(r.status_code, r.text)
            if not r.text:
                return None
            return r.json()
        raise T212Error(429, "rate limit")

    # --- account ---
    def cash(self) -> dict:
        return self._req("GET", "/equity/account/cash")

    def portfolio(self) -> list[dict]:
        return self._req("GET", "/equity/portfolio")

    def instruments(self) -> list[dict]:
        return self._req("GET", "/equity/metadata/instruments")

    # --- orders ---
    def active_orders(self) -> list[dict]:
        return self._req("GET", "/equity/orders")

    def order(self, order_id: int) -> dict | None:
        try:
            return self._req("GET", f"/equity/orders/{order_id}")
        except T212Error as e:
            if e.status == 404:
                return None  # niet meer actief: uitgevoerd of geannuleerd
            raise

    def market_order(self, ticker: str, quantity: float) -> dict:
        """Positieve quantity = kopen, negatieve = verkopen."""
        return self._req("POST", "/equity/orders/market",
                         json={"ticker": ticker, "quantity": quantity}, retries=1)

    def stop_order(self, ticker: str, quantity: float, stop_price: float) -> dict:
        return self._req("POST", "/equity/orders/stop", json={
            "ticker": ticker, "quantity": quantity, "stopPrice": stop_price,
            "timeValidity": "GOOD_TILL_CANCEL"}, retries=1)

    def cancel(self, order_id: int) -> None:
        try:
            self._req("DELETE", f"/equity/orders/{order_id}")
        except T212Error as e:
            if e.status != 404:
                raise

    def wait_until_done(self, order_id: int, timeout: float = 60) -> bool:
        """Wacht tot een order niet meer actief is. True = afgerond, False = nog open."""
        end = time.time() + timeout
        while time.time() < end:
            time.sleep(2)
            o = self.order(order_id)
            if o is None or o.get("status") in ("FILLED", "CANCELLED", "REJECTED"):
                return True
        return False
