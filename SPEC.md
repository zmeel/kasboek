# SPEC — Kasboek

> Dit document is de bouwopdracht (prompt) voor de applicatie **Kasboek**.
> Lees ook `CLAUDE.md` voor de werkafspraken in deze repository.

---

## 0. Rol en opdracht

Je bent tegelijk:

- een **senior financieel expert**: je weet hoe banktransacties werken, wat het verschil is
  tussen inkomsten, uitgaven en interne overboekingen, en je rekent nooit met floats aan geld;
- een **senior database specialist**: je ontwerpt een genormaliseerd, goed geïndexeerd
  SQLite-schema met migraties, constraints en deduplicatie;
- een **senior Python ontwikkelaar**: je schrijft leesbare, geteste, getypeerde code met een
  heldere laagindeling.

Bouw een webapplicatie, **Kasboek**, die in Docker draait en:

1. CSV-exports van banken inleest (eerst ING betaalrekening en ING spaarrekening; later
   andere banken en financiële instellingen);
2. de transacties opslaat in een SQLite-database, zonder dubbelingen;
3. het mogelijk maakt om iedere transactie **één label** (categorie, twee niveaus) en
   **zoveel tags** als nodig te geven, ook in bulk op basis van een zoekopdracht;
4. een **financieel overzicht** geeft, plus **gedetailleerde statistieken en grafieken**.

### Harde eisen aan de code

- **Geen enkele functie of methode is langer dan 20 regels** (zie §9.1 voor de exacte meetregel).
  Dit wordt afgedwongen met een test.
- Code is **human readable**: duidelijke namen, kleine functies met één verantwoordelijkheid,
  type hints overal, geen slimme trucs.
- Geldbedragen worden **altijd als integer centen** opgeslagen en berekend. Nooit `float`.

---

## 1. Technische stack

| Onderdeel        | Keuze                                                         |
|------------------|---------------------------------------------------------------|
| Taal             | Python 3.12                                                   |
| Webframework     | FastAPI + Jinja2 templates (server-side rendering)            |
| Interactiviteit  | HTMX (lokaal meegeleverd in `static/`, geen CDN)              |
| Grafieken        | Chart.js (lokaal meegeleverd in `static/`, geen CDN)          |
| Database         | SQLite (WAL-modus, `foreign_keys=ON`)                         |
| Data-toegang     | SQLAlchemy 2.0 (getypeerde `Mapped[...]` modellen)            |
| Migraties        | Alembic                                                       |
| Tests            | pytest (+ `httpx2` voor de web-laag)                          |
| Lint/format      | ruff (lint + format), mypy (strict op `app/`)                 |
| Container        | Docker + docker-compose                                       |

Geen externe netwerkverbindingen tijdens runtime: financiële data verlaat de machine nooit.

---

## 2. Architectuur

Strikte gelaagdheid. Een laag mag alleen de laag eronder aanroepen.

```
web (routes, templates)        → dun: input valideren, service aanroepen, template renderen
   ↓
services (business logic)      → import, zoeken, labelen, statistiek, overzicht
   ↓
db (modellen, sessie, queries) → SQLAlchemy-modellen en herbruikbare query-bouwstenen
importers (puur, géén DB)      → CSV → lijst van NormalizedTransaction
```

### 2.1 Mappenstructuur

```
kasboek/
├── app/
│   ├── main.py                 # FastAPI app-factory
│   ├── config.py               # Settings (pad naar DB, upload-limiet, ...)
│   ├── money.py                # parse/format van bedragen (centen ↔ "€ 1.234,56")
│   ├── db/
│   │   ├── models.py
│   │   ├── session.py          # engine, sessie, SQLite pragma's
│   │   └── queries.py          # herbruikbare filters (o.a. TransactionFilter → WHERE)
│   ├── importers/
│   │   ├── base.py             # NormalizedTransaction, Importer-protocol
│   │   ├── registry.py         # registratie + automatische formaatdetectie
│   │   ├── csv_reading.py      # encoding/BOM/delimiter-afhandeling
│   │   ├── ing_checking.py     # ING betaalrekening
│   │   └── ing_savings.py      # ING spaarrekening
│   ├── services/
│   │   ├── import_service.py
│   │   ├── search_service.py
│   │   ├── label_service.py
│   │   ├── transfer_service.py # detectie interne overboekingen
│   │   ├── overview_service.py
│   │   └── stats_service.py
│   └── web/
│       ├── routes/             # één module per pagina
│       ├── templates/
│       └── static/             # htmx.min.js, chart.umd.min.js, app.css, charts.js
├── migrations/                 # Alembic
├── tests/
│   ├── fixtures/               # SYNTHETISCHE CSV's, nooit echte bankdata
│   ├── test_function_length.py
│   └── ...
├── data/                       # runtime: kasboek.db (in .gitignore)
├── Dockerfile
├── docker-compose.yml
├── pyproject.toml
├── requirements.txt            # directe pakketten, vaste versies
├── requirements.lock           # alle pakketten met hash (scripts/lock_requirements.sh)
├── requirements-dev.txt
├── scripts/lock_requirements.sh
├── SPEC.md
└── CLAUDE.md
```

---

## 3. Importers (uitbreidbaar ontwerp)

### 3.1 Genormaliseerd formaat

Iedere importer zet bankspecifieke regels om naar één gemeenschappelijk, bank-onafhankelijk
formaat:

```python
@dataclass(frozen=True)
class NormalizedTransaction:
    account_number: str            # eigen rekening (IBAN of bv. ING-spaarnummer)
    account_name: str | None       # bv. "Oranje Spaarrekening"
    booking_date: date
    amount_cents: int              # met teken: negatief = af, positief = bij
    currency: str                  # ISO 4217, standaard "EUR"
    counterparty_name: str | None
    counterparty_account: str | None
    description: str | None
    notes: str | None              # "Mededelingen"
    transaction_code: str | None   # bv. ING "Code": GT, BA, IC, OV, ...
    transaction_type: str | None   # bv. ING "Mutatiesoort"
    balance_after_cents: int | None
    bank_tag: str | None           # tag die in de bank-app is gezet
    raw: dict[str, str]            # de originele CSV-regel, ongewijzigd
    is_internal_transfer: bool     # het bestand zelf zegt: geen inkomsten/uitgaven (§3.8)
```

`TRADE_TYPES` (`"Aankoop effecten"`, `"Verkoop effecten"`) in `base.py` zijn de
transactiesoorten van kopen en verkopen van beleggingen; zie §4.4.

### 3.2 Importer-protocol en registry

```python
class Importer(Protocol):
    name: str            # uniek, bv. "ing_checking"
    display_name: str    # voor de UI, bv. "ING betaalrekening"
    institution: str     # bv. "ING"
    account_type: str    # "checking" | "savings" | "credit_card" | "investment" | ...

    def matches(self, header: list[str]) -> bool: ...
    def parse_row(self, row: dict[str, str]) -> NormalizedTransaction | None: ...
    def finish(self, rows: list[NumberedTransaction]
               ) -> tuple[list[NumberedTransaction], list[RowError]]: ...
```

- `parse_row` geeft `None` voor een regel zonder boeking; die telt als **overgeslagen** in
  de preview (geen fout).
- `finish` krijgt alle geparste regels (in bestandsvolgorde) voor werk dat het hele bestand
  nodig heeft, zoals valuta-omrekening (§3.8). Importers die dat niet nodig hebben
  gebruiken `unchanged`.
- Kolommen zonder naam krijgen in `csv_reading.column_names` de naam van de vorige kolom
  plus `" (vervolg)"`.

- `registry.py` bevat een lijst van importers. `detect_importer(header)` geeft de enige
  importer terug waarvan `matches` waar is; bij nul of meerdere treffers volgt een duidelijke
  foutmelding.
- **Een nieuwe bank toevoegen = één nieuw bestand in `importers/` + registratie + fixture +
  tests.** Er hoeft niets te veranderen in services, database of web-laag.
- Importers zijn **puur**: geen database, geen I/O behalve het lezen van de aangeleverde tekst.
- Gedeelde CSV-logica (`csv_reading.py`): UTF-8 met/zonder BOM, terugval op `cp1252`,
  automatische delimiter-detectie (`;` of `,`), aanhalingstekens, lege regels negeren,
  witruimte trimmen.

### 3.3 ING betaalrekening

Header (exact, puntkomma-gescheiden, alle velden tussen dubbele quotes):

```
"Datum";"Naam / Omschrijving";"Rekening";"Tegenrekening";"Code";"Af Bij";"Bedrag (EUR)";"Mutatiesoort";"Mededelingen";"Saldo na mutatie";"Tag"
```

| CSV-kolom            | Veld                   | Opmerking                                           |
|----------------------|------------------------|-----------------------------------------------------|
| Datum                | `booking_date`         | `YYYYMMDD` (bevestigd met echte export)             |
| Naam / Omschrijving  | `counterparty_name`    | ook naar `description`; dubbele spaties samenvoegen |
| Rekening             | `account_number`       | eigen IBAN, normaliseren volgens §3.7               |
| Tegenrekening        | `counterparty_account` | leeg bij pinbetalingen **en** bij overboekingen van/naar de eigen ING-spaarrekening (zie hieronder) |
| Code                 | `transaction_code`     | GT, BA, IC, OV, DV, GM, ...                         |
| Af Bij               | teken van bedrag       | `Af` → negatief, `Bij` → positief; anders: fout     |
| Bedrag (EUR)         | `amount_cents`         | decimale komma, altijd positief in de CSV           |
| Mutatiesoort         | `transaction_type`     | bv. "Betaalautomaat", "Incasso", "Online bankieren" |
| Mededelingen         | `notes`                |                                                     |
| Saldo na mutatie     | `balance_after_cents`  | kan negatief zijn                                   |
| Tag                  | `bank_tag`             | vaak leeg                                           |

Valuta is impliciet `EUR`.

**Overboekingen van/naar de eigen ING-spaarrekening.** Bij deze regels is Tegenrekening leeg
en staat het spaarnummer alleen in Mededelingen. De importer haalt het daaruit en vult het in
als `counterparty_account`:

```
"20251230";"Oranje Spaarrekening";"NL08INGB000XXXXXXX";"";"GT";"Af";"1000,00";"Online bankieren";"Naar Oranje spaarrekening DXXXXXXXX Valutadatum: 30-12-2025";"6059,42";""
```

Patroon (hoofdletterongevoelig): `(Naar|Van) <naam> spaarrekening <nummer>`, waarbij
`<nummer>` een letter is gevolgd door cijfers (eventueel met spatie of streepje). De variant
`Van ...` voor opnames is nog niet met een echte export bevestigd.

Voorbeeld van een pinbetaling (echte export, geanonimiseerd):

```
"20251231";"Pin  Utrecht Twijn UTRECHT NLD";"NL08INGB000XXXXXXX";"";"BA";"Af";"51,48";"Betaalautomaat";"Pasvolgnr: 901 31-12-2025 11:35 Transactie: P00886 Term: VY6LR9 Apple Pay Valutadatum: 31-12-2025";"6039,37";""
```

Mededelingen bevat hier gestructureerde gegevens (transactietijd, valutadatum, betaalwijze).
Die blijven voorlopig volledig in `notes` staan; ze uitsplitsen kan later.

### 3.4 ING spaarrekening

```
"Datum";"Omschrijving";"Rekening";"Rekening naam";"Tegenrekening";"Af Bij";"Bedrag";"Valuta";"Mutatiesoort";"Mededelingen";"Saldo na mutatie"
```

| CSV-kolom        | Veld                   | Opmerking                                         |
|------------------|------------------------|---------------------------------------------------|
| Datum            | `booking_date`         | `YYYY-MM-DD` (bevestigd; anders dan de betaalrekening!) |
| Omschrijving     | `description`          | dubbele spaties samenvoegen                       |
| Rekening         | `account_number`       | **géén IBAN**: ING-spaarnummer zoals `D 123-4567`; normaliseren volgens §3.7 |
| Rekening naam    | `account_name`         | bv. "Oranje Spaarrekening"                        |
| Tegenrekening    | `counterparty_account` | bij inleg/opname de eigen betaalrekening (IBAN)   |
| Af Bij           | teken van bedrag       |                                                   |
| Bedrag           | `amount_cents`         |                                                   |
| Valuta           | `currency`             |                                                   |
| Mutatiesoort     | `transaction_type`     | o.a. `Inleg`, `Opname`, `Rente`                   |
| Mededelingen     | `notes`                | vaak leeg → `None`                                |
| Saldo na mutatie | `balance_after_cents`  |                                                   |

Voorbeeld (echte export, geanonimiseerd):

```
"2025-12-30";"Overboeking van betaalrekening NL08INGB000XXXXXXX";"D XXX-XXXX";"Oranje Spaarrekening";"NL08INGB000XXXXXXX";"Bij";"1000,00";"EUR";"Inleg";"";"74000,00"
```

`Rente` heeft geen eigen tegenrekening en is echte inkomsten, geen interne overboeking.

### 3.5 Bedragen parsen (`app/money.py`)

- Accepteer `"23,45"`, `"1234,56"`, `"1.234,56"`, `"-12,00"`, `"0,5"`.
- Parse via `Decimal`, controleer max. 2 decimalen, zet om naar `int` centen.
- Ongeldige invoer → `ValueError` met de originele waarde in de melding.
- Weergave in de UI: Nederlandse notatie, `€ 1.234,56` / `-€ 23,45`.

### 3.6 Foutafhandeling bij import

- Een regel die niet geparset kan worden breekt de import niet af: hij wordt gerapporteerd
  met regelnummer en reden.
- De import is **atomair**: alles wat de gebruiker bevestigt komt in één databasetransactie.
- Foutmeldingen die de gebruiker ziet zijn in het Nederlands.
- Tussen preview en bevestigen wordt het geüploade bestand alleen in het geheugen bewaard
  (maximaal 30 minuten), nooit op schijf.

### 3.7 Normalisatie

- **Rekeningnummers** (eigen rekening én tegenrekening): alleen letters en cijfers bewaren,
  in hoofdletters. `NL08 INGB 0001 2345 67` → `NL08INGB0001234567`, `D 123-4567` → `D1234567`.
  Zo zijn het spaarnummer uit de spaar-export en het nummer uit Mededelingen gelijk.
- **Tekstvelden** (naam, omschrijving, mededelingen): witruimte aan begin/eind weg, reeksen
  spaties samenvoegen tot één spatie; leeg → `None`. Het origineel blijft in `raw_data`.
- **Datums**: iedere importer kent zijn eigen formaat; de gedeelde parser accepteert
  `YYYYMMDD`, `YYYY-MM-DD` en `DD-MM-YYYY`.

### 3.8 DEGIRO rekeningoverzicht

```
Datum,Tijd,Valutadatum,Product,ISIN,Omschrijving,FX,Mutatie,,Saldo,,Order Id
```

Of in het Engels (taal van de website): `Date,Time,Value date,Product,ISIN,Description,FX,
Change,,Balance,,Order Id`; de importer leest dan met de Nederlandse namen. Omschrijvingen
volgen de taal van de rekening; beide talen worden herkend (bijv. `Buy`/`Sell`,
`Deposit`/`Withdrawal`, `Dividend Tax`, `FX Credit/Debit`, `fees`/`costs`).

`Mutatie` en `Saldo` bevatten de valuta; het bedrag staat in de naamloze kolom erna.
Herkenning op de eerste elf kolommen (`Order Id` mag variëren). Eén rekening per bestand:
`account_number = "DEGIRO"`, instelling DEGIRO, soort `investment`.

| Omschrijving bevat                    | `transaction_type`     | Intern |
|---------------------------------------|------------------------|--------|
| begint met `Koop ` / `Verkoop `       | `Aankoop effecten` / `Verkoop effecten` | ja |
| `Valuta Creditering/Debitering`       | `Valutawissel`         | ja     |
| `Terugstorting` / `storting`          | `Opname` / `Storting`  | ja     |
| `Dividendbelasting` / `Dividend`      | idem                   | nee    |
| `Interest` / `rente`                  | `Rente`                | nee    |
| `kosten`                              | `Kosten`               | nee    |
| overig                                | `Overig`               | nee    |

- **Overgeslagen**: regels zonder bedrag (zoals "Overboeking naar uw geldrekening bij
  flatexDEGIRO Bank"), bedragen van 0,00 en "Cash Sweep Transfer".
- Tegenpartij is het product (anders "DEGIRO"); de ISIN staat in `notes`, nooit in
  `counterparty_account`.
- `balance_after_cents` alleen bij euroregels (het euro-saldo is het geld op de rekening).
- **Valuta** (`degiro_currency.py`): DEGIRO wisselt vreemde valuta later om met een paar
  regels op hetzelfde moment (vreemde valuta met de koers in `FX`, plus euro). Alle regels in
  die valuta sinds de vorige wissel worden omgerekend met euro / vreemd bedrag van de wissel;
  komen ze precies uit op het gewisselde bedrag, dan gaat het afrondingsverschil naar het
  grootste bedrag. De vreemde wisselregel wordt het tegengestelde van de euroregel.
  `notes` bewaart het oorspronkelijke bedrag en de koers. Regels zonder latere wissel worden
  een regelfout ("nog niet omgerekend"); ze komen mee met een latere export.

### 3.9 DEGIRO portefeuille

`Product,Symbool/ISIN,Aantal,Slotkoers,Lokale waarde,,Waarde in EUR` (Engels:
`Product,Symbol/ISIN,Quantity,Closing,Local value,,Value in EUR`). Alleen de som van
`Waarde in EUR` wordt gebruikt: regels met symbool/ISIN zijn posities, zonder is geld.
Wordt een waardering (§4.4) op een datum die de gebruiker kiest.

---

## 4. Datamodel (SQLite)

Alle tabellen krijgen `created_at` (UTC). Foreign keys aan, `ON DELETE` expliciet gekozen.

```sql
accounts (
  id               INTEGER PRIMARY KEY,
  institution      TEXT NOT NULL,              -- "ING"
  account_number   TEXT NOT NULL,              -- genormaliseerd
  name             TEXT,                       -- door gebruiker aanpasbaar
  account_type     TEXT NOT NULL,              -- checking | savings | ...
  currency         TEXT NOT NULL DEFAULT 'EUR',
  is_own           INTEGER NOT NULL DEFAULT 1,
  is_manual        INTEGER NOT NULL DEFAULT 0, -- door gebruiker toegevoegd, zonder import
  UNIQUE (institution, account_number)
)

import_batches (
  id               INTEGER PRIMARY KEY,
  filename         TEXT NOT NULL,
  file_sha256      TEXT NOT NULL UNIQUE,       -- zelfde bestand twee keer = geweigerd
  importer_name    TEXT NOT NULL,
  rows_total       INTEGER NOT NULL,
  rows_imported    INTEGER NOT NULL,
  rows_duplicate   INTEGER NOT NULL,
  rows_failed      INTEGER NOT NULL,
  imported_at      TEXT NOT NULL
)

transactions (
  id                    INTEGER PRIMARY KEY,
  account_id            INTEGER NOT NULL REFERENCES accounts(id) ON DELETE RESTRICT,
  import_batch_id       INTEGER REFERENCES import_batches(id) ON DELETE CASCADE,  -- leeg bij handmatige boeking
  booking_date          TEXT NOT NULL,          -- ISO 'YYYY-MM-DD'
  amount_cents          INTEGER NOT NULL,       -- met teken
  currency              TEXT NOT NULL,
  counterparty_name     TEXT,
  counterparty_account  TEXT,
  description           TEXT,
  notes                 TEXT,
  transaction_code      TEXT,
  transaction_type      TEXT,
  balance_after_cents   INTEGER,
  bank_tag              TEXT,
  is_internal_transfer  INTEGER NOT NULL DEFAULT 0,
  is_internal_transfer_manual INTEGER NOT NULL DEFAULT 0,  -- door gebruiker gezet: detectie blijft eraf
  fingerprint           TEXT NOT NULL,
  raw_data              TEXT NOT NULL,          -- JSON van de originele CSV-regel ('{}' als die er niet is)
  origin                TEXT NOT NULL DEFAULT 'import'
                        CHECK (origin IN ('import','mirror','manual')),  -- herkomst, zie §4.3
  mirror_of_id          INTEGER REFERENCES transactions(id) ON DELETE CASCADE,  -- origineel van een spiegelboeking
  label_id              INTEGER REFERENCES labels(id) ON DELETE SET NULL,  -- het ene label (§5.2)
  label_source          TEXT,             -- 'manual' | 'bulk' | 'rule'
  UNIQUE (account_id, fingerprint)
)
-- indexen: (account_id, booking_date), (booking_date), (counterparty_account), (amount_cents), (mirror_of_id)

labels (
  id           INTEGER PRIMARY KEY,
  name         TEXT NOT NULL UNIQUE COLLATE NOCASE,
  color        TEXT NOT NULL DEFAULT '#888888',
  parent_id    INTEGER REFERENCES labels(id) ON DELETE SET NULL,  -- hoofdlabel (max. twee niveaus)
  description  TEXT,
  kind         TEXT NOT NULL DEFAULT 'label'   -- 'label' | 'tag'; namen uniek over beide
)

transaction_labels (                -- alleen tags (model TransactionTag)
  transaction_id  INTEGER NOT NULL REFERENCES transactions(id) ON DELETE CASCADE,
  label_id        INTEGER NOT NULL REFERENCES labels(id) ON DELETE CASCADE,  -- een tag
  source          TEXT NOT NULL,     -- 'manual' | 'bulk' | 'rule'
  created_at      TEXT NOT NULL,
  PRIMARY KEY (transaction_id, label_id)
)
-- index: (label_id, transaction_id)

label_rules (                      -- fase 2: automatisch labelen
  id           INTEGER PRIMARY KEY,
  label_id     INTEGER NOT NULL REFERENCES labels(id) ON DELETE CASCADE,  -- label of tag
  filter_json  TEXT NOT NULL,       -- geserialiseerde TransactionFilter
  is_active    INTEGER NOT NULL DEFAULT 1
)
```

### 4.1 Deduplicatie

Overlappende exports (bv. januari–maart en februari–april) mogen geen dubbele transacties
opleveren.

- `fingerprint` = SHA-256 over de genormaliseerde velden: `account_number`, `booking_date`,
  `amount_cents`, `currency`, `counterparty_name`, `description`, `notes`,
  `balance_after_cents`, plus een **volgnummer** voor exact identieke regels binnen één
  bestand (twee keer € 2,50 koffie op dezelfde dag zijn twee echte transacties).
- **Niet** in de fingerprint: `bank_tag` (kan in de bank-app later veranderen) en
  `counterparty_account` (wordt bij ING soms afgeleid uit Mededelingen; als die afleiding
  verbetert, mogen bestaande transacties niet opnieuw als "nieuw" binnenkomen).
- `balance_after_cents` maakt identieke regels bij ING al uniek; het volgnummer is de
  vangrail voor banken zonder saldo-kolom.
- Invoegen met `INSERT ... ON CONFLICT DO NOTHING`; tel nieuw vs. duplicaat.

### 4.2 Interne overboekingen

Geld van betaalrekening naar eigen spaarrekening is **geen** uitgave of inkomen.

- `transfer_service` markeert transacties als `is_internal_transfer` wanneer de
  (genormaliseerde) tegenrekening een eigen rekening (`accounts.is_own = 1`) is.
  - Spaarkant ING: Tegenrekening is de eigen betaalrekening → direct herkend.
  - Betaalkant ING: Tegenrekening is leeg; de importer haalt het spaarnummer uit
    Mededelingen (§3.3), daarna geldt dezelfde regel.
- Draai de detectie opnieuw na elke import en na het verwijderen van een import. Volgorde
  maakt niet uit: wordt de spaarrekening pas later geïmporteerd, dan worden oudere
  overboekingen op de betaalrekening alsnog gemarkeerd.
- Eigen rekeningen waarvan geen bestand te importeren is (bijv. sparen/deposito bij
  Nationale-Nederlanden, alleen PDF) voegt de gebruiker handmatig toe op de
  rekeningenpagina (`is_manual = 1`). Instelling volgt uit de bankcode van de IBAN
  (`app/iban.py`), anders "Onbekend". Na toevoegen of verwijderen draait de detectie
  opnieuw, dus ook historische overboekingen worden (weer) intern.
- Handmatige rekeningen blijven bestaan als een import wordt teruggedraaid; alleen
  **geïmporteerde** rekeningen zonder transacties worden dan opgeruimd.
- De rekeningenpagina toont **mogelijke eigen rekeningen**: tegenrekeningen die nog geen
  eigen rekening zijn, gesorteerd op aantal transacties, doorzoekbaar, met één klik als
  eigen rekening te markeren.
- De gebruiker kan de markering handmatig aan- en uitzetten; dan wordt
  `is_internal_transfer_manual` gezet en slaat de automatische detectie die transactie over.
- Later, voor banken die het eigen rekeningnummer nergens vermelden: koppelen aan de
  tegenboeking (zelfde bedrag met tegengesteld teken op een andere eigen rekening,
  zelfde of aangrenzende dag). Voor ING niet nodig.

### 4.3 Rekeningen zonder import: spiegelboekingen en rente

Een handmatige rekening (§4.2) krijgt zijn boekingen en saldo uit twee bronnen:

- **Spiegelboekingen** (`origin = 'mirror'`): elke interne overboeking van een
  geïmporteerde rekening naar of van de handmatige rekening krijgt op die rekening een
  boeking met tegengesteld bedrag, `mirror_of_id` = het origineel, dezelfde
  `import_batch_id` (terugdraaien van de import ruimt hem op) en
  `fingerprint = 'mirror:<id>'`. Spiegels zijn afgeleid: `mirror_service.sync_manual_accounts`
  voegt ontbrekende toe en verwijdert spiegels waarvan het origineel niet meer intern is of
  niet meer naar die rekening gaat. Het draait aan het eind van iedere detectie (§4.2), bij
  het handmatig omzetten van de markering, en één keer bij het starten van de app (zodat
  een bijgewerkte database meteen klopt). Een spiegel is altijd intern; de markering wordt
  bij het origineel gewijzigd.
- **Handmatige boekingen** (`origin = 'manual'`, zonder import): bijvoorbeeld rente,
  ingevoerd op de pagina van de rekening (`/rekeningen/{id}`). Een handmatige boeking telt
  als inkomsten (negatief bedrag: uitgaven), tenzij de gebruiker hem als interne overboeking
  markeert. Alleen handmatige boekingen zijn daar te verwijderen.
- Na iedere wijziging wordt `balance_after_cents` van alle boekingen van handmatige
  rekeningen herberekend als lopende som (volgorde: datum, dan id). Zo telt de rekening mee
  in saldo en vermogen vanaf de eerste boeking.
- Verwijderen van een handmatige rekening verwijdert ook zijn spiegels en handmatige
  boekingen.
- Geld dat al op de rekening stond vóór de oudste import ontbreekt in het berekende saldo.

### 4.4 Beleggingsrekeningen: waarderingen

- `accounts.alias_number`: een ander nummer van een geïmporteerde rekening (bijv. het
  flatex-IBAN waarnaar de gebruiker stort). Overboekingen daarheen zijn intern (§4.2);
  suggesties slaan het over.
- `transactions.is_internal_by_import`: de importer zei "intern" (§3.8). De detectie is
  `tegenrekening ∈ eigen nummers OF is_internal_by_import`.
- `account_valuations` (`account_id`, `valuation_date` uniek per rekening,
  `positions_value_cents` = waarde van de posities **zonder** geld, `reported_cash_cents`,
  `source` `portfolio`|`manual`). Alleen voor geïmporteerde beleggingsrekeningen, op
  `/rekeningen/{id}/waarde`: uit een portefeuille-export (§3.9) of als totale waarde met de
  hand (posities = totaal − geldsaldo op die datum).
- Waarde van de posities op dag D (`services/positions.py`): laatste waardering ≤ D plus
  netto aankopen (`TRADE_TYPES`, −bedrag) daarna t/m D. Zonder eerdere waardering: netto
  aankopen tot en met D (aankoopprijs, minimaal 0). Geen waarderingen en geen aankopen:
  onbekend.
- Saldo van een beleggingsrekening = geldsaldo + posities, op de rekeningenpagina, het
  dashboard en in vermogen en vermogensverloop.
- Een rekening met waarderingen blijft bestaan als zijn import wordt teruggedraaid.

---

## 5. Zoeken en labelen

### 5.1 TransactionFilter

Eén dataclass beschrijft een zoekopdracht en wordt overal hergebruikt (lijst, bulk-label,
export, statistiek, label-regels):

| Filter              | Betekenis                                                         |
|---------------------|-------------------------------------------------------------------|
| `text`              | hoofdletterongevoelig in naam, omschrijving, mededelingen, tegenrekening |
| `date_from/date_to` | inclusief                                                         |
| `amount_min/max`    | op absolute waarde, in centen                                     |
| `direction`         | `in` / `out` / beide                                              |
| `account_ids`       | één of meer rekeningen                                            |
| `labels_any`        | heeft één van deze labels; een hoofdlabel omvat zijn sublabels (URL: `label`) |
| `labels_none`       | heeft geen van deze labels (of sublabels ervan); zonder label telt mee (URL: `niet_label`) |
| `unlabeled`         | heeft geen label (URL: `zonder_label`)                            |
| `tags_any`          | heeft minstens één van deze tags (URL: `tag`)                      |
| `tags_all`          | heeft al deze tags (URL: `tag` + `tagmodus=alle`)                 |
| `tags_none`         | heeft geen van deze tags (URL: `niet_tag`)                        |
| `transaction_types` | Mutatiesoort / code                                               |
| `include_transfers` | interne overboekingen meenemen (standaard: ja in lijst, nee in statistiek) |
| `counterparty`      | exact deze naam van de tegenpartij (URL: `tegenpartij`)           |
| `counterparty_account` | exact dit (genormaliseerde) tegenrekeningnummer (URL: `tegenrekening`) |
| `weekdays`          | ISO-weekdagen 1 (ma) t/m 7 (zo) (URL: `weekdag`)                  |

`db/queries.py` vertaalt een `TransactionFilter` naar een SQLAlchemy `WHERE`-clausule.
Eén functie per filteronderdeel (houdt functies onder 20 regels).

Zoeken gebeurt met `LIKE` (ruim voldoende voor tienduizenden regels). FTS5 is een
mogelijke latere optimalisatie, niet nu.

Zoektekst: ieder woord moet ergens voorkomen (naam, omschrijving, mededelingen of
tegenrekening), in willekeurige volgorde. Een woord dat op een bedrag lijkt (`51,48`) vindt
ook transacties met precies dat bedrag. `%` en `_` worden letterlijk gezocht.

### 5.2 Labels en tags

Eén eenduidig systeem, zodat niets dubbel telt:

- **Label**: de categorie van een transactie. Iedere transactie heeft **hooguit één label**
  (`transactions.label_id`). Labels hebben **twee niveaus**: hoofdlabel en sublabel
  (bijv. "Vaste lasten / Hypotheek"). Een transactie kan ook alleen een hoofdlabel hebben.
  Een hoofdlabel omvat zijn sublabels: filteren en totalen van "Vaste lasten" tellen de
  sublabels mee. Een sublabel valt onder een hoofdlabel (geen derde niveau); een label met
  sublabels kan zelf geen sublabel worden.
- **Tag**: een vrije markering, bijv. "Vakantie 2026". Een transactie kan **zoveel tags**
  hebben als nodig; tagtotalen kunnen overlappen. Tags hebben geen niveaus.
- Labels en tags staan in dezelfde tabel (`labels.kind`); een naam is uniek over beide.
- CRUD: naam, kleur, hoofdlabel (alleen labels), omschrijving. **Samenvoegen** kan alleen
  binnen dezelfde soort; sublabels verhuizen mee (alleen naar een hoofdlabel).
  **Verwijderen**: de transacties verliezen het label of de tag; sublabels worden
  hoofdlabels.
- Per transactie (HTMX): label geven of vervangen, label weghalen, tags toevoegen en
  verwijderen.
- **Opnieuw beginnen** (Beheer): verwijdert in één keer alle labels, tags en labelregels;
  transacties, rekeningen en imports blijven. Vereist een aangevinkte bevestiging.
- Migratie 0006 zette bestaande labels om: iedere transactie hield één label (een sublabel
  vóór een hoofdlabel, daarna de oudste koppeling) en diepere niveaus schoven op tot twee.

### 5.3 Bulk-labelen (kernfunctie)

1. Gebruiker zoekt met filters → resultaatlijst (gepagineerd, 50 per pagina) met het
   **totaal aantal treffers, de inkomsten, uitgaven en het netto bedrag**. Interne
   overboekingen tellen mee in het aantal, maar niet in inkomsten en uitgaven (§6.1).
2. Toepassen op **alle N resultaten** (alle pagina's) of op de **aangevinkte regels**.
3. Acties: **label geven** (bestaand of nieuw; vervangt het huidige label), **label
   weghalen**, **tags toevoegen** en **tags verwijderen** (meerdere tags gescheiden door een
   komma).
4. Bevestigingsscherm toont N, het label of de tags, en hoeveel transacties nu een ander
   label hebben (dat wordt vervangen) of de tag al hebben.
5. Uitvoering met exact dezelfde `TransactionFilter` in SQL (`UPDATE ... WHERE` voor het
   label, `INSERT ... SELECT` zonder dubbelen voor tags).
6. `source = 'bulk'` en het tijdstip worden vastgelegd, zodat een bulkactie traceerbaar is.

Na het geven van een label met filter `zonder_label` toont de lijst dezelfde zoekopdracht met
het nieuwe label in plaats van `zonder_label`, zodat er direct tags bij kunnen.

### 5.4 Label-regels (fase 6)

Een zoekopdracht opslaan als regel: "alles wat matcht krijgt label X" of "... krijgt tag Y".
Bron wordt `rule`.

- Maken: bij label geven of tags toevoegen (alle resultaten) staat op de bevestigingspagina
  "Ook als regel opslaan" (bij meerdere tags één regel per tag). De regel bewaart de hele
  zoekopdracht, inclusief periode.
- Opslag: `label_rules.filter_json` = de `TransactionFilter` als canonieke JSON
  (`app/db/filter_json.py`: alleen afwijkingen van de standaard, lijsten gesorteerd,
  onbekende sleutels worden genegeerd; het oude `labels_all` wordt gelezen als
  `labels_any`). Een regel zonder zoekcriteria, een selectie van aangevinkte transacties en
  een dubbele regel (zelfde label + zoekopdracht) worden geweigerd.
- Toepassen: actieve regels draaien na iedere import op de transacties **van die import**
  (na de detectie van interne overboekingen), in volgorde van aanmaken. Op de pagina
  Labelregels (`/regels`) kan één regel of alle actieve regels op **alle** transacties worden
  toegepast. Een labelregel geeft alleen een label aan transacties **zonder label** (de
  oudste passende regel wint, een handmatig label blijft); een tagregel voegt de tag toe.
  Regels halen nooit iets weg; wat een regel gaf blijft staan als de regel wordt verwijderd.
- Regels volgen hun label: samenvoegen verplaatst ze naar het doellabel, een label
  verwijderen verwijdert zijn regels.
- De pagina toont per regel het label of de tag, de zoekopdracht in woorden, het huidige
  aantal treffers (link naar Transacties), actief/uit, nu toepassen en verwijderen. Na een
  import meldt de importpagina hoeveel labels en tags de regels gaven.


---

## 6. Financieel overzicht en statistiek

### 6.1 Definities (financieel correct)

Tenzij anders vermeld: **interne overboekingen tellen niet mee.**

| Begrip         | Definitie                                                         |
|----------------|-------------------------------------------------------------------|
| Inkomsten      | som van positieve bedragen                                        |
| Uitgaven       | som van negatieve bedragen (weergegeven als positief getal)       |
| Netto resultaat| inkomsten − uitgaven                                              |
| Spaarquote     | netto resultaat / inkomsten (alleen als inkomsten > 0)            |
| Saldo rekening | `balance_after_cents` van de laatste transactie per rekening (bij handmatige rekeningen de lopende som, §4.3); bij beleggingsrekeningen plus de waarde van de posities (§4.4) |
| Vermogen       | som van de saldi van alle eigen rekeningen                        |
| Labeltotaal    | **netto** som per label (een terugbetaling verlaagt de uitgaven van dat label); een hoofdlabel telt zijn sublabels mee |

Een transactie heeft één label, dus labeltotalen per hoofdlabel overlappen niet en zijn
optelbaar. Alleen **tags** kunnen overlappen (een transactie kan meerdere tags hebben); de UI
vermeldt dat bij tagtotalen. Transacties zonder label verschijnen als **"Zonder label"**.

### 6.2 Dashboard (financieel overzicht)

- Periodekeuze: deze maand, vorige maand, dit jaar, vorig jaar, laatste 12 maanden, eigen
  bereik.
- Kerncijfers (stat-tegels): inkomsten, uitgaven, netto, spaarquote, huidig vermogen, met
  vergelijking t.o.v. vorige periode.
- Saldo per rekening + datum van de laatste import per rekening.
- Grafiek: inkomsten vs. uitgaven per maand (gegroepeerde staafgrafiek) met netto als lijn.
- Grafiek: vermogensverloop over tijd (lijn, per rekening en totaal).
- Top 10 uitgavenlabels en top 10 tegenpartijen in de periode.
- Teller "N transacties zonder label" met link naar de gefilterde lijst.

Uitwerking (fase 4):
- Standaardperiode: laatste 12 maanden (huidige maand plus de 11 ervoor). "Deze maand" en
  "dit jaar" lopen tot en met vandaag.
- Vorige periode: presets schuiven hele maanden terug (deze maand t/m de 3e ↔ vorige maand
  t/m de 3e; vorig jaar ↔ het jaar daarvoor); een eigen bereik schuift zijn eigen aantal
  dagen terug. Ongeldig eigen bereik → melding + standaardperiode.
- Spaarquote = netto / inkomsten × 100, één decimaal; verschil in procentpunten.
- Vermogen = som van de bekende saldi op de einddatum (of vandaag). Een rekening telt mee
  vanaf haar eerste geïmporteerde transactie; rekeningen zonder bekend saldo (bijv.
  handmatig toegevoegd) worden genoemd en tellen niet mee.
- Vermogensverloop: saldo aan het eind van iedere maand (laatste maand: einde periode),
  maanden zonder transacties houden het vorige saldo. Meer dan 7 rekeningen → de kleinste
  worden samengevoegd tot "Overige rekeningen" (de palet heeft 7 kleuren).
- Top 10 labels (per hoofdlabel, inclusief sublabels) en tegenpartijen: **netto** uitgaven
  (som < 0), interne overboekingen niet meegeteld.
- Grafiekkleuren: vaste, op kleurenblindheid gevalideerde reeks (`--series-1..7` in
  `app.css`, eigen waarden voor donker thema). Inkomsten = reeks 1 (blauw), uitgaven =
  reeks 2 (oranje), netto/totaal = tekstkleur. Geen rood/groen-paar in grafieken.
- Iedere grafiek heeft een uitklapbare tabel met dezelfde cijfers; een klik op een maand
  opent de transactielijst van die maand.

### 6.3 Statistiekenpagina

Alle statistieken accepteren dezelfde `TransactionFilter` + periode, zodat je bv. statistiek
kunt doen op "alles met label Boodschappen op de betaalrekening in 2025".

- **Per label per maand**: tabel (labels × maanden) en gestapelde staafgrafiek.
- **Verdeling**: uitgaven per label (horizontale staaf).
- **Trend van één label**: maandbedragen + 3-maands voortschrijdend gemiddelde.
- **Jaarvergelijking**: dezelfde maand over meerdere jaren.
- **Per tegenpartij**: totaal, aantal, gemiddeld bedrag, eerste/laatste datum.
- **Terugkerende posten**: tegenpartijen met ≥ 3 maanden een vergelijkbaar bedrag
  (abonnementen, vaste lasten).
- **Per weekdag** en **verdeling van bedragen** (histogram) voor uitgaven.
- Iedere grafiek heeft een tabelweergave ernaast/eronder en is klikbaar door naar de
  onderliggende transactielijst.

Uitwerking (fase 5), pagina `/statistieken` met tabbladen (`weergave`):
- Filter: periode (zoals het dashboard), keuze **uitgaven/inkomsten** (`maatstaf`), zoeken,
  labels, rekeningen. Overige filters uit de transactielijst (link "Statistieken van deze
  zoekopdracht") reizen verborgen mee; van/tot zonder `periode` worden een eigen periode.
  Iedere grafiek linkt door naar `/transacties` met hetzelfde filter plus het aangeklikte deel.
- **Netto per groep, bruto voor de selectie:** per label en per tegenpartij is een bedrag
  netto (terugbetaling verlaagt de uitgaven); alleen groepen met een positief resultaat worden
  getoond. Totalen van de hele selectie (trend, jaarvergelijking, "alle transacties",
  noemer van het aandeel) en de groep "Zonder label" tellen alleen geld in de gekozen
  richting, zoals het dashboard. Filtert de gebruiker op label, dan is ook het totaal netto.
- Labels per maand: gestapelde staven; meer dan 7 labels → de kleinste samen als "Overige
  labels". Kleuren uit de gevalideerde reeks in volgorde van grootte (labelkleuren uit de
  database staan standaard allemaal op grijs en zijn niet op onderscheidbaarheid getoetst);
  "Zonder label" is altijd neutraal grijs.
- Labels per maand en verdeling groeperen per **hoofdlabel**. Filtert de zoekopdracht op
  precies één hoofdlabel met sublabels, dan per **sublabel**; transacties met alleen het
  hoofdlabel heten dan "X (overig)". Ieder hoofdlabel met sublabels heeft een link "per
  sublabel".
- Verdeling: alleen liggende staven (geen taart), grafiek toont de 15 grootste, tabel alles,
  met aandeel in procenten.
- Trend: van de gefilterde transacties (kies een label in het filter voor één label).
- Jaarvergelijking: los van de gekozen periode, de 7 recentste jaren; maanden buiten de
  periode met gegevens zijn leeg (niet € 0).
- Tegenpartijen: de 100 grootste, met aantal, gemiddeld bedrag, eerste/laatste datum.
- Terugkerende posten: per maand opgeteld per tegenpartij; terugkerend als minstens 3
  maanden én minstens de helft van de maanden waarin de tegenpartij voorkomt binnen 10%
  (minimaal € 1) van het mediane maandbedrag liggen. "Loopt nog" = ook in de laatste of
  voorlaatste maand van de periode.
- Weekdag en bedragen: losse transacties in de gekozen richting (bruto). Bedragklassen
  € 0–5–10–25–50–100–250–500–1.000–2.500–meer, ondergrens inclusief.

### 6.4 Implementatie

- Aggregaties gebeuren in SQL (`GROUP BY strftime('%Y-%m', booking_date)`), niet in Python-loops.
- Services leveren eenvoudige dataclasses/dicts; de web-laag zet die om naar Chart.js-JSON.
- Eén gedeelde `charts.js` die iedere `<canvas data-chart="id">` tekent uit een generiek
  JSON-formaat (`app/web/charts.py`: labels, datasets met kleur-token, links, layout
  grouped/stacked/horizontal/histogram). Licht en donker thema via CSS-tokens.

---

## 7. Webinterface

UI-taal: **Nederlands**. Datums `DD-MM-YYYY`, bedragen `€ 1.234,56`, uitgaven rood, inkomsten groen.

| Pagina        | Inhoud                                                                 |
|---------------|------------------------------------------------------------------------|
| Dashboard     | §6.2                                                                   |
| Transacties   | filters, resultaatlijst, totalen, per-regel labels, bulk-labelen, CSV-export van alle resultaten (`;`, `DD-MM-YYYY`, bedrag `-1234,56`, UTF-8 met BOM; kolommen o.a. label ("Hoofdlabel / Sublabel"), tags, interne overboeking, herkomst) |
| Tegenrekeningen | `/transacties/tegenrekeningen`: alle tegenrekeningnummers met naam, aantal, inkomsten, uitgaven en laatste datum; aantal zonder label; zoeken, sorteren en filter "alleen met transacties zonder label" (de links openen dan alleen die transacties); eigen rekeningen gemarkeerd; een klik opent Transacties met filter `tegenrekening` (daar bulk-labelen). Onder "Meer filters" een veld Tegenrekening met suggesties (de 500 meest gebruikte) en een link naar deze lijst |
| Transactie    | detail incl. originele CSV-regel, label en tags, interne-overboeking-schakelaar; tegenrekening linkt naar het filter |
| Importeren    | upload → **preview** (gedetecteerd formaat, rekening, #nieuw, #duplicaat, #overgeslagen, #fout met redenen) → bevestigen; importgeschiedenis met mogelijkheid een batch terug te draaien |
| Labels        | labelboom (hoofdlabels met sublabels, totalen inclusief sublabels) en tags, met aantallen en totalen; CRUD, hernoemen, samenvoegen; link naar Labelregels (§5.4) |
| Statistieken  | §6.3                                                                   |
| Rekeningen    | lijst met saldo, naam en soort aanpassen, eigen rekening zonder import toevoegen/verwijderen, mogelijke eigen rekeningen (§4.2), ander nummer bij geïmporteerde rekeningen (§4.4); per handmatige rekening een pagina met boekingen en rente (§4.3); per geïmporteerde beleggingsrekening een waardepagina (§4.4) |
| Beheer        | database-backup downloaden (consistente kopie via SQLite online backup, `kasboek-backup-YYYY-MM-DD-HHMM.db`), uitleg terugzetten, inhoud en grootte van de database; opnieuw beginnen met labelen (alle labels, tags en regels verwijderen, §5.2) |

Responsief, werkt zonder JavaScript-framework; HTMX alleen voor gedeeltelijke updates.

---

## 8. Docker en configuratie

- `Dockerfile`: `python:3.12-slim`, niet-root gebruiker, dependencies vóór de broncode
  kopiëren (layer-caching), `HEALTHCHECK` op `/health`.
- Dependencies: `requirements.txt` noemt de directe pakketten met vaste versie;
  `requirements.lock` (gemaakt door `scripts/lock_requirements.sh`, met uv in de
  Python-image) bevat álle pakketten van het image met versie en SHA-256-hash. Het image
  installeert alleen de lockfile, met `--require-hashes`. Zo draait wat de
  kwetsbaarhedencontrole van Notities leest.
- Bij het starten: `alembic upgrade head`, daarna `uvicorn`.
- `docker-compose.yml`:
  - poort instelbaar via `.env` (voorbeeld in `.env.example`): `KASBOEK_PORT` (standaard
    `8765`) en `KASBOEK_BIND_ADDRESS` (standaard `127.0.0.1`, alleen lokaal; `0.0.0.0` voor
    het thuisnetwerk) en `KASBOEK_ALLOWED_HOSTS` (extra hostnamen, zie §8.1). In de
    container luistert de app altijd op poort 8000;
  - volume `./data:/data`;
  - `KASBOEK_DB_PATH=/data/kasboek.db`.
- Configuratie via environment-variabelen (`app/config.py`): DB-pad, max. uploadgrootte
  (standaard 10 MB), log-niveau, toegestane hostnamen.

### 8.1 Beveiliging en privacy

- Single-user applicatie, standaard alleen op localhost.
- Zonder inlog vertrouwt Kasboek iedere browser die erbij kan. `app/web/security.py`
  voorkomt dat andere websites die browser misbruiken:
  - **Host-controle** (DNS rebinding): Starlette `TrustedHostMiddleware`; alleen
    `127.0.0.1`, `localhost` (altijd, ook voor de healthcheck) en de namen uit
    `KASBOEK_ALLOWED_HOSTS` (kommagescheiden). Andere namen: 400.
  - **Origin-controle** (CSRF): POST, PUT, PATCH en DELETE alleen als `Origin` gelijk is aan
    de `Host` (naam en poort). Ontbreekt `Origin` of is die `null`, dan beslist
    `Sec-Fetch-Site` (alleen `same-origin` of `none`). Zonder beide: 403.
  - **Uploadgrootte**: een `Content-Length` boven de limiet plus 1 MB wordt vooraf geweigerd
    (413), zodat de body niet eerst wordt ontvangen.
  - **Headers** op ieder antwoord: `Content-Security-Policy: default-src 'self';
    style-src 'self' 'unsafe-inline'; object-src 'none'; frame-ancestors 'none';
    base-uri 'none'; form-action 'self'`, `X-Frame-Options: DENY`,
    `X-Content-Type-Options: nosniff`, `Referrer-Policy: same-origin` (niet `no-referrer`:
    dan stuurt Chromium `Origin: null` bij formulieren).
  - Geen inline JavaScript in templates (de CSP blokkeert het): gedrag via `data-`attributen
    in `static/app.js` (`data-confirm`, `data-sets-period`, `data-history-back`). Een test
    bewaakt dat templates geen `on...=`-attributen hebben.
- Geen CDN's, geen telemetrie, geen externe requests.
- Jinja autoescape aan; alle SQL via SQLAlchemy-parameters.
- Uploads: alleen `.csv`, groottelimiet, nooit op schijf bewaard buiten de DB.
- CSV-export beschermd tegen CSV-injectie: tekstvelden die beginnen met `= + - @`, tab of
  return krijgen een `'` ervoor. Bedragen en datums maakt de app zelf; die blijven getallen.
- Echte bankbestanden en de database staan in `.gitignore` en worden **nooit** gecommit.

---

## 9. Codekwaliteit

### 9.1 Functielengte (hard)

- Maximaal **20 regels per functie/methode**, gemeten van de `def`-regel tot en met de
  laatste regel van de body, **exclusief docstring**. Lege regels en commentaar tellen mee.
- Geldt voor alle Python-code, inclusief tests en migraties.
- `tests/test_function_length.py` loopt met `ast` over alle `.py`-bestanden en faalt met een
  lijst van overtreders (`bestand:regel functienaam (N regels)`).
- Splitsen gebeurt in betekenisvolle helpers met beschrijvende namen, niet door code op één
  regel te proppen.

### 9.2 Overige regels

- Type hints overal; `mypy --strict` op `app/` slaagt.
- `ruff check` en `ruff format --check` slagen.
- Code, identifiers en commentaar in het **Engels**; UI-teksten in het **Nederlands**.
- Docstring bij iedere publieke functie: wat, niet hoe.
- Geen magic numbers of -strings: constanten met namen.
- Geen `float` voor geld, nergens.
- Migraties draaien **zonder** foreign-key-handhaving (SQLite batch-modus bouwt tabellen
  opnieuw op; met FK's aan faalt dat of worden gekoppelde rijen gecascadeerd verwijderd).
  Na het migreren controleert `PRAGMA foreign_key_check` de integriteit. Gebruik bij een
  nieuwe kolom bij voorkeur een gewone `op.add_column` (geen batch). Iedere migratie wordt
  getest op een database **met** gegevens (`tests/test_migrations_with_data.py`).

### 9.3 Tests

- Unit tests per importer met synthetische fixtures (incl. randgevallen: BOM, lege
  tegenrekening, negatief saldo, `1.234,56`, onbekende `Af Bij`, kapotte regel).
- Tests voor `money.py`, fingerprinting/deduplicatie (overlappende bestanden!), interne
  overboekingen, ieder filteronderdeel, bulk-labelen, en de statistiekdefinities uit §6.1.
- Web-tests (FastAPI `TestClient`) voor de hoofdflows: importeren, zoeken, bulk-labelen.
- Iedere test draait op een tijdelijke SQLite-database.

---

## 10. Fasering en acceptatiecriteria

Werk de fases in volgorde af. Een fase is klaar als alle tests, ruff en mypy groen zijn.

**Fase 1 — Fundament**
- Projectstructuur, `pyproject.toml`, Docker, compose, `/health`.
- SQLAlchemy-modellen + eerste Alembic-migratie volgens §4.
- `money.py` + tests, `test_function_length.py`.
- ✅ `docker compose up` start de app en maakt de database aan.

**Fase 2 — Importeren**
- CSV-lezer, ING betaal- en spaarimporter, registry met detectie.
- Import-service met fingerprinting, deduplicatie, batch-registratie, foutrapportage.
- Importpagina met preview en bevestiging; importgeschiedenis; batch terugdraaien.
- Interne-overboekingsdetectie.
- ✅ Twee overlappende ING-exports importeren levert geen dubbelingen op; hetzelfde bestand
  opnieuw importeren wordt geweigerd.

**Fase 3 — Zoeken en labelen**
- `TransactionFilter` + query-vertaling, transactiepagina met filters en totalen.
- Labelbeheer (CRUD, hernoemen, samenvoegen), labels per transactie.
- Bulk-labelen toevoegen/verwijderen over alle resultaten.
- ✅ Zoek "albert heijn", label alle 137 treffers in één actie met "Boodschappen"; de
  bevestiging meldt hoeveel transacties nu een ander label hebben (dat wordt vervangen).

**Fase 4 — Financieel overzicht**
- Dashboard volgens §6.2.
- ✅ Kerncijfers kloppen met handmatig nagerekende fixture-data; interne overboekingen
  tellen niet mee.

**Fase 5 — Statistieken en grafieken**
- Statistiekenpagina volgens §6.3, doorklikken naar transacties.
- ✅ Iedere grafiek heeft een tabelweergave en een test op de onderliggende service.

**Fase 6 — Uitbreidingen**
- Label-regels (§5.4), CSV-export, database-backup.
- ✅ Een nieuwe import krijgt automatisch labels volgens actieve regels.

**Beleggingsrekening (DEGIRO)**
- Rekeningoverzicht-importer met valuta-omrekening (§3.8), waarderingen (§3.9, §4.4).
- ✅ Dividend telt als inkomsten, kosten en dividendbelasting als uitgaven; stortingen,
  aankopen en verkopen niet.
- ✅ Vermogen bevat geld plus de waarde van de beleggingen.

---

## 11. Buiten scope (voor nu)

- Meerdere gebruikers / authenticatie.
- Koppeling met bank-API's (PSD2).
- Budgetten en voorspellingen.
- Andere valuta dan EUR in berekeningen, behalve de omrekening van DEGIRO (§3.8).
- Rendement en koersverloop per belegging (Kasboek kent alleen de totale waarde).
