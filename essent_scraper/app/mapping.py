"""Mapping file parsing: entities, constants and derived formulas.

Kept free of aiohttp/Playwright imports so the preview tool can use it
without the add-on's runtime dependencies.
"""

from __future__ import annotations

import logging
from pathlib import Path
from typing import Any

import yaml

log = logging.getLogger("essent.mapping")

DEFAULT_MAPPING = """\
# Essent -> Home Assistant input_number mapping.
#
# Keys on the left are produced by the parser and shown in the add-on UI
# after a discovery run. Map them to input_number helpers.
#
# Essent quotes prices excl. btw when the page toggle says "ExcludeVAT", so
# those keys end in _excl. Multiply by 1.21 for consumer prices.
#
# Example:
#   entities:
#     stroom_normaal_excl: input_number.ha_energy_all_in_dubbeltarief_piek_stroom
#
# You can also compute a value from several keys:
#   derived:
#     all_in_piek:
#       entity: input_number.ha_energy_all_in_dubbeltarief_piek_stroom
#       formula: "round(stroom_normaal_excl * 1.21, 5)"

entities: {}
"""

ALLOWED_DOMAINS = ("input_number.", "number.")


def ensure_mapping(path: Path) -> None:
    if path.exists():
        return
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(DEFAULT_MAPPING, encoding="utf-8")
    log.info("Created default mapping file at %s", path)


def read(path: Path) -> dict:
    ensure_mapping(path)
    try:
        data = yaml.safe_load(path.read_text(encoding="utf-8")) or {}
    except (OSError, yaml.YAMLError) as exc:
        log.error("Could not read mapping file %s: %s", path, exc)
        return {}
    return data if isinstance(data, dict) else {}


def entity_ok(entity: Any, key: str) -> str | None:
    if not isinstance(entity, str):
        return None
    entity = entity.strip()
    if not entity:
        return None
    if not entity.startswith(ALLOWED_DOMAINS):
        log.warning(
            "Ignoring %s -> %s (not an input_number/number entity)", key, entity
        )
        return None
    return entity


def load_mapping(path: Path) -> dict[str, str]:
    data = read(path)
    entities = data.get("entities")
    if not isinstance(entities, dict):
        return {}

    clean: dict[str, str] = {}
    for key, entity in entities.items():
        resolved = entity_ok(entity, key)
        if resolved:
            clean[str(key)] = resolved
    return clean


def load_derived(path: Path) -> dict[str, dict[str, Any]]:
    data = read(path)
    derived = data.get("derived")
    if not isinstance(derived, dict):
        return {}

    clean: dict[str, dict[str, Any]] = {}
    for key, spec in derived.items():
        if not isinstance(spec, dict):
            log.warning("Ignoring derived %s (expected entity + formula)", key)
            continue
        entity = entity_ok(spec.get("entity"), key)
        expression = str(spec.get("formula") or "").strip()
        if not entity or not expression:
            log.warning("Ignoring derived %s (missing entity or formula)", key)
            continue
        clean[str(key)] = {
            "entity": entity,
            "formula": expression,
            "optional": bool(spec.get("optional", False)),
        }
    return clean


def load_constants(path: Path) -> dict[str, float]:
    data = read(path)
    constants = data.get("constants")
    if not isinstance(constants, dict):
        return {}

    clean: dict[str, float] = {}
    for name, value in constants.items():
        try:
            clean[str(name)] = float(value)
        except (TypeError, ValueError):
            log.warning("Ignoring constant %s (not a number): %r", name, value)
    return clean
