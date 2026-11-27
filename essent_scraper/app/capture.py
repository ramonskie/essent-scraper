"""Record what the logged-in Mijn Essent pages actually load.

Discovery is the primary data path: instead of guessing private API routes,
the add-on loads the contract pages in an authenticated browser and records
every JSON response, the visible text, a screenshot and the storage keys.
"""

from __future__ import annotations

import asyncio
import json
import logging
import re
import time
from pathlib import Path
from typing import Any

from playwright.async_api import BrowserContext, Page

log = logging.getLogger("essent.capture")

MAX_BODY = 4_000_000
JSON_HINTS = ("json",)


def _slug(url: str) -> str:
    path = re.sub(r"https?://[^/]+", "", url).split("?")[0]
    slug = re.sub(r"[^a-zA-Z0-9]+", "-", path).strip("-")[:60]
    return slug or "root"


def _is_json_response(response) -> bool:
    content_type = (response.headers or {}).get("content-type", "").lower()
    if any(hint in content_type for hint in JSON_HINTS):
        return True
    return "/api/" in response.url


class Capture:
    def __init__(self, outdir: Path) -> None:
        self.outdir = outdir
        self.responses_dir = outdir / "responses"
        self.pages: list[dict[str, Any]] = []
        self.responses: list[dict[str, Any]] = []
        self._tasks: list[asyncio.Task] = []
        self._seen: set[tuple[str, str]] = set()
        self._counter = 0

    async def __aenter__(self) -> "Capture":
        self.outdir.mkdir(parents=True, exist_ok=True)
        self.responses_dir.mkdir(parents=True, exist_ok=True)
        return self

    async def __aexit__(self, *exc_info) -> None:
        await self.flush()

    def attach(self, context: BrowserContext) -> None:
        context.on("response", self._on_response)

    def _on_response(self, response) -> None:
        try:
            if not _is_json_response(response):
                return
            key = (response.request.method, response.url)
            if key in self._seen:
                return
            self._seen.add(key)
            self._counter += 1
            index = self._counter
        except Exception:  # noqa: BLE001
            return
        self._tasks.append(asyncio.create_task(self._record(response, index)))

    async def _record(self, response, index: int) -> None:
        try:
            body = await response.body()
        except Exception as exc:  # noqa: BLE001 - navigation can invalidate it
            self.responses.append(
                {
                    "url": response.url,
                    "method": response.request.method,
                    "status": response.status,
                    "error": f"body unavailable: {exc}",
                }
            )
            return

        if len(body) > MAX_BODY:
            self.responses.append(
                {
                    "url": response.url,
                    "method": response.request.method,
                    "status": response.status,
                    "error": f"body too large ({len(body)} bytes)",
                }
            )
            return

        text = body.decode("utf-8", "replace")
        parsed = None
        if _is_json_response(response):
            try:
                parsed = json.loads(text)
            except ValueError:
                parsed = None

        file_name = f"{index:03d}-{_slug(response.url)}.json"
        envelope = {
            "url": response.url,
            "method": response.request.method,
            "status": response.status,
            "content_type": (response.headers or {}).get("content-type"),
            "request_body": _safe_request_body(response),
            "captured_at": time.strftime("%Y-%m-%dT%H:%M:%S"),
            "json": parsed,
            "text": None if parsed is not None else text[:200_000],
        }
        try:
            (self.responses_dir / file_name).write_text(
                json.dumps(envelope, ensure_ascii=False, indent=2), encoding="utf-8"
            )
        except OSError as exc:
            log.warning("Could not write %s: %s", file_name, exc)

        self.responses.append(
            {
                "url": response.url,
                "method": response.request.method,
                "status": response.status,
                "content_type": envelope["content_type"],
                "file": f"responses/{file_name}",
                "json": parsed,
                "text": envelope["text"],
            }
        )

    async def flush(self) -> None:
        if not self._tasks:
            return
        pending, self._tasks = self._tasks, []
        await asyncio.gather(*pending, return_exceptions=True)

    async def visit(self, page: Page, url: str, timeout: int) -> None:
        log.info("Capturing %s", url)
        if page.url and page.url == url:
            # Discovery may have clicked through to the page already; a second
            # goto would cold-start the SPA and render it empty.
            log.info("Already on this page; reading it as rendered")
        else:
            try:
                await page.goto(url, wait_until="domcontentloaded", timeout=timeout * 1000)
            except Exception as exc:  # noqa: BLE001
                log.warning("Navigation issue for %s: %s", url, exc)

        try:
            await page.wait_for_load_state("networkidle", timeout=20000)
        except Exception:  # noqa: BLE001 - analytics keep sockets open
            pass

        try:
            await page.evaluate("window.scrollTo(0, document.body.scrollHeight)")
            await asyncio.sleep(1.5)
            await page.evaluate("window.scrollTo(0, 0)")
            await asyncio.sleep(0.5)
        except Exception:  # noqa: BLE001
            pass

        await self.flush()

        text = ""
        try:
            text = await page.inner_text("body")
        except Exception:  # noqa: BLE001
            pass

        title = ""
        try:
            title = await page.title()
        except Exception:  # noqa: BLE001
            pass

        index = len(self.pages) + 1
        (self.outdir / f"page-{index}.txt").write_text(text, encoding="utf-8")
        try:
            (self.outdir / f"page-{index}.html").write_text(
                await page.content(), encoding="utf-8"
            )
        except Exception:  # noqa: BLE001
            pass
        try:
            await page.screenshot(
                path=str(self.outdir / f"page-{index}.png"), full_page=True
            )
        except Exception:  # noqa: BLE001
            pass

        self.pages.append(
            {
                "url": page.url,
                "requested_url": url,
                "title": title,
                "text": text,
                "text_file": f"page-{index}.txt",
                "screenshot": f"page-{index}.png",
            }
        )

    async def meta(self, context: BrowserContext, page: Page) -> dict[str, Any]:
        cookies = []
        try:
            for cookie in await context.cookies():
                cookies.append(
                    {
                        "name": cookie.get("name"),
                        "domain": cookie.get("domain"),
                        "httpOnly": cookie.get("httpOnly"),
                        "secure": cookie.get("secure"),
                        "expires": cookie.get("expires"),
                    }
                )
        except Exception:  # noqa: BLE001
            pass

        local_keys: list[str] = []
        session_keys: list[str] = []
        try:
            local_keys = await page.evaluate("() => Object.keys(localStorage)")
            session_keys = await page.evaluate("() => Object.keys(sessionStorage)")
        except Exception:  # noqa: BLE001
            pass

        return {
            "captured_at": time.strftime("%Y-%m-%dT%H:%M:%S"),
            "cookies": cookies,
            "local_storage_keys": local_keys,
            "session_storage_keys": session_keys,
        }


def _safe_request_body(response) -> Any:
    try:
        return response.request.post_data
    except Exception:  # noqa: BLE001
        return None


async def capture(
    context: BrowserContext,
    page: Page,
    urls: list[str],
    outdir: Path,
    timeout: int = 60,
) -> dict[str, Any]:
    async with Capture(outdir) as run:
        run.attach(context)
        for url in urls:
            await run.visit(page, url, timeout)
        meta = await run.meta(context, page)

        report = {
            "meta": meta,
            "pages": [
                {
                    "url": p["url"],
                    "requested_url": p["requested_url"],
                    "title": p["title"],
                    "text_file": p["text_file"],
                    "screenshot": p["screenshot"],
                }
                for p in run.pages
            ],
            "requests": [
                {k: v for k, v in r.items() if k not in ("json", "text")}
                for r in run.responses
            ],
        }
        (outdir / "report.json").write_text(
            json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8"
        )

        return {
            "pages": run.pages,
            "responses": run.responses,
            "meta": meta,
            "outdir": str(outdir),
        }
