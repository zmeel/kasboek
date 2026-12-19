# CLAUDE.md — Kasboek

Kasboek is een lokale, single-user webapp (FastAPI + Jinja2 + HTMX + Chart.js + SQLite, in
Docker) die bank-CSV's inleest, transacties labelt en financiële overzichten en statistieken
toont. **De volledige specificatie staat in `SPEC.md` — lees die eerst en volg de fasering
uit §10.**

## Werkafspraak: alleen bouwen op verzoek

- **Bouw of wijzig alleen iets als de gebruiker daar expliciet om vraagt.**
- Stelt de gebruiker een vraag, geef dan alleen antwoord. Begin niet uit jezelf met bouwen.
- Bij twijfel of iets een vraag of een opdracht is: vraag het na.
- Committen en pushen naar GitHub van werk dat wél gevraagd is, mag zonder aparte toestemming.

## Commando's

```bash
docker compose up --build            # app op http://127.0.0.1:8765 (poort via .env, zie .env.example)
pytest                               # alle tests
pytest tests/test_function_length.py # alleen de 20-regelcheck
ruff check . && ruff format --check . # lint + format
mypy app                             # type check (strict)
alembic revision --autogenerate -m "beschrijving"  # nieuwe migratie
alembic upgrade head                 # migraties toepassen
sh scripts/lock_requirements.sh      # requirements.lock opnieuw maken na een wijziging in requirements.txt (Docker)
```

Draai vóór iedere commit: `ruff format . && ruff check . && mypy app && pytest`.

## Harde regels

1. **Geen functie of methode langer dan 20 regels** (van `def` t/m laatste regel, exclusief
   docstring). `tests/test_function_length.py` dwingt dit af. Splits in helpers met
   beschrijvende namen; nooit code samenpersen op één regel om de check te halen.
2. **Geld is altijd `int` in centen.** Nooit `float`. Parsen via `Decimal` in `app/money.py`.
   Bedragen hebben een teken: negatief = af, positief = bij.
3. **Human readable code**: duidelijke namen, type hints overal, één verantwoordelijkheid per
   functie, geen slimme one-liners.
4. **Nooit echte bankdata committen.** Fixtures in `tests/fixtures/` zijn synthetisch
   (verzonnen namen, IBAN's als `NL00TEST0000000001`). `data/`, `*.db` en CSV's buiten
   `tests/fixtures/` staan in `.gitignore`.
5. **Geen externe netwerkverbindingen** in de app: geen CDN's (HTMX en Chart.js staan in
   `app/web/static/`), geen telemetrie.
7. **Geen inline JavaScript** in templates (`onclick=`, `<script>` met code): de
   Content-Security-Policy blokkeert het. Gebruik een `data-`attribuut en `app/web/static/app.js`.
   Wijzigende routes zijn POST; `app/web/security.py` weigert ze van andere sites (SPEC §8.1).
6. Schemawijzigingen **alleen via Alembic-migraties**, nooit `create_all()` in productiecode.
   Migraties draaien met foreign keys uit (zie `migrations/env.py`); nieuwe kolom bij voorkeur
   via `op.add_column` zonder batch. Test iedere migratie op een database mét data.

## Architectuur

```
web → services → db
          ↘ importers (puur, geen DB)
```

- `app/importers/`: zet een bank-CSV om naar `NormalizedTransaction`. Geen database-toegang.
- `app/services/`: alle business logic (import, zoeken, labelen, overboekingen, statistiek).
- `app/db/`: modellen, sessie, en `queries.py` met de vertaling `TransactionFilter` → `WHERE`.
- `app/web/`: dunne routes; valideren, service aanroepen, template renderen. Geen SQL hier.

`TransactionFilter` is de centrale zoekbeschrijving en wordt hergebruikt door de
transactielijst, bulk-labelen, export, statistiek en label-regels. Voeg nieuwe filters daar
toe (één functie per filteronderdeel in `db/queries.py`), niet ad hoc in een route.

## Nieuwe bank of financiële instelling toevoegen

1. Nieuw bestand `app/importers/<instelling>_<rekeningtype>.py` dat het `Importer`-protocol
   implementeert (`name`, `institution`, `account_type`, `matches(header)`, `parse_row(row)`
   (of `None` om een regel over te slaan), `finish(rows)` (meestal `unchanged`)).
2. Registreer in `app/importers/registry.py`.
3. Synthetische fixture in `tests/fixtures/` met de exacte header van de bank.
4. Tests: detectie, veldmapping, teken van bedrag, datumformaat, randgevallen.
5. Services, database en web-laag hoeven **niet** te veranderen. Moet dat wel, dan is het
   genormaliseerde formaat onvolledig: pas `NormalizedTransaction` bewust aan (met migratie).

## Financiële domeinregels

- Interne overboekingen (`is_internal_transfer`) tellen **niet** mee als inkomsten/uitgaven.
- Labeltotalen zijn **netto** (terugbetalingen verlagen de uitgaven van het label).
- Een transactie heeft **hooguit één label** (`transactions.label_id`), in twee niveaus
  (hoofdlabel / sublabel); een hoofdlabel omvat zijn sublabels in filters en totalen.
  Daarnaast **tags** (`labels.kind = 'tag'`, koppeltabel `transaction_labels`): meerdere per
  transactie, tagtotalen kunnen overlappen; toon dat in de UI. Zie SPEC §5.2.
- Deduplicatie via `fingerprint` + `UNIQUE(account_id, fingerprint)`; zie SPEC §4.1.
- ING-spaarrekeningnummers zijn geen IBAN's; behandel rekeningnummers als generieke tekst.
- Kopen/verkopen van beleggingen (`TRADE_TYPES`) is intern; de waarde van beleggingen komt
  uit waarderingen plus aankopen daarna (`services/positions.py`), zie SPEC §4.4.

## Conventies

- Code, identifiers en commentaar in het Engels; UI-teksten in het Nederlands.
- Datums intern als `datetime.date` / ISO-string `YYYY-MM-DD`; in de UI `DD-MM-YYYY`.
- Bedragen in de UI via de template-filter uit `money.py` (`€ 1.234,56`).
- Aggregaties in SQL, niet in Python-loops.
- Iedere service-functie en iedere importer krijgt tests; tests draaien op een tijdelijke
  SQLite-database.
- Kleine, gerichte commits met een beschrijvende boodschap.
