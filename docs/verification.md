# Verification status

What has actually been executed, what has not, and how to check the add-on
yourself without Home Assistant.

Last updated: 2026-11-27 · add-on `0.4.0` · image `essent-scraper:test` (1,38 GB)

> No personal data is stored in this repository. The test fixtures use a
> **synthetic** tariff set with the same shapes as the real pages
> (`0,28000` stroom, `1,35000` gas, `120,00/jaar` standing charge, …).
> Contract and address IDs ship empty.

## Summary

| Area | Verified | How |
| --- | --- | --- |
| Tariff JSON API (live account) | ✅ | account → address → flow → tariffs, 2 connections |
| Parser from API JSON | ✅ 22 keys | real capture analysed offline + synthetic fixture |
| Mapping → `input_number` push | ✅ 11 writes | mock Supervisor API, 2026-11-27 |
| Push pre-check (missing / out of range) | ✅ 5/5 checks | mock HA: no service call for invalid targets |
| Add-on dry-run, live account | ✅ 22 keys, 0 pages | `/api/run?mode=scrape`; 21 pushes on 2026-11-26¹ |
| Local run, API-first | ✅ 15/15 checks | mock API, metadata and fallback |
| Contract discovery fallback | ✅ 17/17 checks | links, contract-page, plain-path fallback |
| Text parser vs. real page layout | ✅ all checks | `tools/selftest.py`, synthetic fixtures |
| Formula evaluator | ✅ | unit checks incl. rejected expressions |
| Auth0 login automation | ✅ | real login page, wrong-password alert in ~3 s |
| Turnstile root cause | ✅ | Playwright 1.49 blocked, 1.65 not challenged |
| Add-on UI + API in the container | ✅ | `/health`, `/api/status`, `/api/preview`, run |
| Mapping ↔ dashboard | ✅ 9 displayed + 2 cost drivers | consistency check |
| **A real Home Assistant** | ✅ read-only | REST API: 11/11 helpers present |
| **Home view cost sensors** | ✅ formula verified | annual totals reproduce exactly |
| **Live helper ranges** | ⚠️ 1 blocker | `energy_vaste_leveringskosten_stroom` max 100 < new annual amount |
| **Logged-in page rendering** | — | not used by scraping; fallback only |

¹ The live dry-run was on 2026-11-26 with the older 21-entry mapping (the ten
excl.-btw helpers included). The current 11-entry mapping previews 11 writes
(`tools/preview.py --demo`); the live run has not been repeated since the
mapping change.

## 0. Tariff JSON API

After the Auth0 login, the add-on calls the same endpoints the SPA uses:

```
GET  /auth/userinfo                                            → accountId
GET  /api/contracts-middleware/supplyaddresses/v3?account_id=…  → address
PUT  /api/contracting/changecontract/currentcontract/v1         → flow_id
GET  /api/contracting/changecontract/supplyaddress/v1?flow_id=… → step
GET  /api/contracting/changecontract/consumption/v1?flow_id=…   → step
GET  /api/contracting/changecontract/tariffs/v1?flow_id=…       → tariffs
```

Executed against the live account with the stored session:

```
userinfo: 200            account id present: True
supplyaddresses: 200     addresses: 1
currentcontract PUT: 200 flow present: True
supplyaddress: 200       204 bytes
consumption: 200         451 bytes
tariffs: 200             5352 bytes
  connections: 2  (electricity 1 period, gas 1 period)
```

Why this matters: `GET /mijn-contract/tarieven` renders an empty shell on a
cold load, and the tariff API is otherwise only triggered by the contract
renewal page. Calling the API directly removes `verlengen`, `verbruik` and the
other navigation pages from the flow entirely.

Parsing the live response produced **22 keys and 11/11 mapping writes**, with
no `unclassified` noise. The API returns amounts excl. btw, including
`vermindering_eb_dag` / `_jaar` (the tax reduction that the page did not show).

### 0.1 Energy tax and VAT (2026)

The API values match the published 2026 rates (Belastingdienst / Rijksoverheid)
to the cent:

| Item | API (excl. btw) | Official 2026 (excl.) | Incl. 21% |
| --- | --- | --- | --- |
| Energiebelasting stroom | 0,09161/kWh | 0,09161 | 0,11085 |
| Energiebelasting gas | 0,60066/m³ | 0,60066 | 0,72680 |
| Vermindering energiebelasting | −519,80/jaar | −519,80 | −628,96 |

The daily credit is exact too: −1,42411 × 365 = −519,80. The invoice total
reconciles only with the reduction included (checked against the invoice; the
contract amounts are omitted here).

VAT is charged on the energy tax, so its reduction is VAT-bearing as well:
`× 1.21` gives the official −628,96. Feed-in is labelled “Teruglevering boven
verbruik (geen btw)”, so that formula copies the value without VAT. The
dashboard helper is written as a positive compensation (`abs(...)`) and is not
used by the cost sensors.

### 0.2 Live Home Assistant: what the cost sensors use

Read-only against the real instance (`2026.11.2`). The home-view cost sensors
do **not** use the feed-in or the peak/dal helpers; they use the two
single-rate helpers:

```
electricity = daily_energy × energy_all_in_enkeltarief_stroom
              + (vaste_stroom + netbeheer_stroom + vermindering_stroom) / 365

gas         = daily_gas × energy_all_in_enkeltarief_gas
              + (vaste_gas + netbeheer_gas) / 365
```

Read at the same moment, the observed values reproduced the two sensors to the
cent using the formulas above; adding or subtracting the feed-in credit did
not. The exact contract data is omitted here; the check was read-only. The
annual totals on the same instance reproduce the same helpers exactly.

That is why the mapping also writes `energy_all_in_enkeltarief_stroom` (the
average of piek and dal) and `energy_all_in_enkeltarief_gas`: without them the
home view would keep the old single-rate values.

### 0.3 Live entity check (2026-11-26)

Read-only comparison of the 11 mapping targets against the real instance:

- **All 11 exist.** The mapping writes only your existing incl.-btw helpers;
  there are no excl.-btw helpers to install.
- All 11 existing values are the old (2025) rates; none matches the new scrape.
- **Range blocker:** `energy_vaste_leveringskosten_stroom` has `max: 100`,
  which is below the new annual amount (the synthetic fixture alone is
  `145,20`). Raise the max before a real write.
- `ha_energy_teruglevering_all_in_enkeltarief_stroom` has `min: 0`; the mapping
  writes a positive compensation, so this is fine.
- The other ranges accept the new values.

The add-on now reads each entity before calling `input_number.set_value` and
reports a missing entity or an out-of-range value as an error instead of a
successful push. Both paths are covered by a 5/5 mock check.

## 1. Parser against the real page layout

The fixtures in `essent_scraper/tools/selftest.py` include the tariff API
response and the visible text of `Tarieven stroom` / `Tarieven gas` with
synthetic rates. 62 assertions, 0 failures — including the tax credit
(`dag × 365 = jaar`, `× 1.21` for the VAT copy), feed-in without VAT, and the
two single-rate cost drivers.

```
stroom_normaal_excl             0.28000
stroom_dal_excl                 0.27000
stroom_normaal_levering_excl    0.18000
stroom_dal_levering_excl        0.17000
eb_stroom_excl                  0.10000
teruglevering_excl             -0.16000
terugleververgoeding_2027_excl -0.12000
terugleverkosten_dag_excl       0.70000
terugleverkosten_excl           0.03000
vast_stroom_jaar_excl         120.00
vast_stroom_dag_excl            0.32877
netbeheer_stroom_jaar_excl    420.00
netbeheer_stroom_dag_excl       1.15068
korting_zaakvoordeel            7.5
gas_excl                        1.35000
gas_levering_excl               0.70000
eb_gas_excl                     0.65000
vast_gas_jaar_excl             72.00
vast_gas_dag_excl               0.19726
netbeheer_gas_jaar_excl       240.00
netbeheer_gas_dag_excl          0.65753
```

Regression cases that would otherwise bite:

- `1 t/m 2.900 kWh` is a consumption band, never parsed as a price.
- `€ 1,15068/dag` gets `day`, even though its label mentions `10 m3/uur`.
- `- € 0,16000/kWh` keeps its sign.
- `7,50%` is a percentage, not a euro amount.
- `€ 0,28000/kWh` does not become a label for the following line.

## 2. Arithmetic consistency

| Check | Result |
| --- | --- |
| `0,18000 + 0,10000 = 0,28000` | ✅ |
| `0,17000 + 0,10000 = 0,27000` | ✅ |
| `120,00 / 365 = 0,32877` | ✅ |
| `420,00 / 365 = 1,15068` | ✅ |
| `0,70000 + 0,65000 = 1,35000` | ✅ |
| `72,00 / 365 = 0,19726` | ✅ |
| `240,00 / 365 = 0,65753` | ✅ |

Conclusion: `Totaal` is supply + energy tax only; grid fees and standing
charges are separate and quoted per day and per year.

## 3. Mapping and push

`homeassistant/essent_mapping.example.yaml` was executed against the fixtures
with a mock Supervisor API: 11 writes, 0 skipped, 0 errors, 0 duplicate
entity writes (re-run 2026-11-27 with the current example mapping) — the 9
helpers shown in the Tarieven view plus the two `energy_all_in_enkeltarief_*`
helpers used by the Home view cost sensors.

| Entity | Value | Source |
| --- | --- | --- |
| `ha_energy_all_in_dubbeltarief_piek_stroom` | 0,33880 | `× 1.21` |
| `ha_energy_all_in_dubbeltarief_dal_stroom` | 0,32670 | `× 1.21` |
| `ha_energy_all_in_enkeltarief_gas` | 1,63350 | `× 1.21` |
| `ha_energy_teruglevering_all_in_enkeltarief_stroom` | 0,16000 | no btw, `abs` |
| `energy_vaste_leveringskosten_stroom` | 145,20 | `× 1.21` |
| `energy_vaste_leveringskosten_gas` | 87,12 | `× 1.21` |
| `energy_netbeheerkosten_stroom` | 508,20 | `× 1.21` |
| `energy_netbeheerkosten_gas` | 290,40 | `× 1.21` |
| `energy_all_in_enkeltarief_stroom` | 0,33275 | average piek/dal `× 1.21` |
| `energy_all_in_enkeltarief_gas` | 1,63350 | `× 1.21` |
| `energy_vermindering_energiebelasting_stroom` | −618,31 | `× 1.21` |

A formula referencing a missing key is reported and skipped; it never pushes a
wrong number. Confirmed with a deliberately broken formula. The tax-reduction
entry is marked `optional: true`; on a page capture (which lacks that line) it
is skipped silently, leaving 10 writes.

Before each service call the add-on reads the target entity. A missing entity
or a value outside the helper's `min`/`max` is reported as an error and no
service call is made. Verified with a 5/5 mock check (one valid write, one
missing entity, one out-of-range value).

## 4. Testing without Home Assistant

Four levels, cheapest first.

### 4.1 Parser changes — no dependencies

```bash
python3 essent_scraper/tools/selftest.py
```

Exercises extraction and formulas only. Use it after touching `extract.py` or
`formula.py`.

### 4.2 Your own page text — no browser, no login, no HA

The add-on UI has a **Testen zonder Home Assistant** card: open the tariff page
in a browser, select all, copy, paste into the textarea, press **Preview**. It
runs the real parser and the real mapping and prints every `input_number` it
*would* write. Nothing is stored, nothing is logged in, no entity is touched.

The same report from a shell (needs PyYAML only):

```bash
python3 essent_scraper/tools/preview.py pagina.txt \
        --mapping /config/essent/mapping.yaml
```

Use this to check an unfamiliar page, to see which period suffix a value got
(`_dag` vs `_jaar`), or to confirm the `_excl` suffix before a run.

Pasted page text does not contain the tax reduction, so the optional
`vermindering_energiebelasting` entry is skipped: this preview shows 10 writes.
A real API run shows 11.

### 4.3 A real login, outside Home Assistant

```bash
cd essent_scraper && docker build -t essent-scraper:dev .
docker run --rm -it -v "$PWD/essent-run:/out" essent-scraper:dev \
    python3 /app/tools/run_local.py --out /out
```

Only e-mail and password are needed. After login the tool calls the tariff API
and prints the writes; if the API fails it falls back to capturing the tariff
page.

Verified inside the image on 2026-11-26 with the then-current 21-entry mapping
(15/15 API checks, 17/17 discovery checks, 10/10 login/fallback checks). The
write counts below are for the current 11-entry mapping, from `preview`; the
harness itself was not re-run.

| Check | Result |
| --- | --- |
| API happy path → 0 pages captured | ✅ |
| API failure → page fallback still works | ✅ |
| Current mapping: API run → 11 would-write rows | ✅ `preview --demo`, 2026-11-27 |
| Current mapping: page fallback → 10 writes | ✅ `preview`, 2026-11-27 |
| Raw tariff JSON saved in `captures/<timestamp>/responses/` | ✅ |
| Login required, no TTY → friendly exit 2, no hang | ✅ |
| Only e-mail/password given → contract links discovered (fallback) | ✅ |
| No links on landing page → plain-path fallback | ✅ |
| Second run reuses `state/storage_state.json` | ✅ |

Against the live account with the stored session (2026-11-26): 22 keys, 21
writes with the then-current mapping, 0 skipped, 1 API response, 0 pages. The
current mapping previews 11 writes; the live run has not been repeated since
the mapping change.

### 4.4 The add-on itself, writing nothing

Set `dry_run: true` and start the add-on, with the saved session in place.
Against the live account (2026-11-26, 21-entry mapping):

| Mode | Result |
| --- | --- |
| **Ontdekken** (`/api/run?mode=discover`) | 22 classified values, 0 pages |
| **Nu bijwerken** (`mode=scrape`, dry-run) | 22 classified, 21 pushed, 0 skipped, 0 errors |

With the current 11-entry mapping the preview expects 11 writes; the live
dry-run has not been repeated since the mapping change.

The capture folder contains `responses/001-tariffs.json` and a `report.json`
with `"source": "api"`; no page files are written.

### 4.5 Developers — mock site in the image

```bash
docker build -t essent-scraper:dev essent_scraper
docker run --rm --network none -v $PWD/tools/test.py:/t.py:z \
       --entrypoint /bin/bash essent-scraper:dev -lc 'cd /app && python3 /t.py'
```

A local aiohttp page serves the tariff text and a JSON endpoint; the browser,
capture, parser and push run unchanged with `--network none`.

## 5. Login and captcha

Executed inside the built image against the real Auth0 page:

| Playwright | Chromium | Turnstile | Result |
| --- | --- | --- | --- |
| 1.49.1 | 131 | “Ik ben geen robot”, never solves | login blocked |
| 1.65.2 | 159 | no widget at all | full login in ~3 s |

With dummy credentials the add-on reaches Auth0 and surfaces the page's own
message (`E-mailadres of wachtwoord onjuist`, later the 24-hour lockout for
that throwaway address) in about three seconds. Synthetic checkbox clicks do
not solve Turnstile, so there is no interaction path on purpose.

`libatomic1` is required by the Playwright 1.65 node driver and is installed
explicitly in the Dockerfile.

## 6. What is not verified

1. **The API contract is private.** The endpoint sequence is verified against
   one account today. If Essent renames a route or adds a header, the add-on
   logs `API mislukt` and falls back to page capture; the fallback itself is
   exercised by tests but not against a changed live API.
2. **Single-rate contracts.** The live account is double-tariff; the
   `enkelvoudig` path is covered by synthetic fixtures only.
3. **A real Home Assistant (write path).** Read-only access was used to compare
   states. Not verified: that the dashboard renders and the four custom cards
   are installed, and that the one out-of-range helper
   (`energy_vaste_leveringskosten_stroom`, max 100) is widened before a write.
4. **The Home view's cost sensors.** Their formulas were inferred exactly from
   live states (section 0.2), but the definitions are not in this repository.

## 7. Reproduce locally

```bash
python3 essent_scraper/tools/selftest.py                     # offline checks
python3 essent_scraper/tools/preview.py --demo \
        -m homeassistant/essent_mapping.example.yaml         # 11 writes
cd essent_scraper && python3 -m py_compile app/*.py tools/*.py
docker build -t essent-scraper:dev essent_scraper
```

The mock API and discovery suites are integration harnesses: they run a local
aiohttp server and drive the built image with `--network none`.

## 8. On remote access

Not required, and not requested. A long-lived token or an exposed instance in
a chat is a larger risk than the verification it would buy: the login happens
on your hardware behind your IP either way, and level 4.2 covers page-text
questions without credentials.
