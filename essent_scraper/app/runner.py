"""Run orchestration: capture -> extract -> push, plus the cron scheduler."""

from __future__ import annotations

import asyncio
import json
import logging
import shutil
import time
from datetime import datetime
from typing import Any

from . import api
from . import capture as capture_mod
from . import extract as extract_mod
from . import ha
from .browser import BrowserSession
from .settings import Settings

log = logging.getLogger("essent.runner")

KEEP_CAPTURES = 8


class Runner:
    def __init__(self, settings: Settings) -> None:
        self.settings = settings
        self._lock = asyncio.Lock()
        self._status: dict[str, Any] = {
            "state": "idle",
            "mode": None,
            "started_at": None,
            "finished_at": None,
            "message": "Waiting for the first run",
            "next_run": None,
        }
        self._last_run: dict[str, Any] | None = None
        self._load_last_run()

    # ----------------------------------------------------------------- status
    def _load_last_run(self) -> None:
        path = self.settings.last_run_file
        if not path.exists():
            return
        try:
            self._last_run = json.loads(path.read_text(encoding="utf-8"))
            self._status["message"] = "Last run: " + str(self._last_run.get("at"))
        except (OSError, ValueError):
            self._last_run = None

    def set_next_run(self, value: str | None) -> None:
        self._status["next_run"] = value

    @property
    def is_busy(self) -> bool:
        return self._lock.locked()

    def status(self) -> dict[str, Any]:
        data = dict(self._status)
        data["last_run"] = self._last_run
        data["busy"] = self._lock.locked()
        data["session"] = {
            "storage_state": self.settings.storage_state_file.exists(),
            "tokens": self.settings.tokens_file.exists(),
        }
        data["mapping_file"] = str(self.settings.mapping_path)
        data["dry_run"] = self.settings.dry_run
        data["urls"] = self.settings.urls
        return data

    # -------------------------------------------------------------------- run
    async def run(self, mode: str = "scrape") -> dict[str, Any]:
        if self._lock.locked():
            return {"ok": False, "error": "A run is already in progress"}

        async with self._lock:
            self._status.update(
                {
                    "state": "running",
                    "mode": mode,
                    "started_at": datetime.now().isoformat(timespec="seconds"),
                    "finished_at": None,
                    "message": f"Running ({mode})",
                }
            )
            log.info("=== Starting %s run ===", mode)
            try:
                result = await self._run(mode)
                self._status.update(
                    {
                        "state": "idle",
                        "finished_at": datetime.now().isoformat(timespec="seconds"),
                        "message": f"{mode} finished: "
                        f"{result.get('counts', {}).get('classified', 0)} classified values",
                    }
                )
                return {"ok": True, **result}
            except Exception as exc:  # noqa: BLE001 - surface everything to the UI
                log.exception("Run failed")
                self._status.update(
                    {
                        "state": "error",
                        "finished_at": datetime.now().isoformat(timespec="seconds"),
                        "message": f"{type(exc).__name__}: {exc}",
                    }
                )
                self._save_last_run(
                    {
                        "at": datetime.now().isoformat(timespec="seconds"),
                        "mode": mode,
                        "error": f"{type(exc).__name__}: {exc}",
                    }
                )
                return {"ok": False, "error": str(exc)}

    async def _run(self, mode: str) -> dict[str, Any]:
        self.settings.ensure_dirs()

        stamp = time.strftime("%Y%m%d-%H%M%S")
        outdir = self.settings.captures_dir / stamp

        async with BrowserSession(self.settings) as session:
            page = await session.ensure_authenticated(discover_pages=False)
            assert session.context is not None

            captured = None
            explicit_urls = bool(
                self.settings.contract_url or self.settings.tariffs_url
            )
            if not explicit_urls:
                try:
                    responses = await api.fetch_tariffs(
                        session.context,
                        self.settings.portal_url,
                        timeout=self.settings.navigation_timeout,
                    )
                    captured = {"pages": [], "responses": responses, "meta": {}}
                    log.info("Fetched tariffs through the JSON API")
                except api.ApiError as exc:
                    log.warning("API fetch failed (%s); falling back to page capture", exc)

            if captured is None:
                await session.discover_pages(page)
                captured = await capture_mod.capture(
                    session.context,
                    page,
                    self.settings.urls or [page.url],
                    outdir,
                    timeout=self.settings.navigation_timeout,
                )
                await session.flush_tariffs()
                captured["responses"].extend(session.tariff_responses)

        if not captured["pages"]:
            api.save_capture(outdir, captured["responses"])

        extracted = extract_mod.extract(
            captured["pages"],
            captured["responses"],
            assume_btw=self.settings.assume_btw,
        )
        (outdir / "extract.json").write_text(
            extract_mod.dump(extracted), encoding="utf-8"
        )

        push_result = None
        if mode == "scrape":
            push_result = await ha.push(self.settings, extracted["values"])

        summary = {
            "at": datetime.now().isoformat(timespec="seconds"),
            "mode": mode,
            "capture_dir": str(outdir),
            "counts": extracted["counts"],
            "values": extracted["values"],
            "push": push_result,
        }
        self._save_last_run(summary)
        self._prune_captures()
        log.info(
            "Captured %s pages and %s JSON responses; %s classified values",
            len(captured["pages"]),
            len(captured["responses"]),
            extracted["counts"]["classified"],
        )
        return summary

    # ---------------------------------------------------------------- helpers
    def _save_last_run(self, summary: dict[str, Any]) -> None:
        self._last_run = summary
        try:
            self.settings.last_run_file.write_text(
                json.dumps(summary, ensure_ascii=False, indent=2), encoding="utf-8"
            )
        except OSError as exc:
            log.warning("Could not write last_run.json: %s", exc)

    def _prune_captures(self) -> None:
        try:
            dirs = sorted(
                (p for p in self.settings.captures_dir.iterdir() if p.is_dir()),
                key=lambda p: p.name,
            )
        except OSError:
            return
        for old in dirs[:-KEEP_CAPTURES]:
            shutil.rmtree(old, ignore_errors=True)

    def latest_capture(self) -> Any:
        try:
            dirs = sorted(
                (p for p in self.settings.captures_dir.iterdir() if p.is_dir()),
                key=lambda p: p.name,
            )
        except OSError:
            return None
        return dirs[-1] if dirs else None


async def scheduler(runner: Runner, settings: Settings, stop: asyncio.Event) -> None:
    if settings.run_on_start:
        log.info("First run in 10 seconds")
        try:
            await asyncio.wait_for(stop.wait(), timeout=10)
            return
        except asyncio.TimeoutError:
            pass
        await runner.run("scrape")

    while not stop.is_set():
        if not settings.schedule:
            runner.set_next_run(None)
            try:
                await asyncio.wait_for(stop.wait(), timeout=300)
            except asyncio.TimeoutError:
                continue
            continue

        try:
            from croniter import croniter

            next_run = croniter(settings.schedule, datetime.now()).get_next(datetime)
        except Exception as exc:  # noqa: BLE001
            log.error("Invalid schedule %r: %s", settings.schedule, exc)
            runner.set_next_run(None)
            try:
                await asyncio.wait_for(stop.wait(), timeout=300)
            except asyncio.TimeoutError:
                continue
            continue

        runner.set_next_run(next_run.isoformat(timespec="minutes"))
        log.info("Next scheduled run: %s", next_run.isoformat(timespec="minutes"))
        wait = max(5.0, (next_run - datetime.now()).total_seconds())
        try:
            await asyncio.wait_for(stop.wait(), timeout=wait)
            return
        except asyncio.TimeoutError:
            pass
        await runner.run("scrape")
