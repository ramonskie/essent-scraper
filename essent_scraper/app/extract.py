"""Turn captured page text / JSON into named tariff values.

The parser is deliberately heuristic: the Mijn Essent frontend is a private
application and its JSON shape can change at any time. Every candidate keeps
the surrounding context so a wrong guess is easy to spot in the add-on UI.

The rules below were written against the real "Tarieven stroom" page, which
looks like this (VAT toggle set to ExcludeVAT)::

    Tarieven stroom
    Totaal elektriciteit Normaaltarief (1 t/m 2.900 kWh)
    € 0,28000/kWh
    Variabele leveringskosten Normaaltarief
    € 0,18000/kWh
    Teruglevering boven verbruik (geen btw)
    - € 0,16000/kWh
    Vaste leveringskosten (€ 120,00/jaar)
    € 0,32877/dag
    Netbeheerkosten
    voor Liander N.V. : Capaciteitstarief ... (€ 420,00/jaar)
    € 1,15068/dag
    Energiebelasting zone 1 (1 t/m 2.900 kWh)
    € 0,10000/kWh

Note that Essent's "Totaal" is leveringskosten + energiebelasting only; grid
fees and standing charges are quoted per day/year separately.
"""

from __future__ import annotations

import json
import re
from dataclasses import dataclass
from typing import Any, Iterable

# --------------------------------------------------------------------------
# Numbers
# --------------------------------------------------------------------------

EURO_RE = re.compile(
    r"€\s*(?P<num>\d{1,3}(?:[.\s]\d{3})*(?:[.,]\d{1,5})?)"
)
BARE_RE = re.compile(
    r"(?<![\d.,])(?P<num>\d{1,3}(?:[.\s]\d{3})*[.,]\d{2,5})(?![\d.,])"
)
# "1 t/m 2.900 kWh", "2.901 - 10.000 kWh": consumption bands, not prices.
BAND_RE = re.compile(r"\d[\d.,]*\s*(?:t/m|tot\s+en\s+met|[-–])\s*\d[\d.,]*", re.IGNORECASE)

PRICE_HINT = re.compile(
    r"tarief|prijs|kosten|leveringskosten|vastrecht|energiebelasting|"
    r"btw|teruglever|per\s+(?:kwh|m3|m³|maand|jaar|dag)",
    re.IGNORECASE,
)
UNIT_KWH = re.compile(r"kwh|kilowattuur", re.IGNORECASE)
UNIT_M3 = re.compile(r"\bm3\b|m³|kubieke\s*meter", re.IGNORECASE)
UNIT_DAY = re.compile(r"per\s+dag|/dag|dagelijks", re.IGNORECASE)
UNIT_MONTH = re.compile(r"per\s+maand|/maand|maandelijks", re.IGNORECASE)
UNIT_YEAR = re.compile(r"per\s+jaar|/jaar|jaarlijks", re.IGNORECASE)
UNIT_PERCENT = re.compile(r"\d\s*%")

INCL_BTW = re.compile(r"incl\.?\s*btw|inclusief\s*btw|include\s*vat", re.IGNORECASE)
EXCL_BTW = re.compile(
    r"excl\.?\s*btw|exclusief\s*btw|exclude\s*vat|geen\s*btw", re.IGNORECASE
)


def parse_number(raw: str) -> float | None:
    """Parse Dutch formatted numbers: 0,27123 / 1.234,56 / 0.27123."""
    text = (raw or "").strip().replace("\u00a0", "").replace(" ", "")
    if not text:
        return None
    if "," in text:
        text = text.replace(".", "").replace(",", ".")
    try:
        return float(text)
    except ValueError:
        return None


def detect_unit(context: str) -> str | None:
    if UNIT_KWH.search(context):
        return "kWh"
    if UNIT_M3.search(context):
        return "m3"
    if UNIT_DAY.search(context):
        return "day"
    if UNIT_MONTH.search(context):
        return "month"
    if UNIT_YEAR.search(context):
        return "year"
    if UNIT_PERCENT.search(context):
        return "percent"
    return None


_IMMEDIATE_UNITS = (
    (re.compile(r"^\s*/\s*kwh\b", re.IGNORECASE), "kWh"),
    (re.compile(r"^\s*/\s*m\s*3\b", re.IGNORECASE), "m3"),
    (re.compile(r"^\s*/\s*m³", re.IGNORECASE), "m3"),
    (re.compile(r"^\s*/\s*dag\b", re.IGNORECASE), "day"),
    (re.compile(r"^\s*/\s*jaar\b", re.IGNORECASE), "year"),
    (re.compile(r"^\s*/\s*maand\b", re.IGNORECASE), "month"),
    (re.compile(r"^\s*%"), "percent"),
)


def unit_after(line: str, match: re.Match) -> str | None:
    """Unit written directly behind an amount ("/jaar", "/kWh", "%").

    A grid-fee line can mention "10 m3/uur" in its description while the
    amount itself is quoted per year, so line-wide unit detection is not
    trustworthy.
    """
    tail = line[match.end() : match.end() + 16]
    for pattern, unit in _IMMEDIATE_UNITS:
        if pattern.match(tail):
            return unit
    return None


# --------------------------------------------------------------------------
# Naming
# --------------------------------------------------------------------------

TARIFF_DAL = re.compile(r"(?<![a-z])(?:dal|nacht|off.?peak)", re.IGNORECASE)
TARIFF_PEAK = re.compile(r"(?<![a-z])normaal|(?<![a-z])piek|\bpeak", re.IGNORECASE)
TARIFF_SINGLE = re.compile(
    r"enkelvoudig|één\s*tarief|een\s*tarief|vast\s*tarief|single", re.IGNORECASE
)

# Keys that are quoted per day/month/year and therefore get a period suffix.
PERIODIC_KEYS = {
    "vast_stroom",
    "vast_gas",
    "netbeheer_stroom",
    "netbeheer_gas",
    "terugleverkosten",
    "vermindering_eb",
}

PERIOD_SUFFIX = {"day": "dag", "month": "maand", "year": "jaar"}


def _tariff_kind(context: str) -> str | None:
    if TARIFF_DAL.search(context):
        return "dal"
    if TARIFF_SINGLE.search(context):
        return "enkelvoudig"
    if TARIFF_PEAK.search(context):
        return "normaal"
    return None


def canonical_key(context: str) -> str | None:
    """Map a text/JSON context to a stable tariff key."""
    c = re.sub(r"\s+", " ", context.lower())

    has_kwh = bool(UNIT_KWH.search(c))
    has_m3 = bool(UNIT_M3.search(c))
    has_gas = bool(re.search(r"\bgas\b", c))
    has_power = bool(re.search(r"stroom|elektra|elektriciteit", c)) or (
        has_kwh and not has_gas
    )
    commodity = "gas" if (has_gas and not has_power) else "stroom" if has_power else None

    # Feed-in is checked first: the wording overlaps with everything else.
    if re.search(r"terugleververgoeding", c):
        return "terugleververgoeding_2027" if "2027" in c else "terugleververgoeding"
    if re.search(r"terugleverkosten", c):
        return "terugleverkosten"
    if re.search(r"teruglever|teruggelever|salder", c):
        return "teruglevering"

    if re.search(r"korting|zaakvoordeel", c):
        return "korting_zaakvoordeel" if "zaakvoordeel" in c else "korting"

    if re.search(r"vermindering", c):
        return "vermindering_eb"

    if re.search(r"energiebelasting|energie\s*belasting", c):
        if commodity == "gas":
            return "eb_gas"
        if commodity == "stroom":
            return "eb_stroom"

    if re.search(r"netbeheer|netkosten|transporttarief", c):
        if commodity == "gas":
            return "netbeheer_gas"
        if commodity == "stroom":
            return "netbeheer_stroom"

    if re.search(r"vaste\s+leveringskosten|vastrecht|abonnementskosten", c):
        if commodity == "gas":
            return "vast_gas"
        if commodity == "stroom":
            return "vast_stroom"

    # Variable supply rates: "Variabele leveringskosten Normaaltarief",
    # "Leveringstarief" (gas).
    if re.search(r"variabele\s+leveringskosten|leveringstarief|leveringskosten", c):
        if commodity == "gas":
            return "gas_levering"
        if commodity == "stroom":
            kind = _tariff_kind(c)
            return f"stroom_{kind}_levering" if kind else "stroom_levering"

    # "Totaal elektriciteit Normaaltarief": supply + energy tax, per kWh.
    if re.search(r"\btotaal\b|totaalprijs|all.?in", c):
        if commodity == "gas":
            return "gas"
        if commodity == "stroom":
            kind = _tariff_kind(c)
            return f"stroom_{kind}" if kind else "stroom"

    if commodity == "gas":
        return "gas"

    if commodity == "stroom":
        kind = _tariff_kind(c)
        return f"stroom_{kind}" if kind else "stroom"

    if re.search(r"\bbtw\b", c):
        return "btw"

    return None


def with_period(key: str, unit: str | None) -> str:
    suffix = PERIOD_SUFFIX.get(unit or "")
    if key in PERIODIC_KEYS and suffix:
        return f"{key}_{suffix}"
    return key


def btw_qualifier(context: str) -> str | None:
    if EXCL_BTW.search(context):
        return "excl"
    if INCL_BTW.search(context):
        return "incl"
    return None


def page_btw_default(text: str) -> str | None:
    """VAT state of the whole page, from the IncludeVAT/ExcludeVAT toggle.

    If both labels are present we cannot tell which one is selected, so the
    answer is "unknown" rather than a guess.
    """
    head = text[:4000]
    excl = bool(re.search(r"exclude\s*vat|exclusief\s*btw", head, re.IGNORECASE))
    incl = bool(re.search(r"include\s*vat|inclusief\s*btw", head, re.IGNORECASE))
    if excl and not incl:
        return "excl"
    if incl and not excl:
        return "incl"
    return None


# --------------------------------------------------------------------------
# Candidates
# --------------------------------------------------------------------------

@dataclass
class Candidate:
    key: str
    value: float
    unit: str | None
    context: str
    source: str
    confidence: int = 0
    btw: str | None = None
    path: str | None = None

    def as_dict(self) -> dict[str, Any]:
        return {
            "key": self.key,
            "value": self.value,
            "unit": self.unit,
            "btw": self.btw,
            "confidence": self.confidence,
            "source": self.source,
            "path": self.path,
            "context": self.context[:400],
        }


def _score(context: str, value: float, unit: str | None, key: str | None) -> int:
    score = 0
    if "€" in context:
        score += 2
    if unit:
        score += 2
    if key:
        score += 3
    if PRICE_HINT.search(context):
        score += 1
    if abs(value) > 1000:
        score -= 4
    return score


def _contexts(text: str) -> Iterable[str]:
    """Deprecated: kept for API compatibility. Use candidates_from_text."""
    yield from ()


SECTION_BLOCKERS = re.compile(
    r"\btotaal\b|leveringskosten|leveringstarief|energiebelasting|netbeheer|"
    r"\bvaste\b|variabele|\btarief\b|teruglever|korting|belasting|zone",
    re.IGNORECASE,
)
HEADER_MAX_LEN = 60


def _section_of(line: str) -> str | None:
    """Commodity of a section header line, or None."""
    if len(line) > HEADER_MAX_LEN or re.search(r"\d", line):
        return None
    if SECTION_BLOCKERS.search(line):
        return None
    if re.search(r"\bstroom\b|elektriciteit|elektra", line, re.IGNORECASE):
        return "stroom"
    if re.search(r"\bgas\b", line, re.IGNORECASE):
        return "gas"
    return None


def _line_amounts(line: str) -> list[re.Match]:
    matches = list(EURO_RE.finditer(line))
    if matches:
        return matches
    if BAND_RE.search(line):
        return []
    return list(BARE_RE.finditer(line))


def _is_negative(line: str, match: re.Match) -> bool:
    prefix = line[max(0, match.start() - 3) : match.start()]
    return "-" in prefix or "−" in prefix


def _label_before(line: str, match: re.Match) -> bool:
    """True when text before the amount is a real label, not just a unit."""
    head = line[: match.start()]
    letters = re.sub(r"[^A-Za-zÀ-ÿ]", "", head)
    return len(letters) >= 3


def candidates_from_text(
    text: str, source: str = "page", assume_btw: str | None = None
) -> list[Candidate]:
    """Parse visible page text.

    Context is built per amount, not per page block: a page contains several
    tariffs and a block-wide context would smear "normaal" onto the gas price.
    Section headers (Stroom/Gas) are carried forward so "Vaste
    leveringskosten" can be attributed to the right commodity.
    """
    lines = [re.sub(r"\s+", " ", line).strip() for line in text.splitlines()]
    lines = [line for line in lines if line]

    default_btw = assume_btw or page_btw_default(text)

    found: list[Candidate] = []
    section = ""
    labels: list[str] = []

    for index, line in enumerate(lines):
        section_here = _section_of(line)
        if section_here:
            section = section_here
            labels = []
            continue

        amounts = _line_amounts(line)
        has_amount = bool(amounts)

        if not has_amount:
            labels.append(line)
            labels = labels[-3:]
            continue

        next_line = lines[index + 1] if index + 1 < len(lines) else ""
        extra = ""
        if amounts and not unit_after(line, amounts[0]) and detect_unit(next_line):
            extra = next_line

        context = " | ".join(part for part in [section, *labels, line, extra] if part)
        key = canonical_key(context)
        fallback_unit = detect_unit(context)
        qualifier = btw_qualifier(context) or default_btw

        for match in amounts:
            value = parse_number(match.group("num"))
            if value is None:
                continue
            if _is_negative(line, match):
                value = -value

            unit = unit_after(line, match) or fallback_unit
            name = key or "unclassified"
            if name != "unclassified":
                name = with_period(name, unit)
                if qualifier == "excl" and unit != "percent":
                    name = f"{name}_excl"

            found.append(
                Candidate(
                    key=name,
                    value=round(value, 6),
                    unit=unit,
                    context=context,
                    source=source,
                    confidence=_score(context, value, unit, key),
                    btw=qualifier,
                )
            )

        # A line that carries both a label and an amount ("Vaste
        # leveringskosten (€ 120,00/jaar)") describes the *next* line too, so
        # the accumulated labels are kept instead of replaced.
        labels = (labels + [line])[-3:] if amounts and _label_before(line, amounts[0]) else []

    return found


# --------------------------------------------------------------------------
# JSON walk
# --------------------------------------------------------------------------

PRICEY_KEY = re.compile(
    r"price|prijs|tarief|tariff|rate|kosten|cost|amount|bedrag|unitprice|"
    r"leveringskosten|vastrecht|energybelasting|energiebelasting",
    re.IGNORECASE,
)


def _json_context(path: tuple[str, ...], siblings: dict[str, Any]) -> str:
    parts: list[str] = [str(p) for p in path[-3:]]
    for key, value in list(siblings.items())[:8]:
        if isinstance(value, (str, int, float)) and not isinstance(value, bool):
            parts.append(f"{key} {value}")
    return " | ".join(parts)


def candidates_from_json(
    obj: Any, source: str = "json", assume_btw: str | None = None
) -> list[Candidate]:
    found: list[Candidate] = []

    def walk(node: Any, path: tuple[str, ...]) -> None:
        if isinstance(node, dict):
            for key, value in node.items():
                if isinstance(value, (dict, list)):
                    walk(value, path + (str(key),))
                elif isinstance(value, bool) or value is None:
                    continue
                elif isinstance(value, (int, float)) or (
                    isinstance(value, str) and re.fullmatch(r"-?\d+(?:[.,]\d+)?", value.strip())
                ):
                    number = (
                        float(value)
                        if isinstance(value, (int, float))
                        else parse_number(value)
                    )
                    if number is None:
                        continue
                    context = _json_context(path + (str(key),), node)
                    if not (PRICEY_KEY.search(context) or canonical_key(context)):
                        continue
                    key_name = canonical_key(context)
                    unit = detect_unit(context)
                    qualifier = btw_qualifier(context) or assume_btw
                    name = key_name or "unclassified"
                    if name != "unclassified":
                        name = with_period(name, unit)
                        if qualifier == "excl":
                            name = f"{name}_excl"
                    found.append(
                        Candidate(
                            key=name,
                            value=round(number, 6),
                            unit=unit,
                            context=context,
                            source=source,
                            confidence=_score(context, number, unit, key_name),
                            btw=qualifier,
                            path=".".join(path + (str(key),)),
                        )
                    )
        elif isinstance(node, list):
            for index, item in enumerate(node[:200]):
                walk(item, path + (f"[{index}]",))

    walk(obj, ())
    return found


# --------------------------------------------------------------------------
# Mijn Essent tariff endpoint
# --------------------------------------------------------------------------
#
# The tariff page asks the SPA for:
#
#   /api/contracting/changecontract/tariffs/v1
#
# and it answers with the exact structure the page renders: descriptions,
# unit prices, units and yearly amounts. That is a better source than the
# visible text: no layout guesses, no scrolling, no VAT-toggle ambiguity (the
# amounts are excl. btw).

UNIT_BY_MEASUREMENT = {
    "/kwh": "kWh",
    "/m3": "m3",
    "/dag": "day",
    "/maand": "month",
    "/jaar": "year",
    "%": "percent",
}

TARIFF_ENDPOINT = re.compile(r"changecontract/tariffs", re.IGNORECASE)
COMMODITY = {"electricity": "stroom", "gas": "gas"}


def is_tariff_payload(obj: Any) -> bool:
    return (
        isinstance(obj, dict)
        and isinstance(obj.get("payload"), dict)
        and isinstance(obj["payload"].get("price_costs_per_connection"), list)
    )


def _measure(raw: Any) -> str | None:
    return UNIT_BY_MEASUREMENT.get(str(raw or "").strip().lower())


def _tariff_candidate(
    description: str,
    value: Any,
    measurement: Any,
    commodity: str,
    source: str,
    path: str,
    confidence: int = 10,
) -> Candidate | None:
    try:
        number = float(value)
    except (TypeError, ValueError):
        return None

    unit = _measure(measurement)
    if unit is None:
        return None

    context = f"{commodity} | {description} | {measurement}"
    key = canonical_key(context)
    if not key:
        return None

    name = with_period(key, unit)
    qualifier = None if unit == "percent" else "excl"
    if qualifier == "excl":
        name = f"{name}_excl"

    if re.search(r"\b1\s*t/m\b", description):
        confidence += 2
    elif re.search(r"\b(?:2\.901|1\.001)\s*t/m\b", description):
        confidence -= 2

    return Candidate(
        key=name,
        value=round(number, 6),
        unit=unit,
        context=context,
        source=source,
        confidence=confidence,
        btw=qualifier,
        path=path,
    )


def candidates_from_tariff_payload(
    obj: dict[str, Any], source: str = "tariffs"
) -> list[Candidate]:
    found: list[Candidate] = []
    connections = obj.get("payload", {}).get("price_costs_per_connection") or []

    for c_index, connection in enumerate(connections):
        if not isinstance(connection, dict):
            continue
        commodity = COMMODITY.get(str(connection.get("energy_type", "")).lower())
        if commodity is None:
            continue

        for p_index, period in enumerate(connection.get("price_periods") or []):
            if not isinstance(period, dict):
                continue
            base = f"payload.price_costs_per_connection[{c_index}].price_periods[{p_index}]"

            for index, row in enumerate(period.get("total_consumption_price") or []):
                if not isinstance(row, dict):
                    continue
                candidate = _tariff_candidate(
                    str(row.get("description", "")),
                    row.get("amount"),
                    row.get("unit_of_measurement"),
                    commodity,
                    source,
                    f"{base}.total_consumption_price[{index}]",
                    confidence=12,
                )
                if candidate:
                    found.append(candidate)

            for g_index, group in enumerate(period.get("price_groups") or []):
                if not isinstance(group, dict):
                    continue
                group_name = str(group.get("description", ""))
                for index, row in enumerate(group.get("prices") or []):
                    if not isinstance(row, dict):
                        continue
                    description = str(row.get("description", ""))
                    label = f"{group_name} {description}".strip()
                    path = f"{base}.price_groups[{g_index}].prices[{index}]"
                    measurement = str(row.get("unit_of_measurement", "")).lower()

                    unit_price = _tariff_candidate(
                        label,
                        row.get("unit_price"),
                        measurement,
                        commodity,
                        source,
                        f"{path}.unit_price",
                    )
                    if unit_price:
                        found.append(unit_price)

                    # A /dag price also has the annual total; a /kWh estimate
                    # does not (it depends on consumption, not on the tariff).
                    if measurement == "/dag" and row.get("yearly_amount") is not None:
                        yearly = _tariff_candidate(
                            label,
                            row.get("yearly_amount"),
                            "/jaar",
                            commodity,
                            source,
                            f"{path}.yearly_amount",
                        )
                        if yearly:
                            found.append(yearly)

    return found


# --------------------------------------------------------------------------
# Aggregate
# --------------------------------------------------------------------------

def dedupe(candidates: list[Candidate]) -> list[Candidate]:
    best: dict[tuple[str, float, str | None], Candidate] = {}
    for candidate in candidates:
        key = (candidate.key, candidate.value, candidate.unit)
        current = best.get(key)
        if current is None or candidate.confidence > current.confidence:
            best[key] = candidate
    return sorted(
        best.values(),
        key=lambda c: (-c.confidence, c.key, c.value),
    )


def choose(candidates: list[Candidate]) -> dict[str, dict[str, Any]]:
    """Pick one value per key. Prefers confidence, then incl. btw."""
    by_key: dict[str, list[Candidate]] = {}
    for candidate in candidates:
        if candidate.key == "unclassified":
            continue
        by_key.setdefault(candidate.key, []).append(candidate)

    chosen: dict[str, dict[str, Any]] = {}
    for key, options in by_key.items():
        options.sort(
            key=lambda c: (
                c.confidence,
                1 if c.btw == "incl" else 0,
                -abs(c.value),
            ),
            reverse=True,
        )
        winner = options[0]
        chosen[key] = {
            "value": winner.value,
            "unit": winner.unit,
            "btw": winner.btw,
            "confidence": winner.confidence,
            "source": winner.source,
            "context": winner.context[:300],
            "alternatives": [
                {"value": c.value, "unit": c.unit, "confidence": c.confidence,
                 "source": c.source, "context": c.context[:200]}
                for c in options[1:6]
            ],
        }
    return chosen


def extract(
    pages: list[dict[str, Any]],
    responses: list[dict[str, Any]],
    assume_btw: str | None = None,
) -> dict[str, Any]:
    candidates: list[Candidate] = []

    # The tariff endpoint is authoritative: it carries descriptions, units and
    # yearly amounts, all excl. btw. When it is present, ignore page text and
    # the generic JSON walk, which otherwise pick up dashboard noise.
    for response in responses:
        payload = response.get("json")
        if payload is not None and is_tariff_payload(payload):
            candidates.extend(
                candidates_from_tariff_payload(payload, source=response.get("url", "tariffs"))
            )

    if not candidates:
        for page in pages:
            text = page.get("text") or ""
            if text:
                candidates.extend(
                    candidates_from_text(
                        text, source=page.get("url", "page"), assume_btw=assume_btw
                    )
                )

        for response in responses:
            payload = response.get("json")
            if payload is not None:
                candidates.extend(
                    candidates_from_json(
                        payload, source=response.get("url", "json"), assume_btw=assume_btw
                    )
                )

    unique = dedupe(candidates)
    return {
        "values": choose(unique),
        "candidates": [c.as_dict() for c in unique],
        "counts": {
            "candidates": len(unique),
            "classified": len([c for c in unique if c.key != "unclassified"]),
        },
    }


def dump(result: dict[str, Any]) -> str:
    return json.dumps(result, ensure_ascii=False, indent=2)
