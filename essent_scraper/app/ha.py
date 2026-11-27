"""Push extracted tariffs to Home Assistant input_number helpers.

Besides a straight key -> entity map, the mapping file can compute values::

    entities:
      stroom_normaal_excl: input_number.ha_energy_all_in_dubbeltarief_piek_stroom

    constants:
      netbeheer_stroom_dag_excl: 1.15068

    derived:
      energiebelasting_kwh:
        entity: input_number.essent_eb_stroom
        formula: "round(eb_stroom_excl * 1.21, 5)"

``derived`` is evaluated with :mod:`app.formula` (arithmetic only).
"""

from __future__ import annotations

import logging
import os
from typing import Any

import aiohttp

from . import formula
from .mapping import (  # noqa: F401 - re-exported for web.py and tests
    DEFAULT_MAPPING,
    ensure_mapping,
    load_constants,
    load_derived,
    load_mapping,
)
from .settings import Settings

log = logging.getLogger("essent.ha")


def _base_url() -> str | None:
    if os.environ.get("SUPERVISOR_TOKEN"):
        return "http://supervisor/core/api"
    url = os.environ.get("HA_URL")
    if url:
        return url.rstrip("/") + "/api"
    return None


def _token() -> str | None:
    return os.environ.get("SUPERVISOR_TOKEN") or os.environ.get("HA_TOKEN")


async def _get_entity(
    session: aiohttp.ClientSession, base: str, entity: str
) -> dict[str, Any] | None:
    try:
        async with session.get(f"{base}/states/{entity}") as response:
            if response.status == 200:
                data = await response.json()
                return data if isinstance(data, dict) else None
    except Exception:  # noqa: BLE001
        pass
    return None


async def _set_value(
    session: aiohttp.ClientSession | None,
    base: str | None,
    settings: Settings,
    result: dict[str, Any],
    seen: set[str],
    key: str,
    entity: str,
    value: float,
    origin: str,
) -> None:
    if entity in seen:
        result["skipped"].append(
            {"key": key, "entity": entity, "reason": "entity already written this run"}
        )
        log.warning("%s is mapped twice (now via %s); skipping", entity, key)
        return
    seen.add(entity)

    rounded = round(float(value), 6)
    previous = None
    if not settings.dry_run and base and session is not None:
        state = await _get_entity(session, base, entity)
        if state is None:
            result["errors"].append(
                {
                    "key": key,
                    "entity": entity,
                    "error": "entity not found in Home Assistant",
                }
            )
            return
        previous = state.get("state")
        attrs = state.get("attributes") or {}
        low, high = attrs.get("min"), attrs.get("max")
        if low is not None and high is not None:
            try:
                if not float(low) <= rounded <= float(high):
                    result["errors"].append(
                        {
                            "key": key,
                            "entity": entity,
                            "error": f"value {rounded} outside helper range {low}..{high}",
                        }
                    )
                    return
            except (TypeError, ValueError):
                pass
    payload = {"entity_id": entity, "value": rounded}

    if settings.dry_run:
        result["pushed"].append(
            {
                "key": key,
                "entity": entity,
                "value": rounded,
                "previous": previous,
                "origin": origin,
                "dry_run": True,
            }
        )
        return

    if session is None or base is None:
        result["errors"].append({"key": key, "entity": entity, "error": "no HA API"})
        return

    try:
        async with session.post(
            f"{base}/services/input_number/set_value", json=payload
        ) as response:
            body = await response.text()
            if response.status >= 400:
                result["errors"].append(
                    {
                        "key": key,
                        "entity": entity,
                        "status": response.status,
                        "body": body[:400],
                    }
                )
            else:
                result["pushed"].append(
                    {
                        "key": key,
                        "entity": entity,
                        "value": rounded,
                        "previous": previous,
                        "origin": origin,
                    }
                )
                log.info("Set %s = %s (was %s) [%s]", entity, rounded, previous, origin)
    except Exception as exc:  # noqa: BLE001
        result["errors"].append({"key": key, "entity": entity, "error": str(exc)})


async def push(
    settings: Settings, values: dict[str, dict[str, Any]]
) -> dict[str, Any]:
    path = settings.mapping_path
    mapping = load_mapping(path)
    derived = load_derived(path)
    constants = load_constants(path)

    base = _base_url()
    token = _token()

    result: dict[str, Any] = {
        "mapping_file": str(path),
        "mapped": mapping,
        "derived": {},
        "pushed": [],
        "skipped": [],
        "errors": [],
    }

    if not mapping and not derived:
        log.warning("No entity mapping configured in %s", path)
        return result

    if not settings.dry_run and (not base or not token):
        result["errors"].append(
            "Home Assistant API is not available (no Supervisor token / HA_URL)"
        )
        log.error(result["errors"][-1])
        return result

    headers = {"Authorization": f"Bearer {token}"} if token else {}
    timeout = aiohttp.ClientTimeout(total=20)
    seen: set[str] = set()

    async with aiohttp.ClientSession(headers=headers, timeout=timeout) as session:
        for key, entity in mapping.items():
            entry = values.get(key)
            if not entry:
                result["skipped"].append(
                    {"key": key, "entity": entity, "reason": "not found in scrape"}
                )
                continue
            value = entry.get("value")
            if value is None:
                result["skipped"].append(
                    {"key": key, "entity": entity, "reason": "no value"}
                )
                continue
            await _set_value(
                session, base, settings, result, seen, key, entity, value, "entity"
            )

        if derived:
            space = formula.namespace(values, constants)
            for key, spec in derived.items():
                entity = spec["entity"]
                expression = spec["formula"]
                try:
                    value = formula.evaluate(expression, space)
                except formula.FormulaError as exc:
                    if spec.get("optional"):
                        log.info("Optional %s skipped: %s", key, exc)
                        continue
                    result["derived"][key] = {
                        "entity": entity,
                        "formula": expression,
                        "error": str(exc),
                    }
                    result["skipped"].append(
                        {"key": key, "entity": entity, "reason": f"formula: {exc}"}
                    )
                    continue
                result["derived"][key] = {
                    "entity": entity,
                    "formula": expression,
                    "value": round(value, 6),
                }
                await _set_value(
                    session, base, settings, result, seen, key, entity, value, "derived"
                )

    return result
