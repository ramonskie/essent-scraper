"""Playwright session management with persisted storage state."""

from __future__ import annotations

import asyncio
import json
import logging
import os
import re
from pathlib import Path

from playwright.async_api import Browser, BrowserContext, Page, async_playwright

from . import auth
from . import discover
from .settings import Settings

log = logging.getLogger("essent.browser")

USER_AGENT = (
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
    "(KHTML, like Gecko) Chrome/140.0.0.0 Safari/537.36"
)

LAUNCH_ARGS = [
    "--disable-blink-features=AutomationControlled",
    "--no-sandbox",
    "--disable-dev-shm-usage",
    "--disable-gpu",
    "--disable-background-timer-throttling",
    "--disable-backgrounding-occluded-windows",
    "--disable-renderer-backgrounding",
]

INIT_SCRIPT = """
Object.defineProperty(navigator, 'webdriver', { get: () => undefined });
Object.defineProperty(navigator, 'languages', { get: () => ['nl-NL', 'nl', 'en'] });
Object.defineProperty(navigator, 'plugins', { get: () => [1, 2, 3, 4, 5] });
window.chrome = window.chrome || { runtime: {} };
"""


class SessionExpired(RuntimeError):
    pass


class CredentialsMissing(SessionExpired):
    """A login is required but no e-mail/password were configured."""


class BrowserSession:
    def __init__(self, settings: Settings) -> None:
        self.settings = settings
        self._playwright = None
        self.browser: Browser | None = None
        self.context: BrowserContext | None = None
        self.page: Page | None = None
        self.tariff_responses: list[dict] = []
        self._tariff_tasks: list[asyncio.Task] = []

    async def __aenter__(self) -> "BrowserSession":
        await self.start()
        return self

    async def __aexit__(self, *exc_info) -> None:
        await self.close()

    async def start(self) -> None:
        self.settings.ensure_dirs()
        self._playwright = await async_playwright().start()

        launch_kwargs = dict(
            headless=self.settings.headless,
            args=LAUNCH_ARGS,
        )
        try:
            # Full Chromium (new headless) is less fingerprintable than the
            # separate headless shell that Playwright uses by default.
            self.browser = await self._playwright.chromium.launch(
                channel="chromium", **launch_kwargs
            )
        except Exception:  # noqa: BLE001
            log.debug("channel=chromium unavailable, using bundled browser")
            self.browser = await self._playwright.chromium.launch(**launch_kwargs)

        context_kwargs: dict = dict(
            user_agent=USER_AGENT,
            locale="nl-NL",
            timezone_id="Europe/Amsterdam",
            viewport={"width": 1366, "height": 900},
            extra_http_headers={"Accept-Language": "nl-NL,nl;q=0.9,en;q=0.8"},
            ignore_https_errors=False,
        )
        if self.settings.storage_state_file.exists():
            context_kwargs["storage_state"] = str(self.settings.storage_state_file)

        self.context = await self.browser.new_context(**context_kwargs)
        await self.context.add_init_script(INIT_SCRIPT)
        self.context.on("response", self._on_response)
        self.page = await self.context.new_page()

    async def close(self) -> None:
        await self.flush_tariffs()
        for closer in (self.context, self.browser):
            if closer is not None:
                try:
                    await closer.close()
                except Exception:  # noqa: BLE001
                    pass
        if self._playwright is not None:
            try:
                await self._playwright.stop()
            except Exception:  # noqa: BLE001
                pass

    # ------------------------------------------------------------------ auth
    TARIFF_ENDPOINT = re.compile(r"/contracting/changecontract/tariffs", re.IGNORECASE)

    def _on_response(self, response) -> None:
        """Keep the tariff API answer, whenever it is requested.

        Discovery navigates to the contract page before ``capture()`` attaches
        its own listener, and the SPA then reuses the cached response when the
        tariff page is visited. Recording from the start of the session is the
        only way to be sure the structured tariffs are seen.
        """
        try:
            if not self.TARIFF_ENDPOINT.search(response.url):
                return
        except Exception:  # noqa: BLE001
            return
        self._tariff_tasks.append(asyncio.create_task(self._record_tariff(response)))

    async def _record_tariff(self, response) -> None:
        try:
            payload = await response.json()
        except Exception:  # noqa: BLE001 - navigation can invalidate it
            return
        if (
            isinstance(payload, dict)
            and isinstance(payload.get("payload"), dict)
            and isinstance(payload["payload"].get("price_costs_per_connection"), list)
        ):
            self.tariff_responses.append({"url": response.url, "json": payload})

    async def flush_tariffs(self) -> None:
        if not self._tariff_tasks:
            return
        pending, self._tariff_tasks = self._tariff_tasks, []
        await asyncio.gather(*pending, return_exceptions=True)

    @staticmethod
    def _on_login_page(page: Page) -> bool:
        url = page.url or ""
        return "auth.essent.nl" in url or "/auth/login" in url

    async def ensure_authenticated(self, discover_pages: bool = True) -> Page:
        assert self.page is not None
        page = self.page
        base = discover.base_url(self.settings.portal_url)
        target = self.settings.tariffs_url or self.settings.contract_url or base + "/"

        log.info("Opening %s", target)
        await page.goto(
            target,
            wait_until="domcontentloaded",
            timeout=self.settings.navigation_timeout * 1000,
        )

        if self._on_login_page(page):
            if not self.settings.essent_email or not self.settings.essent_password:
                raise CredentialsMissing(
                    "Mijn Essent requires a login and no credentials are configured"
                )
            try:
                await auth.login(
                    page,
                    self.settings.essent_email,
                    self.settings.essent_password,
                    self.settings.captcha_timeout,
                )
            except auth.AuthError:
                info = await auth.save_diagnostics(
                    page, self.settings.diagnostics_dir, "login"
                )
                log.error("Login failed. Diagnostics: %s", info)
                raise

            if self._on_login_page(page):
                info = await auth.save_diagnostics(
                    page, self.settings.diagnostics_dir, "login-stuck"
                )
                raise SessionExpired(f"Still on the login page after login: {info}")

        await self._settle(page)
        if discover_pages:
            await self.discover_pages(page)
        await self._save_storage_state()
        await self._save_tokens()
        return page

    async def discover_pages(self, page: Page) -> None:
        """Find the contract/tariff pages from the logged-in landing page.

        Only runs when the user did not supply explicit URLs. After login the
        site links to the right contract, so no contract id is needed.
        """
        if self.settings.contract_url or self.settings.tariffs_url:
            return
        base = discover.base_url(self.settings.portal_url)
        urls, how = await discover.find_contract_urls(
            page, base, timeout=self.settings.navigation_timeout
        )
        self.settings.discovered_urls = urls
        log.info("Discovered %s contract page(s) via %s", len(urls), how)

    async def _settle(self, page: Page) -> None:
        try:
            await page.wait_for_load_state("networkidle", timeout=15000)
        except Exception:  # noqa: BLE001 - analytics keep the connection open
            pass

    async def _save_storage_state(self) -> None:
        if self.context is None:
            return
        try:
            state = await self.context.storage_state()
            self.settings.storage_state_file.write_text(
                json.dumps(state), encoding="utf-8"
            )
            os.chmod(self.settings.storage_state_file, 0o600)
        except Exception as exc:  # noqa: BLE001
            log.warning("Could not persist browser session: %s", exc)

    async def _save_tokens(self) -> None:
        """Best-effort token extraction for a future API-only mode."""
        if self.context is None:
            return
        try:
            cookies = await self.context.cookies()
        except Exception:  # noqa: BLE001
            return
        tokens = {}
        for cookie in cookies:
            name = cookie.get("name", "")
            value = cookie.get("value", "")
            if len(value) < 40:
                continue
            if any(part in name.lower() for part in ("token", "jwt", "auth")):
                tokens[name] = value
        if not tokens:
            return
        try:
            self.settings.tokens_file.write_text(
                json.dumps(tokens), encoding="utf-8"
            )
            os.chmod(self.settings.tokens_file, 0o600)
        except OSError as exc:
            log.warning("Could not persist tokens: %s", exc)
