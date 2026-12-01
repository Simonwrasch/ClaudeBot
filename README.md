# Wekelijkse momentum-bot voor Trading 212

Elke **woensdag rond 15:40 (winter) / 16:40 (zomer)** scant deze bot ruim 1.600 aandelen
(S&P 500, S&P 400, S&P 600, AEX, AMX, CAC 40 en DAX) en handelt met een eigen budget van **€250**.

> ⚠️ Deze bot handelt met echt geld en kan verlies maken. Hij voorspelt niets: hij volgt vaste regels
> op basis van koersen. Resultaten uit het verleden zeggen niets over de toekomst. Geen financieel advies.

## De regels

**Kopen** (tot maximaal 10 aandelen, budget gelijk verdeeld):
- koers boven het 50- én 200-daags gemiddelde (trend omhoog)
- gestegen in de afgelopen 3 maanden
- beweeglijkheid onder 60% per jaar (niet te riskant)
- koers minimaal 2 en genoeg dagelijkse handel (geen piepkleine fondsjes)
- de sterkste stijgers (gemiddelde van 3 en 6 maanden) eerst

**Verkopen**:
- **-10%**: direct na aankoop zet de bot een echte stop-order bij Trading 212, zodat dit ook tussen woensdagen werkt
- **+75%**: winst nemen
- trend gebroken (koers onder 200-daags gemiddelde)
- risico te hoog (beweeglijkheid boven 80%)
- zwak momentum: uit de top-50 gezakt (pas na minimaal 14 dagen bezit)

**Wat de bot nooit doet**:
- aandelen aanraken die jij zelf al hebt (ook niet in je pies)
- meer uitgeven dan zijn budget of het vrije geld in je account
- meer dan 25 orders per keer plaatsen
- handelen als de tests falen, of als er te weinig koersdata is

Alle instellingen staan in `bot/config.py`.

**Belangrijk voor jou:**
- Zorg dat er minimaal **€250 vrij geld** in je account staat (niet in een pie), anders koopt de bot minder.
- Koop of verkoop **niet zelf** de aandelen die de bot heeft; dan raakt zijn administratie in de war.

## Hoe zie ik wat hij gedaan heeft?
- Op GitHub: tabblad **Actions** → klik op een run → onderaan staat het rapport.
- In de map `reports/` staat elk rapport ook als bestand.
- `state/live.json` is de administratie van de bot (welke aandelen van hem zijn).

## Aan/uit
- **Uitzetten**: Settings → Secrets and variables → Actions → tabblad *Variables* → `BOT_ENABLED` op `false`.
- **Noodstop helemaal**: tabblad Actions → *Wekelijkse bot* → `...` → *Disable workflow*.
- Let op: bij uitzetten blijven de stop-orders bij Trading 212 gewoon staan en blijven de aandelen in je account.

## Handmatig draaien
Actions → *Wekelijkse bot* → **Run workflow** → kies `demo` of `live`, en eventueel *Proefrun*.
