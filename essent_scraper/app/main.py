"""Add-on entry point: web UI + interval scheduler."""

from __future__ import annotations

import asyncio
import logging
import signal

from aiohttp import web

from . import logbuf
from .runner import Runner, scheduler
from .settings import Settings
from .web import create_app

log = logging.getLogger("essent.main")


async def serve() -> None:
    settings = Settings.load()
    settings.ensure_dirs()
    logbuf.setup(settings.log_level)

    if not settings.essent_email or not settings.essent_password:
        log.warning(
            "No Essent credentials configured; the first run will wait for a "
            "login. Set essent_email/essent_password in the add-on options."
        )

    runner = Runner(settings)
    stop = asyncio.Event()

    loop = asyncio.get_running_loop()
    for sig in (signal.SIGTERM, signal.SIGINT):
        try:
            loop.add_signal_handler(sig, stop.set)
        except NotImplementedError:  # pragma: no cover - non-unix
            pass

    scheduler_task = asyncio.create_task(scheduler(runner, settings, stop))

    app = create_app(runner, settings)
    app_runner = web.AppRunner(app, access_log=None)
    await app_runner.setup()
    site = web.TCPSite(app_runner, "0.0.0.0", 8099)
    await site.start()
    log.info("Essent add-on listening on :8099 (ingress)")

    await stop.wait()
    log.info("Shutting down")
    scheduler_task.cancel()
    await app_runner.cleanup()


def main() -> None:
    try:
        asyncio.run(serve())
    except KeyboardInterrupt:  # pragma: no cover
        pass


if __name__ == "__main__":
    main()
