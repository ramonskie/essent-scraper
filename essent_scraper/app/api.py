"""Fetch tariffs through Mijn Essent's own JSON API.

The tariff page is an SPA that calls::

    PUT  /api/contracting/changecontract/currentcontract/v1?account_id=…
    GET  /api/contracting/changecontract/supplyaddress/v1?flow_id=…
    GET  /api/contracting/changecontract/consumption/v1?flow_id=…
    GET  /api/contracting/changecontract/tariffs/v1?flow_id=…

The last one returns the complete tariff table (descriptions, unit prices,
units and yearly amounts). Calling these directly is both faster and more
reliable than rendering the page: the tariff route renders empty on a cold
load, and the contract-renewal page is not needed at all.

The requests run on the browser context, so they reuse the Auth0 session
cookies. No credentials or tokens are handled here.
"""

from __future__ import annotations

import json
import logging
from datetime import date, timedelta
from pathlib import Path
from typing import Any
from urllib.parse import quote

from playwright.async_api import BrowserContext

log = logging.getLogger("essent.api")

BASE = "https://mijn.essent.nl"
WINDOW_DAYS = 92


class ApiError(RuntimeError):
    def __init__(self, where: str, status: int, detail: str = "") -> None:
        self.where = where
        self.status = status
        super().__init__(f"{where}: HTTP {status}" + (f" ({detail})" if detail else ""))


def base_url(base: str | None = None) -> str:
    return (base or BASE).rstrip("/")


async def _json(request, method: str, url: str, timeout: int, **kwargs) -> Any:
    name = url.split("/api/")[-1]
    try:
        response = await request.fetch(
            url,
            method=method,
            timeout=timeout * 1000,
            **kwargs,
        )
    except Exception as exc:  # noqa: BLE001 - DNS, offline, context closed
        raise ApiError(name, 0, str(exc).splitlines()[0]) from exc
    if not response.ok:
        text = (await response.text())[:200].replace("\n", " ")
        raise ApiError(name, response.status, text)
    try:
        return await response.json()
    except Exception as exc:  # noqa: BLE001
        raise ApiError(name, response.status, f"not JSON: {exc}") from exc


async def fetch_tariffs(
    context: BrowserContext, base: str | None = None, timeout: int = 60
) -> list[dict[str, Any]]:
    """Return tariff responses (``{"url", "json"}``) for the account.

    Raises :class:`ApiError` when the account or an address cannot be read; the
    caller then falls back to capturing the rendered page.
    """
    root = base_url(base)
    request = context.request

    userinfo = await _json(request, "GET", root + "/auth/userinfo", timeout)
    account = (userinfo.get("userinfo") or {}).get("accountId")
    if not account:
        raise ApiError("auth/userinfo", 200, "no accountId")

    today = date.today()
    start = today - timedelta(days=WINDOW_DAYS)
    addresses_url = (
        root
        + "/api/contracts-middleware/supplyaddresses/v3"
        + f"?account_id={quote(str(account))}&contract_status=all"
        + f"&from_date={start.isoformat()}&to_date={today.isoformat()}"
    )
    addresses = await _json(request, "GET", addresses_url, timeout)
    if not isinstance(addresses, list) or not addresses:
        raise ApiError("supplyaddresses", 200, "no addresses")

    # Prefer the active address if an account has old ones too.
    addresses = sorted(
        [a for a in addresses if isinstance(a, dict)],
        key=lambda a: 0 if str(a.get("contract_status")).lower() == "active" else 1,
    )

    responses: list[dict[str, Any]] = []
    seen: set[str] = set()
    for address in addresses:
        address_id = address.get("supply_address_id")
        if not address_id or str(address_id) in seen:
            continue
        seen.add(str(address_id))

        flow = await _json(
            request,
            "PUT",
            root
            + "/api/contracting/changecontract/currentcontract/v1"
            + f"?account_id={quote(str(account))}",
            timeout,
            data={"supply_address_id": address_id},
        )
        flow_id = (flow.get("meta_data") or {}).get("flow_id")
        if not flow_id:
            log.warning("No flow_id for supply address %s", address_id)
            continue

        # The flow needs these two calls before the tariffs endpoint answers.
        for step in ("supplyaddress", "consumption"):
            await _json(
                request,
                "GET",
                root
                + f"/api/contracting/changecontract/{step}/v1"
                + f"?flow_id={quote(str(flow_id))}",
                timeout,
            )

        url = (
            root
            + "/api/contracting/changecontract/tariffs/v1"
            + f"?flow_id={quote(str(flow_id))}"
        )
        payload = await _json(request, "GET", url, timeout)
        responses.append({"url": url, "json": payload})
        log.info("Tariffs received for supply address %s", address_id)

    if not responses:
        raise ApiError("tariffs", 200, "no tariff responses")
    return responses


def save_capture(outdir: Path, responses: list[dict[str, Any]]) -> None:
    """Write the API answers where a page capture would normally live."""
    try:
        outdir.mkdir(parents=True, exist_ok=True)
        responses_dir = outdir / "responses"
        responses_dir.mkdir(parents=True, exist_ok=True)
        requests = []
        for index, response in enumerate(responses, 1):
            name = f"{index:03d}-tariffs.json"
            envelope = {
                "url": response.get("url"),
                "method": "GET",
                "status": 200,
                "json": response.get("json"),
            }
            (responses_dir / name).write_text(
                json.dumps(envelope, ensure_ascii=False, indent=2),
                encoding="utf-8",
            )
            requests.append(
                {
                    "url": response.get("url"),
                    "method": "GET",
                    "status": 200,
                    "file": f"responses/{name}",
                }
            )
        (outdir / "report.json").write_text(
            json.dumps(
                {"meta": {"source": "api"}, "pages": [], "requests": requests},
                ensure_ascii=False,
                indent=2,
            ),
            encoding="utf-8",
        )
    except OSError as exc:
        log.warning("Could not write API capture: %s", exc)
