"""Render extraction + mapping results as plain text.

Shared by the CLI (tools/preview.py) and the add-on's /api/preview endpoint,
so both show byte-identical output.
"""

from __future__ import annotations

from pathlib import Path
from typing import Any

from . import formula
from . import mapping as mapping_mod


def render_values(values: dict[str, dict[str, Any]]) -> str:
    if not values:
        return "Geen tarieven herkend. Zijn de bedragen opgemaakt als € 0,12345/kWh?"

    width = max(len(key) for key in values)
    lines = [
        f"{'KEY'.ljust(width)}  {'VALUE':>12}  {'UNIT':<7} {'BTW':<5} CONF",
        f"{'-' * width}  {'-' * 12}  {'-' * 7} {'-' * 5} ----",
    ]
    for key in sorted(values):
        entry = values[key]
        lines.append(
            f"{key.ljust(width)}  {entry['value']:>12.5f}  "
            f"{(entry.get('unit') or '-'):<7} {(entry.get('btw') or '-'):<5} "
            f"{entry.get('confidence', 0)}"
        )
    return "\n".join(lines)


def render_push(
    values: dict[str, dict[str, Any]],
    mapping: dict[str, str],
    derived: dict[str, dict[str, Any]],
    constants: dict[str, float],
) -> str:
    if not mapping and not derived:
        return "Geen mapping opgegeven; er zou niets weggeschreven worden."

    space = formula.namespace(values, constants)
    rows: list[tuple[str, str, str, str]] = []
    problems: list[tuple[str, str]] = []

    for key, entity in mapping.items():
        entry = values.get(key)
        if not entry or entry.get("value") is None:
            problems.append((key, "key niet gevonden op deze pagina"))
            continue
        rows.append((entity, f"{entry['value']:.6f}", "direct", key))

    for key, spec in derived.items():
        try:
            value = formula.evaluate(spec["formula"], space)
        except formula.FormulaError as exc:
            # Optional entries depend on the API-only tax reduction; a page
            # capture cannot supply it, so a missing key is expected there.
            if not spec.get("optional"):
                problems.append((key, str(exc)))
            continue
        rows.append((spec["entity"], f"{value:.6f}", "derived", spec["formula"]))

    parts: list[str] = []
    if rows:
        width = max(len(entity) for entity, *_ in rows)
        parts.append(f"ZOU WEGSCHRIJVEN ({len(rows)})")
        parts.append(f"{'ENTITY'.ljust(width)}  {'VALUE':>12}  SOURCE")
        parts.append(f"{'-' * width}  {'-' * 12}  ------")
        for entity, value, origin, note in rows:
            parts.append(f"{entity.ljust(width)}  {value:>12}  {origin:<7} {note}")

    if problems:
        parts.append(f"OVERGESLAGEN ({len(problems)})")
        for key, reason in problems:
            parts.append(f"  {key}: {reason}")

    return "\n".join(parts)


def render(
    result: dict[str, Any],
    mapping_path: Path | None = None,
) -> str:
    """Full report: counts, extracted values, and the writes that would follow."""
    counts = result.get("counts", {})
    parts = [
        f"kandidaten: {counts.get('candidates', 0)}  "
        f"geclassificeerd: {counts.get('classified', 0)}",
        "",
        render_values(result.get("values", {})),
    ]

    if mapping_path is not None:
        parts += [
            "",
            render_push(
                result.get("values", {}),
                mapping_mod.load_mapping(mapping_path),
                mapping_mod.load_derived(mapping_path),
                mapping_mod.load_constants(mapping_path),
            ),
        ]

    return "\n".join(parts)
