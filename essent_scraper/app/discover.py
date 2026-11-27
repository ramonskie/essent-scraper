"""Find the tariff page of the logged-in account.

The add-on used to require a contract id and address id to build URLs. That
was a guess about a private route, and it forced the user to dig identifiers
out of a URL. After login the site itself links to the right page, so we look
for that link instead.

Discovery is deliberately narrow: only the tariff page is captured. The
landing page also links to *verlengen*, *verbruik*, *facturen* and so on, and
scraping those produces noise (and no tariffs). If the tariff link is not on
the landing page, the contract detail page is opened once and searched for the
tariff link there, because that page carries a "Bekijk stroom tarief" button.
"""

from __future__ import annotations

import asyncio
import logging
import re
from urllib.parse import urlparse

from playwright.async_api import Page

log = logging.getLogger("essent.discover")

BASE = "https://mijn.essent.nl"
CONTRACT_PATH = "/mijn-contract"
FALLBACK = "/mijn-contract/tarieven"
TARIFF = re.compile(r"tarie(?:f|ven)", re.IGNORECASE)

# Pages that look contract-related but are not the tariffs.
BLOCK = re.compile(
    r"verleng|verbruik|factuur|betal|termijn|persoonlijk|opzeg|privacy|vraag|"
    r"contact|cookie|uitlog|login|auth|aanbod|/account|/profiel",
    re.IGNORECASE,
)

POLL_TRIES = 30
POLL_DELAY = 0.5


def base_url(base: str | None = None) -> str:
    return (base or BASE).rstrip("/")


def _same_site(url: str, root: str) -> bool:
    netloc = urlparse(url).netloc
    return not netloc or netloc == urlparse(root).netloc


def _path(url: str) -> str:
    return (urlparse(url).path or "/").rstrip("/") or "/"


def _absolute(href: str, root: str) -> str:
    return root + href if href.startswith("/") else href


async def _anchors(page: Page) -> list[tuple[str, str]]:
    try:
        raw = await page.eval_on_selector_all(
            "a[href]",
            "els => els.map(e => [e.href || e.getAttribute('href'), "
            "(e.innerText || e.textContent || '').trim()])",
        )
    except Exception:  # noqa: BLE001 - page may be navigating
        return []
    pairs: list[tuple[str, str]] = []
    for item in raw or []:
        if isinstance(item, (list, tuple)) and len(item) == 2:
            pairs.append((str(item[0] or ""), str(item[1] or "")))
    return pairs


def _unique(urls: list[str]) -> list[str]:
    seen: set[str] = set()
    result: list[str] = []
    for url in urls:
        key = _path(url)
        if key not in seen:
            seen.add(key)
            result.append(url)
    return result


def _tariff_links(anchors: list[tuple[str, str]], root: str) -> list[str]:
    urls: list[str] = []
    for href, text in anchors:
        if not href.strip():
            continue
        if not (TARIFF.search(href) or TARIFF.search(text)):
            continue
        if BLOCK.search(href) or not _same_site(href, root):
            continue
        urls.append(_absolute(href, root))
    return _unique(urls)


def _contract_links(anchors: list[tuple[str, str]], root: str) -> list[str]:
    urls: list[str] = []
    for href, _text in anchors:
        if not href.strip() or not _same_site(href, root):
            continue
        url = _absolute(href, root)
        if _path(url) == CONTRACT_PATH and not BLOCK.search(url):
            urls.append(url)
    return _unique(urls)


async def _click_tariff(page: Page, url: str, timeout: int) -> bool:
    """Click the tariff link on the current page (keeps the SPA state alive)."""
    path = urlparse(url).path.rstrip("/")
    try:
        link = page.locator(f'a[href*="{path}"]').first
        await link.click(timeout=min(timeout * 1000, 10000))
    except Exception as exc:  # noqa: BLE001
        log.warning("Could not click %s: %s", url, exc)
        return False

    try:
        await page.wait_for_load_state("domcontentloaded", timeout=timeout * 1000)
    except Exception:  # noqa: BLE001
        pass

    for _ in range(POLL_TRIES):
        try:
            text = await page.inner_text("body")
        except Exception:  # noqa: BLE001
            text = ""
        if "Tarieven stroom" in text or "Tarieven gas" in text or "Totaal" in text:
            return True
        await asyncio.sleep(POLL_DELAY)
    return False


async def find_contract_urls(
    page: Page, base: str | None = None, timeout: int = 45
) -> tuple[list[str], str]:
    """Return (tariff urls, how). Only tariff pages, never navigation pages."""
    root = base_url(base)

    tariffs = _tariff_links(await _anchors(page), root)
    if tariffs:
        return tariffs, "links"

    on_contract = _path(page.url or "") == CONTRACT_PATH
    contracts = _contract_links(await _anchors(page), root)
    if on_contract or contracts:
        if not on_contract:
            contract = contracts[0]
            log.info("Looking for the tariff link on %s", contract)
            try:
                await page.goto(
                    contract,
                    wait_until="domcontentloaded",
                    timeout=timeout * 1000,
                )
            except Exception as exc:  # noqa: BLE001
                log.warning("Could not open %s: %s", contract, exc)

        for _ in range(POLL_TRIES):
            tariffs = _tariff_links(await _anchors(page), root)
            if tariffs:
                # Clicking keeps the SPA's contract state; a cold goto to the
                # tariff route renders an empty page.
                if await _click_tariff(page, tariffs[0], timeout):
                    return [page.url], "contract-page"
                return tariffs, "contract-page"
            await asyncio.sleep(POLL_DELAY)

    log.warning(
        "No tariff link found; falling back to %s. Set contract_url/tariffs_url "
        "if this fails.",
        root + FALLBACK,
    )
    return [root + FALLBACK], "fallback"
