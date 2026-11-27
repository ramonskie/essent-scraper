"""Offline checks for the heuristic tariff parser and the formula evaluator.

Run from the repository root:

    python3 essent_scraper/tools/selftest.py

No dependencies beyond the standard library.

The two fixtures mimic the real "Tarieven stroom" / "Tarieven gas" layout
(VAT toggle: ExcludeVAT) with **synthetic** rates. They are internally
consistent — Totaal = leveringskosten + energiebelasting, yearly amounts
divide into the daily ones — so the tests still exercise the arithmetic
without containing anyone's actual contract.
"""

from __future__ import annotations

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from app import extract, formula, settings  # noqa: E402
from datetime import datetime  # noqa: E402

# --- realistic page layout, synthetic numbers ----------------------------
#
#   stroom: 0,18 + 0,10 = 0,28   gas: 0,70 + 0,65 = 1,35
#   120,00 / 365 = 0,32877       420,00 / 365 = 1,15068
#    72,00 / 365 = 0,19726       240,00 / 365 = 0,65753

STROOM = """Tarieven stroom
ExcludeVAT
Totaal
Totaal elektriciteit Normaaltarief (1 t/m 2.900 kWh)
€ 0,28000/kWh
Totaal elektriciteit Normaaltarief (2.901 t/m 10.000 kWh)
€ 0,28000/kWh
Totaal elektriciteit Daltarief (1 t/m 2.900 kWh)
€ 0,27000/kWh
Totaal elektriciteit Daltarief (2.901 t/m 10.000 kWh)
€ 0,27000/kWh
Leveringskosten elektriciteit
Variabele leveringskosten Normaaltarief
€ 0,18000/kWh
Variabele leveringskosten Daltarief
€ 0,17000/kWh
Teruglevering boven verbruik (geen btw)
- € 0,16000/kWh
Vaste leveringskosten (€ 120,00/jaar)
€ 0,32877/dag
Terugleverkosten 2.251 t/m 2.500 kWh
€ 0,70000/dag
Terugleververgoeding vanaf 01-01-2027 (geen btw)
- € 0,12000/kWh
Terugleverkosten vanaf 01-01-2027
€ 0,03000/kWh
Korting Zaakvoordeel
7,50%
Netbeheerkosten
voor Liander N.V. : Capaciteitstarief t/m 3 x 25A of t/m 1 x 80A (€ 420,00/jaar)
€ 1,15068/dag
Belasting en toeslagen
Energiebelasting zone 1 (1 t/m 2.900 kWh)
€ 0,10000/kWh
Energiebelasting zone 2 (2.901 t/m 10.000 kWh)
€ 0,10000/kWh
"""

GAS = """Tarieven gas
ExcludeVAT
Totaal
Totaal tarief gas (1 t/m 1.000 m3)
€ 1,35000/m3
Totaal tarief gas (1.001 t/m 170.000 m3)
€ 1,35000/m3
Leveringskosten gas
Variabele leveringskosten (G1/gasregio 01)
€ 0,70000/m3
Vaste leveringskosten (€ 72,00/jaar)
€ 0,19726/dag
Netbeheerkosten
voor Liander N.V. : Capaciteitstarief t/m 10 m3/uur, stand.jaarv. 500-4.000 m3 (€ 240,00/jaar)
€ 0,65753/dag
Belasting en toeslagen
Energiebelasting zone 1 (1 t/m 1.000 m3)
€ 0,65000/m3
Energiebelasting zone 2 (1.001 t/m 170.000 m3)
€ 0,65000/m3
"""

# --- other shapes the parser must survive -------------------------------

MONTHLY = """
Stroom
Enkelvoudig tarief
€ 0,28123 per kWh
Vaste leveringskosten
€ 5,99 per maand
Energiebelasting
€ 0,10880 per kWh

Gas
Leveringstarief
€ 0,81234 per m³
Alle tarieven zijn inclusief btw.
"""

JSON_PAYLOAD = {
    "contract": {
        "tariffs": {
            "electricity": {
                "single": {"unitPrice": 0.28123, "unit": "kWh", "vat": "INCLUDED"},
                "peak": {"unitPrice": 0.30123, "unit": "kWh"},
                "offPeak": {"unitPrice": 0.25123, "unit": "kWh"},
            },
            "gas": {"unitPrice": 0.81234, "unit": "m3"},
            "standingCharge": {"amount": 5.99, "period": "month"},
        }
    }
}

# The response of /api/contracting/changecontract/tariffs/v1, in the shape the
# real site uses (descriptions, units, unit prices and yearly amounts), with
# synthetic rates.
TARIFF_PAYLOAD = {
    "payload": {
        "total_amounts": {"total_yearly_amount": 2392.46, "total_monthly_amount": 199.37},
        "price_costs_per_connection": [
            {
                "energy_type": "electricity",
                "price_periods": [
                    {
                        "proposition_description": "Groene Stroom NL - Variabel",
                        "total_consumption_price": [
                            {"description": "Totaal elektriciteit Normaaltarief (1 t/m 2.900 kWh)",
                             "unit_of_measurement": "/kWh", "amount": 0.28},
                            {"description": "Totaal elektriciteit Normaaltarief (2.901 t/m 10.000 kWh)",
                             "unit_of_measurement": "/kWh", "amount": 0.28},
                            {"description": "Totaal elektriciteit Daltarief (1 t/m 2.900 kWh)",
                             "unit_of_measurement": "/kWh", "amount": 0.27},
                        ],
                        "price_groups": [
                            {
                                "description": "Leveringskosten elektriciteit",
                                "prices": [
                                    {"description": "Variabele leveringskosten Normaaltarief",
                                     "unit_of_measurement": "/kWh", "unit_price": 0.18,
                                     "yearly_amount": 0},
                                    {"description": "Variabele leveringskosten Daltarief",
                                     "unit_of_measurement": "/kWh", "unit_price": 0.17,
                                     "yearly_amount": 166.64},
                                    {"description": "Korting Zaakvoordeel",
                                     "unit_of_measurement": "%", "unit_price": 7.5,
                                     "yearly_amount": -12.5},
                                    {"description": "Teruglevering boven verbruik (geen btw)",
                                     "unit_of_measurement": "/kWh", "unit_price": -0.16,
                                     "yearly_amount": 0},
                                    {"description": "Vaste leveringskosten",
                                     "unit_of_measurement": "/dag", "unit_price": 0.32877,
                                     "yearly_amount": 120.0},
                                    {"description": "Terugleverkosten 2251 t/m 2500 kWh",
                                     "unit_of_measurement": "/dag", "unit_price": 0.70,
                                     "yearly_amount": 255.5},
                                ],
                            },
                            {
                                "description": "Netbeheerkosten",
                                "prices": [
                                    {"description": "voor Liander N.V. : Capaciteitstarief",
                                     "unit_of_measurement": "/dag", "unit_price": 1.15068,
                                     "yearly_amount": 420.0},
                                ],
                            },
                            {
                                "description": "Belasting en toeslagen",
                                "prices": [
                                    {"description": "Energiebelasting zone 1 (1 t/m 2.900 kWh)",
                                     "unit_of_measurement": "/kWh", "unit_price": 0.10,
                                     "yearly_amount": 93.17},
                                    {"description": "Vermindering energiebelasting",
                                     "unit_of_measurement": "/dag", "unit_price": -1.40,
                                     "yearly_amount": -511.0},
                                ],
                            },
                        ],
                    }
                ],
            },
            {
                "energy_type": "gas",
                "price_periods": [
                    {
                        "proposition_description": "Gas - Variabel",
                        "total_consumption_price": [
                            {"description": "Totaal tarief gas (1 t/m 1.000 m3)",
                             "unit_of_measurement": "/m3", "amount": 1.35},
                        ],
                        "price_groups": [
                            {
                                "description": "Leveringskosten gas",
                                "prices": [
                                    {"description": "Variabele leveringskosten (G1/gasregio 01)",
                                     "unit_of_measurement": "/m3", "unit_price": 0.70,
                                     "yearly_amount": 837.97},
                                    {"description": "Vaste leveringskosten",
                                     "unit_of_measurement": "/dag", "unit_price": 0.19726,
                                     "yearly_amount": 72.0},
                                ],
                            },
                            {
                                "description": "Netbeheerkosten",
                                "prices": [
                                    {"description": "voor Liander N.V. : Capaciteitstarief",
                                     "unit_of_measurement": "/dag", "unit_price": 0.65753,
                                     "yearly_amount": 240.0},
                                ],
                            },
                            {
                                "description": "Belasting en toeslagen",
                                "prices": [
                                    {"description": "Energiebelasting zone 1 (1 t/m 1.000 m3)",
                                     "unit_of_measurement": "/m3", "unit_price": 0.65,
                                     "yearly_amount": 600.66},
                                ],
                            },
                        ],
                    }
                ],
            },
        ],
    }
}

failures = 0


def check(label: str, actual, expected, tol: float = 0.0) -> None:
    global failures
    if isinstance(expected, float) and isinstance(actual, (int, float)):
        ok = abs(actual - expected) <= tol
    else:
        ok = actual == expected
    print(("PASS " if ok else "FAIL ") + label)
    if not ok:
        failures += 1
        print(f"  expected {expected!r}")
        print(f"  actual   {actual!r}")


def value_of(values: dict, key: str):
    entry = values.get(key)
    return None if entry is None else entry["value"]


def main() -> int:
    global failures

    stroom = extract.extract([{"url": "stroom", "text": STROOM}], [])
    s = stroom["values"]
    print("stroom:", {k: v["value"] for k, v in sorted(s.items())})

    # Totaal = leveringskosten + energiebelasting, excl. btw.
    check("stroom normaal", value_of(s, "stroom_normaal_excl"), 0.28, 1e-9)
    check("stroom dal", value_of(s, "stroom_dal_excl"), 0.27, 1e-9)
    check("stroom normaal levering", value_of(s, "stroom_normaal_levering_excl"), 0.18, 1e-9)
    check("stroom dal levering", value_of(s, "stroom_dal_levering_excl"), 0.17, 1e-9)
    check("eb stroom", value_of(s, "eb_stroom_excl"), 0.10, 1e-9)
    check("teruglevering negatief", value_of(s, "teruglevering_excl"), -0.16, 1e-9)
    check(
        "terugleververgoeding 2027",
        value_of(s, "terugleververgoeding_2027_excl"),
        -0.12,
        1e-9,
    )
    check("terugleverkosten per dag", value_of(s, "terugleverkosten_dag_excl"), 0.70, 1e-9)
    check("terugleverkosten per kWh", value_of(s, "terugleverkosten_excl"), 0.03, 1e-9)
    check("vaste leveringskosten jaar", value_of(s, "vast_stroom_jaar_excl"), 120.0, 1e-9)
    check("vaste leveringskosten dag", value_of(s, "vast_stroom_dag_excl"), 0.32877, 1e-9)
    check("netbeheer stroom jaar", value_of(s, "netbeheer_stroom_jaar_excl"), 420.0, 1e-9)
    check("netbeheer stroom dag", value_of(s, "netbeheer_stroom_dag_excl"), 1.15068, 1e-9)
    check("korting zaakvoordeel", value_of(s, "korting_zaakvoordeel"), 7.5, 1e-9)

    # Consumption bands must never be mistaken for prices.
    check(
        "geen band-als-prijs",
        any(c["value"] in (2900.0, 2.9, 10000.0, 10.0) for c in stroom["candidates"]),
        False,
    )

    gas = extract.extract([{"url": "gas", "text": GAS}], [])
    g = gas["values"]
    print("gas:", {k: v["value"] for k, v in sorted(g.items())})
    check("gas totaal", value_of(g, "gas_excl"), 1.35, 1e-9)
    check("gas levering", value_of(g, "gas_levering_excl"), 0.70, 1e-9)
    check("eb gas", value_of(g, "eb_gas_excl"), 0.65, 1e-9)
    check("vaste leveringskosten gas jaar", value_of(g, "vast_gas_jaar_excl"), 72.0, 1e-9)
    check("vaste leveringskosten gas dag", value_of(g, "vast_gas_dag_excl"), 0.19726, 1e-9)
    check("netbeheer gas jaar", value_of(g, "netbeheer_gas_jaar_excl"), 240.0, 1e-9)
    check("netbeheer gas dag", value_of(g, "netbeheer_gas_dag_excl"), 0.65753, 1e-9)

    # Internal consistency of Essent's own numbers.
    check(
        "totaal = levering + eb (stroom)",
        round(value_of(s, "stroom_normaal_levering_excl") + value_of(s, "eb_stroom_excl"), 5),
        value_of(s, "stroom_normaal_excl"),
        1e-9,
    )
    check(
        "totaal = levering + eb (gas)",
        round(value_of(g, "gas_levering_excl") + value_of(g, "eb_gas_excl"), 5),
        value_of(g, "gas_excl"),
        1e-9,
    )

    older = extract.extract([{"url": "page", "text": MONTHLY}], [])
    o = older["values"]
    print("monthly:", {k: v["value"] for k, v in sorted(o.items())})
    check("enkelvoudig incl", value_of(o, "stroom_enkelvoudig"), 0.28123, 1e-9)
    check("gas leveringstarief", value_of(o, "gas_levering"), 0.81234, 1e-9)
    check("vast stroom per maand", value_of(o, "vast_stroom_maand"), 5.99, 1e-9)
    check("eb stroom incl", value_of(o, "eb_stroom"), 0.1088, 1e-9)

    js = extract.extract([], [{"url": "api", "json": JSON_PAYLOAD}])
    check("json gas", value_of(js["values"], "gas"), 0.81234, 1e-9)

    # The tariff endpoint is preferred over page text and generic JSON.
    tf = extract.extract(
        [{"url": "noise", "text": "Stroom\n€ 2,75 per maand\nGas\n€ 9,99 per maand"}],
        [{"url": "https://mijn.essent.nl/api/contracting/changecontract/tariffs/v1",
          "json": TARIFF_PAYLOAD}],
    )
    t = tf["values"]
    print("tariffs:", sorted(t))
    check("tariff stroom normaal", value_of(t, "stroom_normaal_excl"), 0.28, 1e-9)
    check("tariff stroom dal", value_of(t, "stroom_dal_excl"), 0.27, 1e-9)
    check("tariff stroom normaal levering", value_of(t, "stroom_normaal_levering_excl"), 0.18, 1e-9)
    check("tariff gas", value_of(t, "gas_excl"), 1.35, 1e-9)
    check("tariff eb stroom", value_of(t, "eb_stroom_excl"), 0.10, 1e-9)
    check("tariff eb gas", value_of(t, "eb_gas_excl"), 0.65, 1e-9)
    check("tariff teruglevering", value_of(t, "teruglevering_excl"), -0.16, 1e-9)
    check("tariff korting", value_of(t, "korting_zaakvoordeel"), 7.5, 1e-9)
    check("tariff vast stroom jaar", value_of(t, "vast_stroom_jaar_excl"), 120.0, 1e-9)
    check("tariff vast stroom dag", value_of(t, "vast_stroom_dag_excl"), 0.32877, 1e-9)
    check("tariff netbeheer stroom jaar", value_of(t, "netbeheer_stroom_jaar_excl"), 420.0, 1e-9)
    check("tariff netbeheer gas jaar", value_of(t, "netbeheer_gas_jaar_excl"), 240.0, 1e-9)
    check("tariff vast gas jaar", value_of(t, "vast_gas_jaar_excl"), 72.0, 1e-9)
    check("tariff terugleverkosten dag", value_of(t, "terugleverkosten_dag_excl"), 0.70, 1e-9)
    check("tariff vermindering dag", value_of(t, "vermindering_eb_dag_excl"), -1.40, 1e-9)
    check("tariff vermindering jaar", value_of(t, "vermindering_eb_jaar_excl"), -511.0, 1e-9)
    check(
        "tariff vermindering jaar = dag * 365",
        t["vermindering_eb_dag_excl"]["value"] * 365,
        -511.0,
        1e-6,
    )
    check("tariff ignores page noise", "stroom" not in t and "gas" not in t, True)
    check("tariff key count", len(t), 22)

    # The API quotes excl. btw. Energy tax (and its reduction) carry 21% VAT;
    # feed-in is explicitly "(geen btw)" and must not be multiplied.
    api_space = formula.namespace(t, {})
    check(
        "tariff tax reduction incl btw",
        formula.evaluate("round(vermindering_eb_jaar_excl * 1.21, 2)", api_space),
        -618.31,
        1e-9,
    )
    check(
        "tariff feed-in without btw",
        formula.evaluate("round(teruglevering_excl, 5)", api_space),
        -0.16,
        1e-9,
    )
    check(
        "tariff feed-in compensation positive",
        formula.evaluate("round(abs(teruglevering_excl), 5)", api_space),
        0.16,
        1e-9,
    )
    check(
        "tariff single-rate average",
        formula.evaluate(
            "round((stroom_normaal_excl + stroom_dal_excl) / 2 * 1.21, 5)",
            api_space,
        ),
        0.33275,
        1e-9,
    )
    check(
        "tariff gas all-in",
        formula.evaluate("round(gas_excl * 1.21, 5)", api_space),
        1.6335,
        1e-9,
    )

    # --- derived formulas ------------------------------------------------
    space = formula.namespace(s, {"netbeheer_stroom_dag_excl": 1.15068})
    check(
        "all-in piek incl btw",
        round(formula.evaluate("stroom_normaal_excl * 1.21", space), 5),
        0.3388,
        1e-9,
    )
    check(
        "all-in dal incl btw",
        round(formula.evaluate("stroom_dal_excl * 1.21", space), 5),
        0.3267,
        1e-9,
    )
    check(
        "vaste kosten per jaar incl btw",
        round(formula.evaluate("vast_stroom_jaar_excl * 1.21", space), 2),
        145.20,
        1e-9,
    )
    check(
        "netbeheer per jaar incl btw",
        round(formula.evaluate("netbeheer_stroom_jaar_excl * 1.21", space), 2),
        508.20,
        1e-9,
    )
    check("round()", formula.evaluate("round(0.123456, 4)", space), 0.1235, 1e-9)

    for bad in ("__import__('os')", "stroom_normaal_excl.bit_length()", "1/0", "x + 1"):
        try:
            formula.evaluate(bad, space)
        except formula.FormulaError:
            print("PASS rejects", bad)
        else:
            failures += 1
            print("FAIL accepted", bad)

    # --- schedule intervals ----------------------------------------------
    def scheduled(interval, run_at, now):
        return settings.next_run_at(interval, run_at, now)

    friday = datetime(2026, 11, 27, 12, 0)
    check(
        "daily before run_at stays today",
        scheduled("daily", "06:00", datetime(2026, 11, 27, 5, 0)),
        datetime(2026, 11, 27, 6, 0),
    )
    check(
        "daily after run_at moves to tomorrow",
        scheduled("daily", "06:00", friday),
        datetime(2026, 11, 28, 6, 0),
    )
    check(
        "weekly runs on Monday",
        scheduled("weekly", "06:00", friday),
        datetime(2026, 11, 30, 6, 0),
    )
    check(
        "monthly runs on the 1st",
        scheduled("monthly", "06:00", friday),
        datetime(2026, 12, 1, 6, 0),
    )
    check(
        "monthly on the 1st before run_at stays today",
        scheduled("monthly", "06:00", datetime(2026, 12, 1, 5, 0)),
        datetime(2026, 12, 1, 6, 0),
    )
    check(
        "quarterly runs on the quarter start",
        scheduled("quarterly", "06:00", friday),
        datetime(2027, 1, 1, 6, 0),
    )
    check(
        "yearly runs on 1 January",
        scheduled("yearly", "06:00", friday),
        datetime(2027, 1, 1, 6, 0),
    )
    check("off disables the schedule", scheduled("off", "06:00", friday), None)
    check(
        "unknown interval falls back to daily",
        scheduled("hourly", "06:00", friday),
        datetime(2026, 11, 28, 6, 0),
    )
    check(
        "invalid run_at falls back to 06:00",
        scheduled("daily", "25:99", friday),
        datetime(2026, 11, 28, 6, 0),
    )

    print()
    if failures:
        print(f"{failures} check(s) failed")
        return 1
    print("all checks passed")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
