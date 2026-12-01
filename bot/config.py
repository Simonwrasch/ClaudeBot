"""Instellingen van de bot. Pas hier de regels aan."""

# --- Budget en portefeuille ---
BUDGET_EUR = 250.0          # Startbudget waarmee de bot mag werken
MAX_POSITIONS = 10          # Maximaal aantal aandelen tegelijk
MIN_ORDER_EUR = 5.0         # Kleinere aankopen dan dit doet de bot niet
CASH_BUFFER_EUR = 1.0       # Houdt altijd dit bedrag vrij in je account (voor kosten/afronding)

# --- Verkoopregels ---
STOP_LOSS_PCT = -0.10       # Verkoop bij 10% verlies (ook als echte stop-order bij Trading 212)
TAKE_PROFIT_PCT = 0.75      # Verkoop bij 75% winst
MAX_VOLATILITY_HOLD = 0.80  # Verkoop als de jaarlijkse beweeglijkheid hoger wordt dan 80%
EXIT_RANK = 50              # Verkoop als het aandeel uit de top-50 van de ranglijst zakt...
MIN_HOLD_DAYS_FOR_RANK_EXIT = 14  # ...maar pas na minimaal 14 dagen bezit (voorkomt heen-en-weer handelen)

# --- Koopregels (filters) ---
MAX_VOLATILITY_BUY = 0.60   # Alleen kopen als de jaarlijkse beweeglijkheid onder 60% ligt
MIN_PRICE = 2.0             # Geen 'penny stocks'
MIN_AVG_TURNOVER = 5_000_000  # Minimaal 5 miljoen (USD/EUR) gemiddelde dagomzet: genoeg handel
MIN_HISTORY_DAYS = 220      # Minimaal ~1 jaar koersdata nodig

# --- Score ---
# Score = gemiddelde van de stijging over 3 en 6 maanden (momentum)
MOMENTUM_WINDOWS = (63, 126)  # handelsdagen (~3 en ~6 maanden)

# --- Veiligheid ---
MAX_ORDERS_PER_RUN = 25     # Noodrem: nooit meer orders dan dit in één run
ALLOWED_CURRENCIES = ("USD", "EUR")
