"""Auth0 login form automation for Mijn Essent.

Mijn Essent redirects to Auth0's Universal Login (a custom ACUL page). The
site itself creates the PKCE verifier and exchanges the authorization code
server-side, so all we have to do is fill in the form and wait for the
redirect back. The only real obstacle is Cloudflare Turnstile.
"""

from __future__ import annotations

import asyncio
import logging
import time
from pathlib import Path

from playwright.async_api import Page

log = logging.getLogger("essent.auth")

USERNAME_SELECTORS = (
    '#login-form input[name="username"]',
    '#login-form input[type="email"]',
    '#login-form input[autocomplete="username"]',
    'input[name="username"]',
    'input[type="email"]',
)

PASSWORD_SELECTORS = (
    '#login-form input[name="password"]',
    '#login-form input[type="password"]',
    'input[name="password"]',
)

SUBMIT_SELECTORS = (
    '#login-form crnt-button:has-text("Inloggen")',
    '#login-form crnt-button[variant="primary"]',
    '#login-form button:has-text("Inloggen")',
    '#login-form button[type="submit"]',
)


class AuthError(RuntimeError):
    pass


class CaptchaRequired(AuthError):
    pass


class CredentialsRejected(AuthError):
    pass


async def _first(page: Page, selectors: tuple[str, ...], timeout: int = 15000):
    deadline = time.monotonic() + timeout / 1000
    last_error: Exception | None = None
    while time.monotonic() < deadline:
        for selector in selectors:
            locator = page.locator(selector).first
            try:
                if await locator.count() and await locator.is_visible():
                    return locator
            except Exception as exc:  # noqa: BLE001 - page may be navigating
                last_error = exc
        await asyncio.sleep(0.25)
    raise AuthError(f"Form field not found ({', '.join(selectors)})") from last_error


async def save_diagnostics(page: Page, directory: Path, tag: str) -> dict[str, str]:
    directory.mkdir(parents=True, exist_ok=True)
    stamp = time.strftime("%Y%m%d-%H%M%S")
    png = directory / f"{stamp}-{tag}.png"
    html = directory / f"{stamp}-{tag}.html"
    try:
        await page.screenshot(path=str(png), full_page=True)
    except Exception:  # noqa: BLE001
        png = Path()
    try:
        html.write_text(await page.content(), encoding="utf-8")
    except Exception:  # noqa: BLE001
        html = Path()
    return {"url": page.url, "screenshot": str(png), "html": str(html)}


async def _captcha_present(page: Page) -> bool:
    selectors = (
        'input[name="cf-turnstile-response"]',
        'iframe[src*="challenges.cloudflare.com"]',
        ".cf-turnstile",
    )
    for selector in selectors:
        try:
            if await page.locator(selector).count():
                return True
        except Exception:  # noqa: BLE001
            pass
    return False


async def _captcha_solved(page: Page) -> bool:
    try:
        locator = page.locator('input[name="cf-turnstile-response"]').first
        if await locator.count():
            return bool((await locator.input_value(timeout=1000)).strip())
    except Exception:  # noqa: BLE001
        pass
    return False


async def _wait_for_captcha(page: Page, timeout: int) -> None:
    if not await _captcha_present(page):
        return

    log.info("Cloudflare Turnstile detected, waiting up to %ss for it to resolve", timeout)
    deadline = time.monotonic() + timeout
    clicked = False
    while time.monotonic() < deadline:
        if await _captcha_solved(page):
            log.info("Captcha resolved")
            return
        if not clicked:
            # Managed Turnstile usually solves itself. A checkbox appears for
            # interactive challenges; try it once.
            try:
                frame = page.frame_locator('iframe[src*="challenges.cloudflare.com"]')
                await frame.locator('input[type="checkbox"]').click(timeout=2500)
                clicked = True
                log.info("Clicked Turnstile checkbox")
            except Exception:  # noqa: BLE001
                clicked = True
        await asyncio.sleep(1)

    raise CaptchaRequired(
        "Cloudflare Turnstile was not solved automatically. "
        "The add-on saved a screenshot; an interactive login is required."
    )


async def login(page: Page, email: str, password: str, captcha_timeout: int = 30) -> None:
    if not email or not password:
        raise AuthError(
            "The saved session expired and no Essent e-mail/password are configured."
        )

    log.info("Logging in to Mijn Essent as %s", email)
    await page.wait_for_selector("#login-form, form", timeout=30000)

    username = await _first(page, USERNAME_SELECTORS)
    await username.fill(email)

    password_field = await _first(page, PASSWORD_SELECTORS)
    await password_field.fill(password)

    await _wait_for_captcha(page, captcha_timeout)

    submit = await _first(page, SUBMIT_SELECTORS, timeout=5000)
    try:
        await submit.click(timeout=5000)
    except Exception:  # noqa: BLE001 - web component may need keyboard submit
        log.debug("Submit click failed, pressing Enter instead")
        await password_field.press("Enter")

    nav = asyncio.create_task(
        page.wait_for_url(
            lambda url: "auth.essent.nl" not in url,
            timeout=90000,
            wait_until="domcontentloaded",
        )
    )
    alert = asyncio.create_task(page.wait_for_selector('[role="alert"]', timeout=90000))

    done, pending = await asyncio.wait({nav, alert}, return_when=asyncio.FIRST_COMPLETED)
    for task in pending:
        task.cancel()

    if alert in done and not alert.cancelled() and alert.exception() is None:
        alerts = []
        try:
            alerts = [a.strip() for a in await page.locator('[role="alert"]').all_inner_texts()]
        except Exception:  # noqa: BLE001
            pass
        message = " | ".join(a for a in alerts if a) or "Login rejected"
        raise CredentialsRejected(message)

    if nav in done and nav.exception() is not None:
        raise CredentialsRejected(f"Login redirect failed: {nav.exception()}")

    if await _captcha_present(page) and not await _captcha_solved(page):
        raise CaptchaRequired("Captcha appeared again after submitting the login form")

    log.info("Login redirect completed: %s", page.url)
