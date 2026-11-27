"""Runtime settings for the Essent add-on.

Options are provided by the Supervisor in /data/options.json. Paths are
overridable through environment variables so the parser can be exercised
outside Home Assistant.
"""

from __future__ import annotations

import json
import os
from dataclasses import dataclass, field, fields
from datetime import datetime, timedelta
from pathlib import Path


def _path_env(name: str, default: str) -> Path:
    return Path(os.environ.get(name, default))


DATA_DIR = _path_env("ESSENT_DATA_DIR", "/data")
CONFIG_DIR = _path_env("ESSENT_CONFIG_DIR", "/config")
OPTIONS_FILE = _path_env("ESSENT_OPTIONS_FILE", str(DATA_DIR / "options.json"))

# Schedule choices shown in the add-on options. "off" disables the timer
# entirely; run_on_start still controls the one run at startup.
INTERVALS = ("daily", "weekly", "monthly", "quarterly", "yearly", "off")
DEFAULT_INTERVAL = "daily"
DEFAULT_RUN_AT = "06:00"


def parse_run_at(value: str) -> tuple[int, int]:
    """Return (hour, minute) for a HH:MM option, falling back to 06:00."""
    try:
        hour, minute = (int(part) for part in str(value).split(":", 1))
    except (TypeError, ValueError):
        return 6, 0
    if 0 <= hour <= 23 and 0 <= minute <= 59:
        return hour, minute
    return 6, 0


def _add_months(moment: datetime, months: int) -> datetime:
    month_index = moment.month - 1 + months
    year = moment.year + month_index // 12
    month = month_index % 12 + 1
    return moment.replace(year=year, month=month, day=1)


def next_run_at(
    interval: str, run_at: str, now: datetime | None = None
) -> datetime | None:
    """Next calendar-aligned run for a schedule choice.

    weekly     -> Monday, monthly -> 1st, quarterly -> Jan/Apr/Jul/Oct 1st,
    yearly -> 1 January. Returns None when the schedule is off.
    """
    interval = str(interval or DEFAULT_INTERVAL).strip().lower()
    if interval == "off":
        return None
    if interval not in INTERVALS:
        interval = DEFAULT_INTERVAL

    current = now or datetime.now()
    hour, minute = parse_run_at(run_at)
    target = current.replace(hour=hour, minute=minute, second=0, microsecond=0)

    if interval == "daily":
        if target <= current:
            target += timedelta(days=1)
    elif interval == "weekly":
        target += timedelta(days=(0 - target.weekday()) % 7)
        if target <= current:
            target += timedelta(days=7)
    elif interval == "monthly":
        target = target.replace(day=1)
        if target <= current:
            target = _add_months(target, 1)
    elif interval == "quarterly":
        target = target.replace(month=((target.month - 1) // 3) * 3 + 1, day=1)
        if target <= current:
            target = _add_months(target, 3)
    else:  # yearly
        target = target.replace(month=1, day=1)
        if target <= current:
            target = target.replace(year=target.year + 1)
    return target


@dataclass
class Settings:
    essent_email: str = ""
    essent_password: str = ""
    contract_id: str = ""
    address_id: str = ""
    contract_ref: str = ""
    contract_url: str = ""
    tariffs_url: str = ""
    extra_urls: list[str] = field(default_factory=list)
    portal_url: str = ""
    # Filled at runtime by app.discover, not an option the user sets.
    discovered_urls: list[str] = field(default_factory=list)
    interval: str = DEFAULT_INTERVAL
    run_at: str = DEFAULT_RUN_AT
    run_on_start: bool = True
    headless: bool = True
    captcha_timeout: int = 30
    navigation_timeout: int = 60
    dry_run: bool = False
    mapping_file: str = ""
    assume_vat: str = "auto"
    log_level: str = "info"
    data_dir: str = ""

    # ------------------------------------------------------------------ load
    @classmethod
    def load(cls) -> "Settings":
        raw: dict = {}
        if OPTIONS_FILE.exists():
            try:
                raw = json.loads(OPTIONS_FILE.read_text(encoding="utf-8"))
            except (OSError, ValueError):
                raw = {}

        known = {f.name for f in fields(cls)}
        settings = cls(**{k: v for k, v in raw.items() if k in known})
        settings.finalize()
        return settings

    def finalize(self) -> None:
        self.interval = str(self.interval or DEFAULT_INTERVAL).strip().lower()
        if self.interval not in INTERVALS:
            self.interval = DEFAULT_INTERVAL
        self.run_at = str(self.run_at or DEFAULT_RUN_AT).strip() or DEFAULT_RUN_AT

        if not self.contract_url and self.contract_id and self.address_id:
            url = (
                "https://mijn.essent.nl/mijn-contract"
                f"?contract={self.contract_id}&address={self.address_id}"
            )
            if self.contract_ref:
                url += f"&contract_id={self.contract_ref}"
            self.contract_url = url

        if not self.tariffs_url and self.contract_id and self.address_id:
            self.tariffs_url = (
                "https://mijn.essent.nl/mijn-contract/tarieven"
                f"?contract={self.contract_id}&address={self.address_id}"
            )

        self.extra_urls = [u for u in (self.extra_urls or []) if u]

        if not self.mapping_file:
            self.mapping_file = str(CONFIG_DIR / "essent" / "mapping.yaml")

    # ----------------------------------------------------------------- paths
    def base_dir(self) -> Path:
        """Writable root; overridable so tools can run outside the add-on."""
        return Path(self.data_dir) if self.data_dir else DATA_DIR

    @property
    def captures_dir(self) -> Path:
        return self.base_dir() / "captures"

    @property
    def diagnostics_dir(self) -> Path:
        return self.base_dir() / "diagnostics"

    @property
    def state_dir(self) -> Path:
        return self.base_dir() / "state"

    @property
    def storage_state_file(self) -> Path:
        return self.state_dir / "storage_state.json"

    @property
    def tokens_file(self) -> Path:
        return self.base_dir() / "tokens.json"

    @property
    def last_run_file(self) -> Path:
        return self.base_dir() / "last_run.json"

    @property
    def mapping_path(self) -> Path:
        return Path(self.mapping_file)

    @property
    def assume_btw(self) -> str | None:
        """VAT state to use when the page does not say it clearly."""
        value = (self.assume_vat or "auto").strip().lower()
        return value if value in ("incl", "excl") else None

    @property
    def urls(self) -> list[str]:
        urls: list[str] = []
        for url in [
            self.contract_url,
            self.tariffs_url,
            *self.discovered_urls,
            *self.extra_urls,
        ]:
            if url and url not in urls:
                urls.append(url)
        return urls

    def ensure_dirs(self) -> None:
        for path in (self.captures_dir, self.diagnostics_dir, self.state_dir):
            path.mkdir(parents=True, exist_ok=True)
        self.mapping_path.parent.mkdir(parents=True, exist_ok=True)
