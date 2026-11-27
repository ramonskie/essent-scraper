#!/usr/bin/env python3
"""Run a real scrape locally, with your own credentials, outside Home Assistant.

It performs the same steps as the add-on — headless Chromium, Auth0 login,
page capture, tariff extraction, mapping evaluation — but stops before the
Home Assistant push. Use it to check that the login works and that the parser
finds the right numbers on your actual contract.

    python3 tools/run_local.py --email you@example.com

The password is asked interactively (or read from ESSENT_PASSWORD) so it does
not end up in your shell history. Only e-mail and password are required: after
login the contract pages are discovered from the site's own links. The
``--contract-id``/``--address-id``/``--url`` flags exist as fallbacks. Everything is written to --out (default
./essent-run):

    essent-run/
      captures/<timestamp>/   page text, screenshots, JSON responses
      state/storage_state.json  persisted session, so the next run skips login
      mapping.yaml            created on first run; edit then re-run

Nothing is sent anywhere except mijn.essent.nl and auth.essent.nl.
"""

from __future__ import annotations

import argparse
import asyncio
import getpass
import logging
import os
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from app import api, extract, preview  # noqa: E402
from app.auth import AuthError, CaptchaRequired, CredentialsRejected  # noqa: E402
from app.browser import BrowserSession, CredentialsMissing, SessionExpired  # noqa: E402
from app.capture import capture  # noqa: E402
from app.settings import Settings  # noqa: E402

log = logging.getLogger("essent.local")


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="run_local",
        description="Log in to Mijn Essent and extract your tariffs (no Home Assistant).",
    )
    parser.add_argument("--email", help="Essent e-mail address (or ESSENT_EMAIL).")
    parser.add_argument(
        "--password",
        help="Discouraged: visible in the process list. Prefer the prompt or ESSENT_PASSWORD.",
    )
    parser.add_argument(
        "--contract-id",
        default=os.environ.get("ESSENT_CONTRACT_ID", ""),
        help="Optional: only needed if auto-discovery from the logged-in page fails.",
    )
    parser.add_argument(
        "--address-id",
        default=os.environ.get("ESSENT_ADDRESS_ID", ""),
        help="Optional: only needed if auto-discovery from the logged-in page fails.",
    )
    parser.add_argument("--contract-ref", default=os.environ.get("ESSENT_CONTRACT_REF", ""))
    parser.add_argument(
        "--url",
        action="append",
        default=[],
        help="Explicit page(s) to visit instead of discovering them.",
    )
    parser.add_argument(
        "--base-url",
        default=os.environ.get("ESSENT_PORTAL_URL", ""),
        help="Override the Mijn Essent base URL (mainly for testing).",
    )
    parser.add_argument(
        "--mapping",
        type=Path,
        default=None,
        help="mapping.yaml to evaluate (default: <out>/mapping.yaml).",
    )
    parser.add_argument(
        "--out",
        type=Path,
        default=Path("essent-run"),
        help="Working directory for captures, session and mapping (default: ./essent-run).",
    )
    parser.add_argument(
        "--headed",
        action="store_true",
        help="Show the browser (needs a display; useful if Turnstile challenges you).",
    )
    parser.add_argument("--timeout", type=int, default=60, help="Navigation timeout in seconds.")
    parser.add_argument(
        "--captcha-timeout", type=int, default=30, help="Seconds to wait for Turnstile."
    )
    parser.add_argument(
        "--assume-vat",
        choices=("auto", "incl", "excl"),
        default="auto",
        help="Fallback when the page shows no IncludeVAT/ExcludeVAT marker.",
    )
    parser.add_argument(
        "--json", action="store_true", help="Also dump the extraction as JSON."
    )
    return parser


def ask_credentials() -> tuple[str, str]:
    if not sys.stdin.isatty():
        print(
            "No credentials given and stdin is not a terminal.\n"
            "Pass --email and set ESSENT_PASSWORD, or run with -it in Docker.",
            file=sys.stderr,
        )
        raise SystemExit(2)
    email = input("Essent e-mailadres: ").strip()
    password = getpass.getpass("Wachtwoord (niet zichtbaar): ")
    if not email or not password:
        print("E-mailadres en wachtwoord zijn beide nodig.", file=sys.stderr)
        raise SystemExit(2)
    return email, password


def make_settings(args, email: str, password: str) -> Settings:
    out = args.out.expanduser().resolve()
    out.mkdir(parents=True, exist_ok=True)

    settings = Settings(
        essent_email=email,
        essent_password=password,
        contract_id=args.contract_id,
        address_id=args.address_id,
        contract_ref=args.contract_ref,
        headless=not args.headed,
        navigation_timeout=args.timeout,
        captcha_timeout=args.captcha_timeout,
        assume_vat=args.assume_vat,
        mapping_file=str((args.mapping or (out / "mapping.yaml")).expanduser().resolve()),
        data_dir=str(out),
        dry_run=True,
        portal_url=args.base_url,
    )
    if args.url:
        settings.contract_url = args.url[0]
        settings.tariffs_url = args.url[-1]
        settings.extra_urls = args.url[1:]

    settings.finalize()
    settings.ensure_dirs()
    return settings


async def scrape(settings: Settings, args) -> tuple[dict, Path]:
    stamp = time.strftime("%Y%m%d-%H%M%S")
    outdir = settings.captures_dir / stamp

    async with BrowserSession(settings) as session:
        page = await session.ensure_authenticated(discover_pages=False)
        assert session.context is not None

        captured = None
        explicit_urls = bool(settings.contract_url or settings.tariffs_url)
        if not explicit_urls:
            try:
                responses = await api.fetch_tariffs(
                    session.context,
                    settings.portal_url,
                    timeout=settings.navigation_timeout,
                )
                captured = {"pages": [], "responses": responses, "meta": {}}
                log.info("Tarieven opgehaald via de JSON-API")
            except api.ApiError as exc:
                log.warning("API mislukt (%s); pagina-capture als terugval", exc)

        if captured is None:
            await session.discover_pages(page)
            captured = await capture(
                session.context,
                page,
                settings.urls or [page.url],
                outdir,
                timeout=settings.navigation_timeout,
            )
            await session.flush_tariffs()
            captured["responses"].extend(session.tariff_responses)

    if not captured["pages"]:
        api.save_capture(outdir, captured["responses"])

    result = extract.extract(
        captured["pages"],
        captured["responses"],
        assume_btw=settings.assume_btw,
    )
    (outdir / "extract.json").write_text(extract.dump(result), encoding="utf-8")

    log.info("")
    log.info("=== RESULTAAT ===")
    print(preview.render(result, Path(settings.mapping_file)))
    log.info("")
    log.info("Capture opgeslagen in %s", outdir)
    log.info("Mapping: %s", settings.mapping_file)
    log.info(
        "Pagina's: %s, JSON-responses: %s",
        len(captured["pages"]),
        len(captured["responses"]),
    )
    return result, outdir


async def run(args) -> int:
    email = args.email or os.environ.get("ESSENT_EMAIL", "")
    password = args.password or os.environ.get("ESSENT_PASSWORD", "")

    settings = make_settings(args, email, password)

    log.info(
        "Tarieven: %s",
        "expliciete URL's" if settings.urls else "via de JSON-API na login",
    )

    try:
        try:
            result, outdir = await scrape(settings, args)
        except CredentialsMissing:
            log.info("Geen opgeslagen sessie; inloggen gevraagd.")
            email, password = ask_credentials()
            settings.essent_email = email
            settings.essent_password = password
            result, outdir = await scrape(settings, args)
    except CredentialsRejected as exc:
        print(f"\nInloggen geweigerd door Auth0: {exc}", file=sys.stderr)
        print(
            "Controleer het wachtwoord. Niet blijven herhalen: Auth0 blokkeert\n"
            "het account 24 uur na een paar mislukte pogingen.",
            file=sys.stderr,
        )
        return 1
    except CaptchaRequired as exc:
        print(f"\nCloudflare Turnstile blokkeerde het inloggen: {exc}", file=sys.stderr)
        print("Probeer --headed vanaf je eigen machine, of een ander netwerk.", file=sys.stderr)
        return 1
    except SessionExpired as exc:
        print(f"\nSessie verlopen: {exc}", file=sys.stderr)
        return 1
    except AuthError as exc:
        print(f"\nLogin mislukt: {exc}", file=sys.stderr)
        return 1

    if args.json:
        print(extract.dump({"values": result["values"], "counts": result["counts"]}))

    if not result["values"]:
        print(
            "\nGeen tarieven herkend. Stuur de capture-map door zodat de parser\n"
            "aangepast kan worden aan de echte pagina.",
            file=sys.stderr,
        )
        return 1
    return 0


def main() -> int:
    logging.basicConfig(
        level=logging.INFO,
        format="%(asctime)s %(levelname)-7s %(message)s",
        datefmt="%H:%M:%S",
    )
    logging.getLogger("asyncio").setLevel(logging.WARNING)
    args = build_parser().parse_args()
    try:
        return asyncio.run(run(args))
    except KeyboardInterrupt:
        print("\nAfgebroken.", file=sys.stderr)
        return 130


if __name__ == "__main__":
    raise SystemExit(main())
