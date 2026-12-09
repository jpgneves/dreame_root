"""Automatic zero-touch installation of the bundled Lovelace card on HAOS / Supervised.

When `install_card` is enabled (default) and `/homeassistant` is mounted (`homeassistant_config:rw`):
1. Atomically installs/updates `/homeassistant/www/dreame-local-card.js` from the bundled copy.
2. Registers (or bumps `?v=<CARD_VERSION>` on) `/local/dreame-local-card.js` in Home Assistant's
   Lovelace storage resources via the Supervisor WebSocket API (`ws://supervisor/core/websocket`).
   If HACS already manages `dreame-local-card.js` (`/hacsfiles/...`), leaves HACS's entry untouched.
"""
import asyncio
import logging
import os
import re
from pathlib import Path

from . import hass_ws, say
from .discovery import HA_WS

log = logging.getLogger(__name__)

CARD_FILENAME = "dreame-local-card.js"
BUNDLED_CARD = Path(__file__).parent / "ui" / CARD_FILENAME
DEFAULT_HA_CONFIG = Path("/homeassistant")
WS_TIMEOUT = 10.0
RETRY_DELAYS = (0.0, 5.0, 15.0)
_VERSION_RE = re.compile(rb'const\s+CARD_VERSION\s*=\s*"([0-9A-Za-z._-]+)"')


def card_version(js_bytes: bytes) -> str:
    m = _VERSION_RE.search(js_bytes)
    return m.group(1).decode("ascii") if m else "1.1.0"


def resource_url(version: str) -> str:
    return f"/local/{CARD_FILENAME}?v={version}"


def install_file(ha_config: Path = DEFAULT_HA_CONFIG, source: Path = BUNDLED_CARD) -> str | None:
    """Atomically ensures `<ha_config>/www/dreame-local-card.js` matches `source`.
    Returns `/local/dreame-local-card.js?v=<ver>` when `<ha_config>` exists, else None."""
    if not ha_config.is_dir() or not source.is_file():
        return None
    data = source.read_bytes()
    url = resource_url(card_version(data))
    www = ha_config / "www"
    www.mkdir(parents=True, exist_ok=True)
    dest = www / CARD_FILENAME
    try:
        if dest.is_file() and dest.read_bytes() == data:
            return url
    except OSError:
        pass
    tmp = www / f".{CARD_FILENAME}.tmp.{os.getpid()}"
    try:
        tmp.write_bytes(data)
        os.chmod(tmp, 0o644)
        os.replace(tmp, dest)
        log.info("installed Lovelace card to %s (%s)", dest, url)
    finally:
        if tmp.exists():
            try:
                tmp.unlink()
            except OSError:
                pass
    return url


async def register_lovelace_resource(url: str, token: str | None = None, ws_url: str = HA_WS) -> str:
    """Ensures `url` is registered as a Lovelace JS module resource in Home Assistant."""
    tok = os.environ.get("SUPERVISOR_TOKEN", "") if token is None else token
    if not say.TOKEN.fullmatch(tok):
        return "no_token"
    res = await asyncio.wait_for(hass_ws.call(ws_url, tok, {"type": "lovelace/resources"}), WS_TIMEOUT)
    items = res.get("result")
    if not res.get("success") or not isinstance(items, list):
        log.info("Lovelace storage resources unavailable (YAML mode?); add %s manually if needed", url)
        return "unsupported"

    local_path = f"/local/{CARD_FILENAME}"
    existing = None
    for item in items:
        if not isinstance(item, dict) or not isinstance(item.get("url"), str):
            continue
        item_url = item["url"]
        base = item_url.split("?", 1)[0]
        if "/hacsfiles/" in base and base.endswith(f"/{CARD_FILENAME}"):
            return "hacs_managed"
        if base == local_path:
            existing = item
            break

    if existing is None:
        ans = await asyncio.wait_for(
            hass_ws.call(ws_url, tok, {"type": "lovelace/resources/create", "res_type": "module", "url": url}),
            WS_TIMEOUT,
        )
        if ans.get("success"):
            log.info("registered Lovelace dashboard resource %s", url)
            return "created"
        return "unsupported"

    if existing.get("url") == url and existing.get("res_type", "module") == "module":
        return "up_to_date"

    rid = existing.get("id")
    if rid is None:
        return "unsupported"
    ans = await asyncio.wait_for(
        hass_ws.call(
            ws_url,
            tok,
            {"type": "lovelace/resources/update", "resource_id": rid, "res_type": "module", "url": url},
        ),
        WS_TIMEOUT,
    )
    if ans.get("success"):
        log.info("updated Lovelace dashboard resource to %s", url)
        return "updated"
    return "unsupported"


async def provision(ha_config: Path = DEFAULT_HA_CONFIG, ws_url: str = HA_WS) -> str:
    """Installs the card file into `/homeassistant/www/` and registers its Lovelace resource."""
    try:
        url = install_file(ha_config)
    except OSError as e:
        log.warning("could not install Lovelace card file: %s", type(e).__name__)
        return "file_error"
    if url is None:
        return "skipped"

    last_err = None
    for delay in RETRY_DELAYS:
        if delay:
            await asyncio.sleep(delay)
        try:
            return await register_lovelace_resource(url, ws_url=ws_url)
        except (*say.ERRORS, TimeoutError) as e:
            last_err = e
    if last_err is not None:
        log.warning("Lovelace resource registration deferred (%s); card file is installed at %s",
                    type(last_err).__name__, url)
    return "ws_error"
