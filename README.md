<img src="app/web/static/logo.svg" alt="" width="64" height="64">

# Kasboek

Een lokale webapp voor je eigen financiën. Kasboek leest bank-CSV's in (ING betaal- en
spaarrekening, DEGIRO rekeningoverzicht), laat je transacties labelen en toont overzichten en statistieken. Alles
draait op je eigen computer of NAS: geen account, geen cloud, geen externe verbindingen.

## Wat kan het?

- **Importeren** van ING-exports, met voorbeeld vooraf en zonder dubbele transacties bij
  overlappende bestanden. Een import is terug te draaien.
- **Zoeken en labelen**: filteren op tekst, periode, bedrag, rekening, label, tag en meer;
  alle resultaten in één keer labelen. Iedere transactie heeft één **label** (hoofdlabel of
  sublabel) en zoveel **tags** als je wilt. **Labelregels** labelen nieuwe imports
  automatisch. Onder Beheer kun je alle labels in één keer verwijderen en opnieuw beginnen.
- **Overzicht**: inkomsten, uitgaven, spaarquote en vermogen per periode, met grafieken.
- **Statistieken**: per label, verdeling, trend, jaren vergelijken, tegenpartijen,
  terugkerende betalingen en patronen. Vanuit elke grafiek klik je door naar de transacties.
- **Rekeningen zonder import** (bijv. sparen bij een andere bank): overboekingen worden
  gespiegeld en je voegt zelf rente toe, zodat saldo en vermogen kloppen.
- **Beleggen bij DEGIRO**: dividend telt als inkomsten, kosten en dividendbelasting als
  uitgaven; stortingen en aankopen niet. Bedragen in dollars worden omgerekend naar euro.
  De waarde van je beleggingen komt uit de portefeuille-export van DEGIRO of vul je zelf in.
- **CSV-export** van iedere zoekopdracht en een **database-backup** via Beheer.

Overboekingen tussen je eigen rekeningen tellen niet mee als inkomsten of uitgaven.

## Starten

Nodig: Docker met Docker Compose.

```bash
cp .env.example .env    # optioneel: poort en bereikbaarheid aanpassen
docker compose up -d --build
```

Open daarna <http://127.0.0.1:8765>. De database staat in `data/kasboek.db` en wordt bij
het starten automatisch aangemaakt of bijgewerkt.

**Bijwerken:** `git pull` en daarna `docker compose build --pull && docker compose up -d`.
`--pull` haalt ook een bijgewerkte Python-basisimage op.

> Kasboek heeft geen inlog. Zet `KASBOEK_BIND_ADDRESS=0.0.0.0` alleen als je het vanaf
> andere apparaten in je thuisnetwerk wilt gebruiken, en zet de poort nooit open naar
> internet. Zet dan ook in `.env` de adressen waarmee je Kasboek opent in
> `KASBOEK_ALLOWED_HOSTS`, bijvoorbeeld `KASBOEK_ALLOWED_HOSTS=192.168.1.20,nas.local`.
> Kasboek weigert andere namen (antwoord "Invalid host header"); `127.0.0.1` en `localhost`
> werken altijd.

## Backup terugzetten

Download een backup via **Beheer**. Terugzetten: `docker compose down`, de backup kopiëren
naar `data/kasboek.db`, en `docker compose up -d`.

## Ontwikkelen

```bash
pip install -r requirements-dev.txt
ruff format . && ruff check . && mypy app && pytest
```

### Pakketten bijwerken

Het image installeert de exacte versies uit `requirements.lock`, met de SHA-256-hash van
elk bestand. Daarin staan ook de pakketten waar die uit `requirements.txt` van afhangen.
Na een wijziging in `requirements.txt` maak je de lockfile opnieuw (nodig: Docker):

```bash
sh scripts/lock_requirements.sh
docker compose build && docker compose up -d
```

Commit daarna `requirements.txt` en `requirements.lock` samen. Het script draait ook
zonder wijziging: dan krijgen de onderliggende pakketten hun nieuwste toegestane versie.

De volledige specificatie staat in [SPEC.md](SPEC.md), de werkafspraken en codeerregels in
[CLAUDE.md](CLAUDE.md). Een nieuwe bank toevoegen: zie "Nieuwe bank of financiële instelling toevoegen" in CLAUDE.md.
