# Dashboard

`energie.yaml` contains two views:

| View | What it shows | Requirements |
| --- | --- | --- |
| **Home** | Your cost overview (today/yesterday/week/month/year, gas per hour) | Four custom cards + your own `sensor.*_price` cost sensors |
| **Tarieven** | The tariffs the add-on writes | Built-in cards only; works right after the mapping |

The **Tarieven** view is the one tied to this add-on. The **Home** view is the
design you already use; it reads cost sensors, not tariffs, so it only works
once something produces those sensors.

## Required custom cards (Home view only)

Install through HACS → Frontend:

| Card | HACS repository |
| --- | --- |
| `custom:stack-in-card` | `custom-cards/stack-in-card` |
| `custom:gap-card` | `NRG-Cards/Gap-Card` (or `gap-card` in HACS) |
| `custom:mini-graph-card` | `kalkih/mini-graph-card` |
| `card_mod` | `thomasloven/lovelace-card-mod` |

The **Tarieven** view needs none of these.

## Install

### Option A — add as a view to an existing dashboard

1. Open the dashboard → ⋮ → **Edit dashboard** → ⋮ → **Raw configuration
   editor**.
2. Copy the block under `views:` from `energie.yaml` and paste it under the
   existing `views:` list (keep the 2-space indentation).
3. Save.

### Option B — standalone YAML dashboard

1. Copy `energie.yaml` to `/config/dashboards/energie.yaml`.
2. Register it in `configuration.yaml`:

   ```yaml
   lovelace:
     dashboards:
       energie:
         mode: yaml
         title: Energie
         icon: mdi:lightning-bolt
         show_in_sidebar: true
         filename: dashboards/energie.yaml
   ```

3. Restart Home Assistant.

### Option C — only the tariff view

If you do not use the custom cards, paste just the `Tarieven` block. It has no
dependencies.

## Entity contract — Home view

The Home view expects these entities to exist. They are **costs**, not
tariffs, so the add-on does not create them.

| Entity | Meaning |
| --- | --- |
| `sensor.electricity_meter_energieverbruik_w` | Current electricity draw (W) |
| `sensor.hourly_gas` | Gas per hour (m³) |
| `sensor.average_energy_day` | Average electricity cost per day |
| `sensor.average_gas_day` | Average gas cost per day |
| `sensor.today_energy_price` / `sensor.today_gas_price` | Cost today |
| `sensor.yesterday_energy_price` / `_gas_price` | Cost yesterday |
| `sensor.week_energy_price` / `_gas_price` | Cost this week |
| `sensor.last_week_energy_price` / `_gas_price` | Cost last week |
| `sensor.month_energy_price` / `_gas_price` | Cost this month |
| `sensor.last_month_energy_price` / `_gas_price` | Cost last month |
| `sensor.year_energy_price` / `_gas_price` | Cost this year |
| `sensor.last_year_energy_price` / `_gas_price` | Cost last year |

If a row shows *Entity not available*, that sensor has a different name in your
setup — rename it in the card, or change the sensor's `entity_id`.

## Entity contract — Tarieven view

All of these are produced by this add-on:

- `homeassistant/essent_mapping.example.yaml` → eleven `derived` formulas
  writing into your existing helpers:

  | Entity | Written by |
  | --- | --- |
  | `ha_energy_all_in_dubbeltarief_piek_stroom` | `round(stroom_normaal_excl * 1.21, 5)` |
  | `ha_energy_all_in_dubbeltarief_dal_stroom` | `round(stroom_dal_excl * 1.21, 5)` |
  | `ha_energy_all_in_enkeltarief_gas` | `round(gas_excl * 1.21, 5)` |
  | `ha_energy_teruglevering_all_in_enkeltarief_stroom` | `round(abs(teruglevering_excl), 5)` — no btw |
  | `energy_vaste_leveringskosten_stroom` | `round(vast_stroom_jaar_excl * 1.21, 2)` |
  | `energy_vaste_leveringskosten_gas` | `round(vast_gas_jaar_excl * 1.21, 2)` |
  | `energy_netbeheerkosten_stroom` | `round(netbeheer_stroom_jaar_excl * 1.21, 2)` |
  | `energy_netbeheerkosten_gas` | `round(netbeheer_gas_jaar_excl * 1.21, 2)` |
  | `energy_all_in_enkeltarief_stroom` | `round((stroom_normaal_excl + stroom_dal_excl) / 2 * 1.21, 5)` |
  | `energy_all_in_enkeltarief_gas` | `round(gas_excl * 1.21, 5)` |
  | `energy_vermindering_energiebelasting_stroom` | `round(vermindering_eb_jaar_excl * 1.21, 2)` |

The Tarieven view displays 9 of these. The two `energy_all_in_enkeltarief_*`
helpers are also used by the **Home view cost sensors**:

```
electricity = daily_energy × energy_all_in_enkeltarief_stroom
              + (vaste_stroom + netbeheer_stroom + vermindering_stroom) / 365
gas         = daily_gas × energy_all_in_enkeltarief_gas
              + (vaste_gas + netbeheer_gas) / 365
```

That formula was confirmed against the live instance: the annual totals
reproduce exactly. The feed-in helper is display-only; the cost sensors do not
use it.

`energy_vermindering_energiebelasting_stroom` holds the annual credit incl. btw
(2026: −628,96). It comes from the tariff API; the page fallback cannot supply
it, so the mapping marks that entry `optional: true`. Give the helper a range
that allows the negative value (for example `min: -1000`, `max: 0`).

Check the ranges of your existing helpers before the first real write. If a
helper's `max` is below the new value (the synthetic fixture alone needs
`max ≥ 145,20` for the standing charge), the add-on reports it as an error;
raise it (for example to `max: 200`). The feed-in helper is written as a
positive compensation, so its existing `min: 0` is fine.
