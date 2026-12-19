"""Free macro data pipeline for the fundamental bias (plan point 1).

Sources (all free, no paid vendor):

* US Treasury daily real yield curve XML (no key) -> 10Y TIPS real yield.
* FRED -> breakeven inflation (T10YIE), CPI (CPIAUCSL), effective fed funds
  (DFF), and the broad dollar index (DTWEXBGS) as a free DXY proxy. The
  official FRED API is used when ``fred_api_key`` is set; otherwise the
  public ``fredgraph.csv`` endpoint is used with no key.
* Federal Reserve FOMC calendar page -> next meeting date.

The service saves one row per refresh in ``macro_snapshots``. The bias score
is a simple, documented average of normalized inputs. It is a filter input,
not a profit claim. No value dated after ``as_of`` is used.
"""

from __future__ import annotations

import json
import re
import xml.etree.ElementTree as ET
from datetime import UTC, date, datetime, time, timedelta
from typing import Any, Awaitable, Callable

import httpx
from sqlalchemy import desc, select
from sqlalchemy.orm import Session

from app.models import MacroSnapshot

TREASURY_REAL_YIELD_URL = (
    "https://home.treasury.gov/resource-center/data-chart-center/interest-rates/pages/xml"
    "?data=daily_treasury_real_yield_curve&field_tdr_date_value={year}"
)
FRED_API_URL = (
    "https://api.stlouisfed.org/fred/series/observations"
    "?series_id={series_id}&api_key={api_key}&file_type=json&sort_order=desc&limit={limit}"
)
FRED_CSV_URL = "https://fred.stlouisfed.org/graph/fredgraph.csv?id={series_id}"
FOMC_CALENDAR_URL = "https://www.federalreserve.gov/monetarypolicy/fomccalendars.htm"

# Saturation points: a move this large sets a component to +1 or -1.
REAL_YIELD_SATURATION = 0.30
DOLLAR_SATURATION_PCT = 2.0
BREAKEVEN_SATURATION = 0.30
FED_FUNDS_SATURATION = 0.50

_FOMC_PATTERN = re.compile(r"(?:monetary|fomcpresconf)(\d{8})")


class MacroDataError(Exception):
    """Raised when no macro source returns usable data."""


def _clamp(value: float, low: float = -1.0, high: float = 1.0) -> float:
    return max(low, min(high, value))


def _redact(text: str, secret: str = "") -> str:
    """Remove an API key from an error message before it is stored."""
    if secret:
        text = text.replace(secret, "***")
    return re.sub(r"(api_key=)[^&\s]+", r"\1***", text)


def parse_fred_csv(text: str) -> list[tuple[date, float]]:
    """Parse a two-column FRED CSV ("date,value") with a header or no header."""
    points: list[tuple[date, float]] = []
    lines = [line.strip() for line in text.splitlines() if line.strip()]
    if not lines:
        return points
    start = 0
    header = lines[0].lower()
    if "date" in header:
        start = 1
    for line in lines[start:]:
        parts = line.split(",")
        if len(parts) < 2:
            continue
        date_text = parts[0].strip().strip('"')
        value_text = parts[1].strip().strip('"')
        if not value_text or value_text in {".", "NaN", "nan"}:
            continue
        try:
            points.append((date.fromisoformat(date_text[:10]), float(value_text)))
        except ValueError:
            continue
    points.sort()
    return points


def parse_fred_json(text: str) -> list[tuple[date, float]]:
    """Parse a FRED API v1 JSON observation list."""
    payload = json.loads(text)
    points: list[tuple[date, float]] = []
    for row in payload.get("observations") or []:
        date_text = row.get("date")
        value_text = row.get("value")
        if not date_text or value_text in (None, "", "."):
            continue
        try:
            points.append((date.fromisoformat(str(date_text)[:10]), float(value_text)))
        except (TypeError, ValueError):
            continue
    points.sort()
    return points


def parse_treasury_real_yield_xml(text: str) -> list[tuple[date, float]]:
    """Parse the Treasury daily real yield XML feed for the 10Y par real yield."""
    root = ET.fromstring(text)
    points: list[tuple[date, float]] = []
    for properties in root.iter():
        if not str(properties.tag).endswith("properties"):
            continue
        values: dict[str, str] = {}
        for child in properties:
            tag = str(child.tag).rsplit("}", 1)[-1]
            values[tag] = (child.text or "").strip()
        date_text = values.get("NEW_DATE")
        yield_text = values.get("TC_10YEAR")
        if not date_text or not yield_text:
            continue
        try:
            points.append((date.fromisoformat(date_text[:10]), float(yield_text)))
        except ValueError:
            continue
    points.sort()
    return points


def parse_fomc_calendar_html(text: str) -> list[date]:
    """Parse FOMC statement dates from the Federal Reserve calendar page."""
    dates: set[date] = set()
    for match in _FOMC_PATTERN.findall(text):
        try:
            dates.add(datetime.strptime(match, "%Y%m%d").date())
        except ValueError:
            continue
    return sorted(dates)


def _usable(points: list[tuple[date, float]], as_of: date) -> list[tuple[date, float]]:
    return [point for point in points if point[0] <= as_of]


def _latest_point(points: list[tuple[date, float]], as_of: date) -> tuple[date, float] | None:
    usable = _usable(points, as_of)
    return usable[-1] if usable else None


def _change(points: list[tuple[date, float]], bars: int, as_of: date) -> float | None:
    usable = _usable(points, as_of)
    if bars < 1 or len(usable) < bars + 1:
        return None
    return usable[-1][1] - usable[-1 - bars][1]


def _pct_change(points: list[tuple[date, float]], bars: int, as_of: date) -> float | None:
    usable = _usable(points, as_of)
    if bars < 1 or len(usable) < bars + 1:
        return None
    base = usable[-1 - bars][1]
    if base == 0:
        return None
    return ((usable[-1][1] / base) - 1.0) * 100.0


def _yoy_pct(points: list[tuple[date, float]], as_of: date) -> float | None:
    usable = _usable(points, as_of)
    if len(usable) < 13:
        return None
    base = usable[-13][1]
    if base == 0:
        return None
    return ((usable[-1][1] / base) - 1.0) * 100.0


def compute_macro_bias(
    inputs: dict[str, float | None],
    *,
    fomc_stand_aside: bool = False,
) -> dict[str, Any]:
    """Turn normalized macro inputs into a score in [-1, +1].

    A positive score means a stronger USD backdrop (higher real yield, rising
    dollar, and so on). Each component is scaled to [-1, +1] before averaging.
    When an FOMC meeting is inside the stand-aside window, the score is halved
    and ``allowed`` is false so ``sentiment-bias`` returns HOLD.
    """
    components: dict[str, float] = {}

    real_yield_change = inputs.get("real_yield_change")
    if real_yield_change is not None:
        components["real_yield"] = _clamp(float(real_yield_change) / REAL_YIELD_SATURATION)

    dollar_change_pct = inputs.get("dxy_change_pct")
    if dollar_change_pct is not None:
        components["dollar"] = _clamp(float(dollar_change_pct) / DOLLAR_SATURATION_PCT)

    breakeven_change = inputs.get("breakeven_change")
    if breakeven_change is not None:
        # Rising breakeven inflation is a mild USD negative for this score.
        components["breakeven"] = _clamp(-float(breakeven_change) / BREAKEVEN_SATURATION)

    fed_funds_change = inputs.get("fed_funds_change")
    if fed_funds_change is not None:
        components["fed"] = _clamp(float(fed_funds_change) / FED_FUNDS_SATURATION)

    score = sum(components.values()) / len(components) if components else 0.0
    allowed = True
    if fomc_stand_aside:
        score *= 0.5
        allowed = False

    return {
        "macro_bias": round(_clamp(score), 4),
        "components": {name: round(value, 4) for name, value in components.items()},
        "allowed": allowed,
    }


def _as_utc(value: datetime | None) -> datetime | None:
    if value is None:
        return None
    if value.tzinfo is None:
        return value.replace(tzinfo=UTC)
    return value.astimezone(UTC)


def _iso(value: datetime | None) -> str | None:
    if value is None:
        return None
    return _as_utc(value).isoformat()


class MacroDataService:
    """Fetch, score and store free macro data.

    ``fetcher`` is optional and lets tests replace the network with fixtures.
    It takes ``(url, headers)`` and returns the response text.
    """

    def __init__(
        self,
        settings: Any,
        fetcher: Callable[[str, dict[str, str]], Awaitable[str]] | None = None,
        clock: Callable[[], datetime] | None = None,
    ) -> None:
        self.settings = settings
        self._fetcher = fetcher
        self._clock = clock or (lambda: datetime.now(UTC))

    async def _fetch(self, url: str, headers: dict[str, str] | None = None) -> str:
        if self._fetcher is not None:
            return await self._fetcher(url, headers or {})
        timeout = float(getattr(self.settings, "macro_http_timeout_seconds", 10.0) or 10.0)
        async with httpx.AsyncClient(timeout=timeout, follow_redirects=True) as client:
            response = await client.get(url, headers=headers or {})
            response.raise_for_status()
            return response.text

    async def _fetch_treasury_real_yield(self, as_of: date) -> list[tuple[date, float]]:
        points: list[tuple[date, float]] = []
        current_url = TREASURY_REAL_YIELD_URL.format(year=as_of.year)
        points.extend(parse_treasury_real_yield_xml(await self._fetch(current_url)))
        if len(_usable(points, as_of)) < int(getattr(self.settings, "macro_changes_window_bars", 20)) + 1:
            previous_url = TREASURY_REAL_YIELD_URL.format(year=as_of.year - 1)
            points.extend(parse_treasury_real_yield_xml(await self._fetch(previous_url)))
        points.sort()
        return points

    async def _fetch_fred_series(self, series_id: str, limit: int = 500) -> list[tuple[date, float]]:
        api_key = (getattr(self.settings, "fred_api_key", "") or "").strip()
        if api_key:
            url = FRED_API_URL.format(series_id=series_id, api_key=api_key, limit=limit)
            points = parse_fred_json(await self._fetch(url))
        else:
            url = FRED_CSV_URL.format(series_id=series_id)
            points = parse_fred_csv(await self._fetch(url))
        points.sort()
        return points[-limit:] if len(points) > limit else points

    async def _fetch_fomc_dates(self) -> list[date]:
        headers = {"User-Agent": "Beacon macro refresh"}
        return parse_fomc_calendar_html(await self._fetch(FOMC_CALENDAR_URL, headers))

    async def build_snapshot(self, as_of_date: date | None = None) -> dict[str, Any]:
        clock_now = _as_utc(self._clock()) or datetime.now(UTC)
        as_of = as_of_date or clock_now.date()
        # Replay reads use the as-of date for the FOMC window, not the wall clock.
        reference_now = clock_now
        if as_of_date is not None:
            reference_now = _as_utc(datetime.combine(as_of_date, clock_now.timetz())) or clock_now
        api_key = (getattr(self.settings, "fred_api_key", "") or "").strip()
        errors: list[str] = []

        async def _safe(coro: Awaitable[list[Any]]) -> list[Any]:
            try:
                return await coro
            except Exception as exc:  # keep other sources working
                errors.append(_redact(str(exc).strip() or exc.__class__.__name__, api_key))
                return []

        real_yield = await _safe(self._fetch_treasury_real_yield(as_of))
        breakeven = await _safe(
            self._fetch_fred_series(str(getattr(self.settings, "macro_series_breakeven", "T10YIE")))
        )
        cpi = await _safe(self._fetch_fred_series(str(getattr(self.settings, "macro_series_cpi", "CPIAUCSL"))))
        fed = await _safe(
            self._fetch_fred_series(str(getattr(self.settings, "macro_series_fed_funds", "DFF")))
        )
        dollar = await _safe(
            self._fetch_fred_series(str(getattr(self.settings, "macro_series_dollar", "DTWEXBGS")))
        )
        fomc_dates = await _safe(self._fetch_fomc_dates())

        if not any((real_yield, breakeven, cpi, fed, dollar)):
            detail = "; ".join(errors) if errors else "all sources returned no rows"
            raise MacroDataError(f"No macro source returned data: {detail}")

        change_bars = int(getattr(self.settings, "macro_changes_window_bars", 20) or 20)
        fed_bars = int(getattr(self.settings, "macro_fed_change_window_bars", 90) or 90)
        real_latest = _latest_point(real_yield, as_of)
        breakeven_latest = _latest_point(breakeven, as_of)
        dollar_latest = _latest_point(dollar, as_of)
        fed_latest = _latest_point(fed, as_of)

        inputs: dict[str, float | None] = {
            "real_yield_10y": real_latest[1] if real_latest else None,
            "real_yield_change": _change(real_yield, change_bars, as_of),
            "breakeven_10y": breakeven_latest[1] if breakeven_latest else None,
            "breakeven_change": _change(breakeven, change_bars, as_of),
            "cpi_yoy": _yoy_pct(cpi, as_of),
            "fed_funds": fed_latest[1] if fed_latest else None,
            "fed_funds_change": _change(fed, fed_bars, as_of),
            "dxy_value": dollar_latest[1] if dollar_latest else None,
            "dxy_change_pct": _pct_change(dollar, change_bars, as_of),
        }

        future_fomc = [item for item in fomc_dates if item >= as_of]
        fomc_next = future_fomc[0] if future_fomc else None
        stand_aside = False
        if fomc_next is not None:
            # Use the typical 14:00 ET statement time (18:00 UTC) as the anchor.
            fomc_at = datetime.combine(fomc_next, time(18, 0), tzinfo=UTC)
            hours = (fomc_at - reference_now).total_seconds() / 3600.0
            window = float(getattr(self.settings, "macro_fomc_stand_aside_hours", 24.0) or 24.0)
            stand_aside = 0 <= hours <= window

        bias = compute_macro_bias(inputs, fomc_stand_aside=stand_aside)
        proxy_label = str(getattr(self.settings, "macro_dxy_proxy", "FRED DTWEXBGS (broad dollar index proxy)"))
        ttl_minutes = int(getattr(self.settings, "macro_data_ttl_minutes", 360) or 360)
        as_of_dt = datetime.combine(as_of, datetime.min.time(), tzinfo=UTC)
        fomc_dt = (
            datetime.combine(fomc_next, datetime.min.time(), tzinfo=UTC) if fomc_next is not None else None
        )
        raw = {
            "inputs": inputs,
            "components": bias["components"],
            "fomc_stand_aside": stand_aside,
            "proxy_label": proxy_label,
            "errors": errors,
            "rows": {
                "real_yield": len(real_yield),
                "breakeven": len(breakeven),
                "cpi": len(cpi),
                "fed_funds": len(fed),
                "dollar": len(dollar),
                "fomc": len(fomc_dates),
            },
        }
        return {
            "as_of": as_of_dt,
            "source": "treasury+fred",
            "dxy_value": inputs["dxy_value"],
            "real_yield_10y": inputs["real_yield_10y"],
            "breakeven_10y": inputs["breakeven_10y"],
            "cpi_yoy": inputs["cpi_yoy"],
            "fed_funds": inputs["fed_funds"],
            "fomc_next_date": fomc_dt,
            "macro_bias": bias["macro_bias"],
            "macro_bias_allowed": bias["allowed"],
            "proxy_label": proxy_label,
            "raw_json": json.dumps(raw, default=str),
            "fetched_at": clock_now,
            "expires_at": clock_now + timedelta(minutes=ttl_minutes),
            "stale": False,
        }

    async def refresh(self, db: Session, *, force: bool = False) -> dict[str, Any]:
        """Refresh the snapshot unless a fresh one is already saved."""
        now = _as_utc(self._clock()) or datetime.now(UTC)
        existing = self.latest(db)
        if not force and existing is not None:
            expires = self._parse_dt(existing.get("expires_at"))
            if not existing.get("stale") and expires is not None and expires > now:
                return {**existing, "cached": True}

        fields = await self.build_snapshot()
        row = MacroSnapshot(**fields)
        db.add(row)
        db.commit()
        db.refresh(row)
        result = self._serialize(row)
        result["cached"] = False
        return result

    def latest(self, db: Session) -> dict[str, Any] | None:
        """Return the newest saved snapshot as a plain dict, or None."""
        row = db.scalar(select(MacroSnapshot).order_by(desc(MacroSnapshot.id)).limit(1))
        return self._serialize(row) if row is not None else None

    def _serialize(self, row: MacroSnapshot) -> dict[str, Any]:
        now = _as_utc(self._clock()) or datetime.now(UTC)
        expires = _as_utc(row.expires_at)
        stale_now = bool(expires is not None and expires <= now)
        details: dict[str, Any] = {}
        try:
            details = json.loads(row.raw_json or "{}")
        except (TypeError, ValueError):
            details = {}
        return {
            "id": row.id,
            "as_of": _iso(row.as_of),
            "source": row.source,
            "dxy_value": row.dxy_value,
            "real_yield_10y": row.real_yield_10y,
            "breakeven_10y": row.breakeven_10y,
            "cpi_yoy": row.cpi_yoy,
            "fed_funds": row.fed_funds,
            "fomc_next_date": _iso(row.fomc_next_date),
            "macro_bias": round(float(row.macro_bias or 0.0), 4),
            "macro_bias_allowed": bool(row.macro_bias_allowed),
            "proxy_label": row.proxy_label or "",
            "stale": bool(row.stale),
            "stale_now": stale_now,
            "details": details,
            "fetched_at": _iso(row.fetched_at),
            "expires_at": _iso(row.expires_at),
        }

    @staticmethod
    def _parse_dt(value: Any) -> datetime | None:
        if value is None:
            return None
        if isinstance(value, datetime):
            return _as_utc(value)
        try:
            return _as_utc(datetime.fromisoformat(str(value).replace("Z", "+00:00")))
        except ValueError:
            return None


__all__ = [
    "MacroDataError",
    "MacroDataService",
    "compute_macro_bias",
    "parse_fomc_calendar_html",
    "parse_fred_csv",
    "parse_fred_json",
    "parse_treasury_real_yield_xml",
]
