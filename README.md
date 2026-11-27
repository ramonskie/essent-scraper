# Essent tariff scraper for Home Assistant

Reads your **own** contract tariffs from Mijn Essent and writes them into Home
Assistant `input_number` helpers, so your energy dashboard stops relying on
hardcoded rates.

Built for **Home Assistant OS** as a local add-on. It runs a headless Chromium
only to log in to `mijn.essent.nl` through Auth0. The tariffs themselves are
read from Mijn Essent's own JSON API with the resulting session cookies, then
written through the Supervisor API.

```
Mijn Essent (Auth0 login) ──► headless Chromium ──► session cookies
                                                         │
                                                         ▼
                          /api/contracting/changecontract/tariffs
                                                         │
                                                         ▼
                                  tariff JSON ──► input_number
                          (formulas: ×1.21 btw, /12, …)
```

No contract ID, address ID or page scraping is needed. The API returns the
complete table — descriptions, unit prices, units and yearly amounts — already
excl. btw.

## Why a browser at all?

- The account is behind an Auth0 login (`auth.essent.nl`) and the password
  grant is disabled.
- The device-code flow is disabled for this client.
- The login page is protected by Cloudflare Turnstile, so plain `requests` is
  not reliable.

The browser is used for the login form once; after that every request is a
normal JSON API call. The session lives in `/data/state/storage_state.json` and
normally lasts for weeks.

## What Essent actually publishes

This matters for the mapping, so it is worth spelling out. The tariff page
(VAT toggle on **ExcludeVAT**) looks like this:

```
Tarieven stroom
Totaal elektriciteit Normaaltarief (1 t/m 2.900 kWh)
€ 0,28000/kWh
Variabele leveringskosten Normaaltarief
€ 0,18000/kWh
Vaste leveringskosten (€ 120,00/jaar)
€ 0,32877/dag
Netbeheerkosten
voor Liander N.V. : Capaciteitstarief ... (€ 420,00/jaar)
€ 1,15068/dag
Energiebelasting zone 1 (1 t/m 2.900 kWh)
€ 0,10000/kWh
```

Two things follow from those numbers:

- **`Totaal` = variabele leveringskosten + energiebelasting**
  (`0,18000 + 0,10000 = 0,28000`). It does **not** include grid fees or the
  standing charge.
- Grid fees and standing charges are quoted **per year and per day**
  (`120,00 / 365 = 0,32877`).

So an all-in price per kWh is `totaal × 1,21`. The add-on exposes every
component separately and writes fixed costs **per year** (`jaar × 1,21`);
divide by 12 in your own templates if you want a monthly number.

## What you get

- Your current tariffs, written straight into the helpers your dashboard
  already uses (all-in prices, fixed costs, grid fees, feed-in). Only
  incl.-btw values are written; no extra helpers to install.
- **Only an e-mail and password.** The tariffs come from the JSON API, so no
  contract ID, address ID or page rendering is involved.
- A **discovery** mode that saves the raw API response (and, if the API ever
  changes, the page capture) so the parser can be tuned without guessing.
- A **preview** box in the UI: paste page text and see exactly which
  `input_number` values would be written, with no browser, no login and no
  entities touched.
- A small ingress UI (sidebar → **Essent Tarieven**) with status, buttons, the
  discovered values, the push result, a mapping editor and the log.
- Schedule: daily, weekly, monthly, every 3 months or yearly (default daily
  at 06:00) plus a run at startup.

## Requirements

- Home Assistant OS or Supervised (the add-on needs the Supervisor API).
- An Essent account with access to Mijn Essent.
- About 1.5 GB free disk for the add-on image (Chromium).

## Install

1. Copy the `essent_scraper` folder to `/addons/essent_scraper` on your HA
   host (Samba share, SSH, or the File editor add-on).
2. In Home Assistant: **Settings → Add-ons → Add-on Store → ⋮ → Check for
   updates**.
3. Open **Essent Tariff Scraper** (local add-ons section) and install it.
4. Fill in the configuration:

   ```yaml
   essent_email: you@example.com
   essent_password: your-password
   interval: daily
   run_at: "06:00"
   run_on_start: true
   headless: true
   dry_run: false
   assume_vat: auto
   mapping_file: /config/essent/mapping.yaml
   log_level: info
   ```

   `interval` is one of `daily`, `weekly`, `monthly`, `quarterly`, `yearly`
   or `off`; `run_at` is the local time of day. Weekly runs on Monday, monthly
   on the 1st, quarterly on 1 January / April / July / October, yearly on
   1 January. Set `interval: off` to disable the timer (the startup run is
   still controlled by `run_on_start`).

   That is all you need. After login the add-on calls the tariff API with the
   session cookies; no contract or address ID is required.

   If you ever need to bypass the API, `contract_url` / `tariffs_url` (or the
   three IDs) still work as an explicit override.

5. Start the add-on and open it from the sidebar.

> The password is stored in the add-on options (`/data/options.json`). If you
> prefer not to store it, leave it empty after the first successful login; the
> persisted session is used until it expires.

## First run: log in, then map

1. Press **Ontdekken** (Discover). This logs in and writes the tariff API
   response to `/data/captures/<timestamp>/responses/`. If the API is
   unavailable it falls back to capturing the tariff page.
2. Check **Gevonden tarieven**. Every row shows the parsed key, value, unit,
   VAT qualifier, confidence and the surrounding context.
3. Press **Capture downloaden** for the ZIP. Keep it private: it contains
   contract data.
4. Copy `homeassistant/essent_mapping.example.yaml` to
   `/config/essent/mapping.yaml` and adapt the formulas (see below).
5. Press **Nu bijwerken** (Run now). The push result shows what was written,
   the previous value, the formula used, and any errors.

Use `dry_run: true` to preview without touching the helpers.

## Test without Home Assistant

You can validate the parser and the mapping without logging in and without
touching a single entity.

**In the add-on UI** — open the tariff page in a normal browser, select all,
copy, and paste it into the **Testen zonder Home Assistant** card, then press
**Preview**. It runs the real parser and the real mapping and prints every
`input_number` it *would* write. Nothing is stored and nothing is logged in.

**From a shell** (PyYAML only, no browser, no HA):

```bash
python3 essent_scraper/tools/preview.py pagina.txt \
        --mapping /config/essent/mapping.yaml
```

**The whole add-on, writing nothing** — set `dry_run: true` and press
**Ontdekken**. It logs in, reads the tariff API, parses, then reports the push
result without calling `input_number.set_value`.

**Parser changes** — `python3 essent_scraper/tools/selftest.py` runs the offline
checks against synthetic fixtures, with no dependencies at all.

## Run it locally with your own login

The most direct test: run a real scrape on your own machine, fill in your
credentials, and see what it finds — no Home Assistant involved.

```bash
cd essent_scraper
docker build -t essent-scraper:dev .

mkdir -p essent-run
cp ../homeassistant/essent_mapping.example.yaml essent-run/mapping.yaml

docker run --rm -it \
  -v "$PWD/essent-run:/out" \
  essent-scraper:dev \
  python3 /app/tools/run_local.py \
    --out /out
```

It asks for your e-mail and password (hidden, never in your shell history),
logs in to Mijn Essent, reads the tariff API, and prints:

- every parsed key with value, unit and VAT qualifier;
- the `input_number` writes it *would* perform, using your mapping;
- the folder holding the raw API response.

No `verlengen`, `verbruik` or tariff page is opened — after the login there is
only one JSON request chain.

`-it` is required for the password prompt. The browser runs **headless**, so no
display, X server or `xhost` is involved. The container needs internet access
(do not pass `--network none`). On an SELinux host, append `:z` to the mount:
`-v "$PWD/essent-run:/out:z"`. Nothing is pushed to Home Assistant; this only
reads.

The working directory it creates:

```
essent-run/
  state/storage_state.json     session, so the next run skips the login
  captures/<timestamp>/        responses/001-tariffs.json + report.json
  mapping.yaml                 the example mapping; edit and re-run
```

Run the same command again and it reuses the saved session instead of logging
in. Delete `essent-run/state/` to force a fresh login.

Useful flags:

| Flag | Purpose |
| --- | --- |
| `--assume-vat incl` | Force a VAT state if the page has no toggle marker |
| `--mapping path.yaml` | Evaluate a different mapping |
| `--json` | Also dump the extraction as JSON |
| `ESSENT_PASSWORD=…` | Skip the prompt (e.g. for scripted runs) |
| `--headed` | Debug only: show the browser. Needs a working display and X11 access; normally unnecessary |

Without Docker, on any machine with Python 3.11+:

```bash
python3 -m venv .venv && . .venv/bin/activate
pip install -r essent_scraper/requirements.txt
python3 -m playwright install chromium
python3 essent_scraper/tools/run_local.py --email you@example.com
```

> The bundled Chromium version matters: Playwright 1.49 (Chromium 131) gets an
> unsolvable Turnstile checkbox, 1.65 (Chromium 159) is not challenged. Using
> the Docker image avoids version drift.

If the login is rejected, the tool says so and tells you to stop — Auth0 locks
an account for 24 hours after a few wrong attempts.

## Parser keys

The API returns amounts **excl. btw**, so API keys end in `_excl`. The text
fallback keeps Essent's VAT toggle behaviour: **ExcludeVAT** adds `_excl`,
**IncludeVAT** adds no suffix. `assume_vat: auto` reads the toggle from the
page; set `incl` or `excl` to force it.

| Key | Meaning | Unit |
| --- | --- | --- |
| `stroom_normaal` | `Totaal` normaal/peak (supply + energy tax) | €/kWh |
| `stroom_dal` | `Totaal` dal/off-peak | €/kWh |
| `stroom_enkelvoudig` | `Totaal` for a single-rate contract | €/kWh |
| `stroom_normaal_levering` | Variable supply rate only | €/kWh |
| `stroom_dal_levering` | Variable supply rate, off-peak | €/kWh |
| `eb_stroom` | Energiebelasting | €/kWh |
| `gas` | `Totaal tarief gas` | €/m³ |
| `gas_levering` | Variable supply rate only | €/m³ |
| `eb_gas` | Energiebelasting | €/m³ |
| `vast_stroom_jaar` / `_dag` / `_maand` | Standing charge | €/year, €/day |
| `vast_gas_jaar` / `_dag` / `_maand` | Standing charge | €/year, €/day |
| `netbeheer_stroom_jaar` / `_dag` | Grid fees (Liander etc.) | €/year, €/day |
| `netbeheer_gas_jaar` / `_dag` | Grid fees | €/year, €/day |
| `teruglevering` | Feed-in above own use (negative) | €/kWh |
| `terugleververgoeding_2027` | New feed-in rate from 2027 (negative) | €/kWh |
| `terugleverkosten`, `terugleverkosten_dag` | Feed-in costs | €/kWh, €/day |
| `vermindering_eb_dag` / `_jaar` | Energiebelasting reduction (negative) | €/day, €/year |
| `korting_zaakvoordeel` | Discount shown as a percentage | % |
| `unclassified` | A price found but not recognised | — |

The API now supplies `vermindering_eb_*` directly, so the previously hardcoded
`constants:` entry is no longer needed. It is a fixed annual credit **per
electricity connection** — 2026: € 519,80 excl. btw / € 628,96 incl. btw, which
is exactly what the API returns (`−1,42411/dag × 365 = −519,80/jaar`).
Consumption bands ("1 t/m 2.900 kWh") are labels, never prices; identical
prices in several bands are collapsed.

## Mapping: straight copies and formulas

`/config/essent/mapping.yaml` has up to three sections:

```yaml
# 1. Direct copies: parser key -> helper.
entities:
  stroom_normaal_excl: input_number.some_helper

# 2. Optional constants, if a formula needs a number that is not scraped.
constants:
  some_rate: 0

# 3. Computed values.
derived:
  all_in_piek:
    entity: input_number.ha_energy_all_in_dubbeltarief_piek_stroom
    formula: "round(stroom_normaal_excl * 1.21, 5)"
```

Formulas may use numbers, extracted keys, `constants`, `+ - * /`,
parentheses and `round/min/max/abs`. Anything else (attribute access,
imports, exponentiation) is rejected. A formula that references a missing key
is reported in the push result and skipped — it never pushes a wrong number.
Set `optional: true` on a `derived` entry when the key is only available from
the API (the tax reduction): a page capture then skips it without an error.

A full example for a double-tariff contract with Liander grid fees is in
`homeassistant/essent_mapping.example.yaml`. It writes only incl.-btw figures
into the helpers your dashboard already uses; the example needs no `entities:`
section at all.

| Helper | Formula | Value now |
| --- | --- | --- |
| `ha_energy_all_in_dubbeltarief_piek_stroom` | `stroom_normaal_excl * 1.21` | 0,33880 |
| `ha_energy_all_in_dubbeltarief_dal_stroom` | `stroom_dal_excl * 1.21` | 0,32670 |
| `ha_energy_all_in_enkeltarief_gas` | `gas_excl * 1.21` | 1,63350 |
| `ha_energy_teruglevering_all_in_enkeltarief_stroom` | `abs(teruglevering_excl)` (no btw) | 0,16000 |
| `energy_vaste_leveringskosten_stroom` | `vast_stroom_jaar_excl * 1.21` | 145,20 |
| `energy_vaste_leveringskosten_gas` | `vast_gas_jaar_excl * 1.21` | 87,12 |
| `energy_netbeheerkosten_stroom` | `netbeheer_stroom_jaar_excl * 1.21` | 508,20 |
| `energy_netbeheerkosten_gas` | `netbeheer_gas_jaar_excl * 1.21` | 290,40 |
| `energy_all_in_enkeltarief_stroom` | `(stroom_normaal_excl + stroom_dal_excl) / 2 * 1.21` | 0,33275 |
| `energy_all_in_enkeltarief_gas` | `gas_excl * 1.21` | 1,63350 |
| `energy_vermindering_energiebelasting_stroom` | `vermindering_eb_jaar_excl * 1.21` | −618,31 |

Fixed costs and grid fees are written **per year**, matching how Essent quotes
them. Divide by 12 in your own templates if you need a monthly figure.

Five notes on that example:

- **21% btw** is the Dutch energy VAT rate. If Essent changes it, update the
  multiplier (or capture the IncludeVAT view and drop it).
- **Feed-in is not multiplied by 1.21.** Essent labels it “Teruglevering boven
  verbruik (geen btw)”, so the credit has no VAT. The helper is written as a
  positive compensation (`abs(...)`) and is display-only: the cost sensors do
  not use it.
- **`korting_zaakvoordeel`** (7,5%) is deliberately not applied to the rates:
  Essent's own `Totaal` excludes it (`0,18000 + 0,10000 = 0,28000` exactly).
  The yearly total on the invoice does include the € 12,50 discount; this
  mapping works from the per-unit rates, as requested.
- **`vermindering_energiebelasting`** is returned by the API as
  `vermindering_eb_jaar_excl` and written to your existing helper. The entry is
  marked `optional: true` because the page fallback cannot supply it: an API run
  writes it, a page capture skips it silently.
- **The Home view cost sensors use `energy_all_in_enkeltarief_stroom` and
  `_gas`**, not the peak/dal pair. Both are also displayed in the Tarieven
  view, so the Home view follows the new contract. The electricity value is
  the average of piek and dal.

Check the ranges of your existing helpers before the first real write. If a
helper's `max` is below the new value (the synthetic fixture alone needs
`max ≥ 145,20` for the standing charge), the add-on reports it as an error
instead of pushing. Raise it (for example to `max: 200`). The feed-in helper is
written as a positive compensation, so its existing `min: 0` is fine.

## Dashboard

`homeassistant/dashboards/energie.yaml` ships two views:

- **Tarieven** — the tariffs this add-on writes. Built-in cards only, no HACS,
  works as soon as the mapping is in place.
- **Home** — the cost overview (today / yesterday / week / month / year, plus
  gas per hour). It reads *cost* sensors, not tariffs, and needs four custom
  cards (`stack-in-card`, `gap-card`, `mini-graph-card`, `card-mod`).

Install options, the required cards and the full entity contract are in
`homeassistant/dashboards/README.md`. For the tariff view alone, open a
dashboard → ⋮ → **Raw configuration editor** and paste just the `Tarieven`
block.

Everything the tariff view shows is written by this add-on, including
`input_number.energy_vermindering_energiebelasting_stroom` (on a run that uses
the API; the page fallback skips that one optional entry). The Home view's cost
sensors use two additional helpers —
`input_number.energy_all_in_enkeltarief_stroom` and `_gas` — which the mapping
also writes, so 11 entities are updated in total (9 displayed + 2 cost
drivers).

## Upgrading from the excl.-btw version

Earlier builds shipped `homeassistant/packages/essent_excl.yaml`, ten
`input_number.essent_excl_*` helpers and a "Boekhouding (excl. btw)" card in
the dashboard. That package has been removed: only incl.-btw values are
written now.

If you installed the older package, delete `/config/packages/essent_excl.yaml`
(and the `homeassistant:` packages block if nothing else uses it), remove the
ten `essent_excl_*` helpers in the helpers UI, and reload. Otherwise they stay
registered as unused entities.

## Security and privacy

- The Essent password lives in the add-on options in plain text. The add-on
  runs locally; nothing is sent anywhere except `mijn.essent.nl` and
  `auth.essent.nl`.
- The persisted session (`/data/state/storage_state.json`) and tokens
  (`/data/tokens.json`, mode `0600`) are equivalent to being logged in. Do not
  share `/data` or the capture ZIP.
- The capture ZIP contains your contract data. Redact it before posting it in
  an issue.
- Scraping your own account is for personal use. Automated access may be
  against Essent's terms; keep the schedule modest (once a day is plenty for
  contract tariffs).

## Troubleshooting

**“Cloudflare Turnstile was not solved automatically”**
Turnstile only challenges traffic it scores as risky. Two things matter:

- **The bundled browser must be current.** With Playwright 1.49 (Chromium 131)
  the login page always showed an unsolvable “Ik ben geen robot” checkbox.
  With Playwright 1.65 (Chromium 159) the same container, same IP, gets no
  challenge at all and logs in in about three seconds. The add-on pins
  `playwright==1.65.2`; if you bump it, rebuild the image rather than reusing
  an old one.
- Running from a home connection is a big plus. A datacenter or VPN exit IP is
  much more likely to be challenged.

The add-on saves a screenshot and the page HTML in `/data/diagnostics/` on
failure. Interactive solving is not supported: a synthetic click on the
checkbox does not satisfy the challenge.

**“Je account is geblokkeerd … te vaak een verkeerd wachtwoord”**
Auth0 locks the account for 24 hours after a handful of failed attempts.
Do not retry in a loop: fix the password, then wait out the lock or use
“Wachtwoord vergeten” on the website.

**“E-mailadres of wachtwoord onjuist”**
Check the credentials in the add-on options. One or two attempts only — see
the lockout note above.

**“Still on the login page after login”**
The redirect was interrupted. Delete `/data/state/storage_state.json` and run
again; check `/data/diagnostics/`.

**The values are wrong or `unclassified`**
Download the capture and look at `responses/001-tariffs.json` and
`extract.json`. The API response shows the description each key came from.

**`_excl` keys, but I expected plain ones**
API values are excl. btw, so `_excl` is correct. The text fallback follows the
page toggle: ExcludeVAT adds `_excl`, IncludeVAT does not. Multiply by 1.21 in
the formula for consumer prices.

**A formula is skipped**
The push result names the missing key (e.g. `unknown value 'teruglevering_excl'`).
That means the scrape did not produce it — check the discovered values; the
key may have a different period suffix (`_dag` vs `_jaar`).

**The tax reduction is not written**
`energy_vermindering_energiebelasting_stroom` comes from the API only; the page
fallback has no such line, so the optional entry is skipped there. Also check
that the helper exists and allows a negative value (`min: -1000`, `max: 0`).

**The session expired**
The add-on logs in again automatically when `essent_email`/`essent_password`
are set. Without them, it reports that a login is required.

**Nothing is written to the helpers**
Check the push result. Common causes: `dry_run: true`, an empty mapping, or
entity IDs that do not start with `input_number.` / `number.` (other domains
are ignored on purpose). The add-on needs `homeassistant_api: true`, which the
manifest already sets.

## Development

```bash
# parser + formula checks, synthetic API and page fixtures (no dependencies)
python3 essent_scraper/tools/selftest.py

# compile check
cd essent_scraper && python3 -m py_compile app/*.py tools/*.py

# build the add-on image
cd essent_scraper && docker build -t essent-scraper:dev .
```

`libatomic1` is installed explicitly because the Playwright 1.65 node driver
needs it before `playwright install --with-deps` runs.

### Verified

Full detail, including what is **not** verified and how to close those gaps:
[`docs/verification.md`](docs/verification.md).

- `tools/selftest.py` — 72 assertions covering the tariff API JSON, the page
  text fallback, single-rate contracts, scheduling and formula evaluation.
- The live tariff API: account → address → flow → tariffs, 2 connections,
  22 keys, 0 pages.
- API-first local run against a mock site (15/15), including API failure →
  page fallback. That run was made with the older 21-entry mapping; the
  current example mapping previews 11 writes from the API and 10 from the
  page text.
- Full pipeline in the built image against a mock site: browser launch →
  parse → push.
- Shipped mapping example against a mock Supervisor API: 11 writes, 0
  duplicates, 0 skips — incl.-btw formulas only (`0,33880`, `1,63350`,
  `508,20`, `−618,31`, …). Re-run 2026-11-27 with the 11-entry mapping.
- Push pre-check: a missing entity or an out-of-range value is reported before
  the service call (5/5 mock checks).
- Live Home Assistant: the home-view cost sensors use the two single-rate
  helpers, and the annual totals reproduce exactly.
- Real Auth0 login page in the built image: form rendered, submit clicked,
  wrong-password alert surfaced in ~3 s, no Turnstile challenge.
- Mapping ↔ dashboard: all 9 displayed tariff rows accounted for, plus the two
  Home-view cost drivers.

Not verified: the Home Assistant write path (read-only so far), single-rate
live contracts, and the Home view's cost-sensor definitions.

## Layout

```
essent_scraper/            local add-on (copy to /addons)
  config.yaml              add-on manifest + options
  Dockerfile               Debian + Playwright + Chromium
  app/
    api.py                 tariff JSON API (account, addresses, flow, tariffs)
    auth.py                Auth0 form automation + captcha handling
    browser.py             session persistence + login
    capture.py             page capture (fallback only)
    discover.py            finds the tariff page if the API fails
    extract.py             tariff parser (API JSON, page text fallback)
    formula.py             safe arithmetic for derived values
    mapping.py             mapping/constants/derived file parsing
    preview.py             extraction + mapping report (no HA, no browser)
    ha.py                  input_number push via Supervisor API
    runner.py              orchestration + interval scheduler
    web.py                 ingress UI
    settings.py            options/paths
  tools/
    selftest.py            offline parser + formula checks
    preview.py             CLI preview of the writes
    run_local.py           real login + scrape on your own machine
homeassistant/
  essent_mapping.example.yaml   derived formulas for your existing helpers
  dashboards/energie.yaml       Home + Tarieven views
  dashboards/README.md          card requirements and entity contract
docs/verification.md          what was tested, what was not, and why
```
