from __future__ import annotations

from datetime import date, timedelta
from pathlib import Path
import sqlite3
import time
import xml.etree.ElementTree as ET

import requests


CBR_URL = "https://www.cbr.ru/scripts/XML_daily.asp"


def init_rate_db(db_path: str | Path) -> None:
    db_path = Path(db_path)
    db_path.parent.mkdir(parents=True, exist_ok=True)

    with sqlite3.connect(db_path) as conn:
        conn.execute("""
            CREATE TABLE IF NOT EXISTS rates (
                request_day TEXT NOT NULL,
                currency TEXT NOT NULL,
                rate_day TEXT NOT NULL,
                rub_per_unit REAL NOT NULL,
                PRIMARY KEY (request_day, currency)
            )
        """)

        conn.execute("""
            CREATE TABLE IF NOT EXISTS rate_failures (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                request_day TEXT NOT NULL,
                currency TEXT NOT NULL,
                error TEXT NOT NULL,
                created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP
            )
        """)


def saved_rates(db_path: str | Path, currency: str) -> dict[date, dict]:
    init_rate_db(db_path)

    with sqlite3.connect(db_path) as conn:
        rows = conn.execute("SELECT request_day, rate_day, rub_per_unit FROM rates WHERE currency = ?", (currency,)).fetchall()

    return {date.fromisoformat(request_day): {"rate_day": date.fromisoformat(rate_day), "rub_per_unit": float(rate)} for request_day, rate_day, rate in rows}


def count_rates(db_path: str | Path, currency: str | None = None) -> int:
    init_rate_db(db_path)

    with sqlite3.connect(db_path) as conn:
        if currency is None:
            return conn.execute("SELECT COUNT(*) FROM rates").fetchone()[0]

        return conn.execute("SELECT COUNT(*) FROM rates WHERE currency = ?", (currency,)).fetchone()[0]


def save_rate(db_path: str | Path, request_day: date, currency: str, rate_day: date, rub_per_unit: float) -> None:
    init_rate_db(db_path)

    with sqlite3.connect(db_path) as conn:
        conn.execute("""
            INSERT INTO rates (request_day, currency, rate_day, rub_per_unit)
            VALUES (?, ?, ?, ?)
            ON CONFLICT(request_day, currency) DO UPDATE SET
                rate_day = excluded.rate_day,
                rub_per_unit = excluded.rub_per_unit
        """, (request_day.isoformat(), currency, rate_day.isoformat(), float(rub_per_unit)))


def log_failure(db_path: str | Path, request_day: date, currency: str, error: str) -> None:
    init_rate_db(db_path)

    with sqlite3.connect(db_path) as conn:
        conn.execute("INSERT INTO rate_failures (request_day, currency, error) VALUES (?, ?, ?)", (request_day.isoformat(), currency, error))


def _number(text: str) -> float:
    return float(text.replace(",", ".").strip())


def parse_rate_xml(xml_text: str, currency: str) -> tuple[date, float]:
    root = ET.fromstring(xml_text)
    raw_rate_day = root.attrib["Date"]
    rate_day = date(int(raw_rate_day[6:10]), int(raw_rate_day[3:5]), int(raw_rate_day[0:2]))

    for item in root.findall("Valute"):
        if item.findtext("CharCode") == currency:
            vunit = item.findtext("VunitRate")

            if vunit:
                return rate_day, _number(vunit)

            value = _number(item.findtext("Value"))
            nominal = int(item.findtext("Nominal"))
            return rate_day, value / nominal

    raise ValueError(f"Валюта {currency} не найдена в ответе ЦБ")


def fetch_rate(request_day: date, currency: str, session=requests, timeout: float = 5, attempts: int = 3, pause: float = 1) -> tuple[date, float, int]:
    params = {"date_req": request_day.strftime("%d/%m/%Y")}
    last_error = None

    for attempt in range(1, attempts + 1):
        try:
            response = session.get(CBR_URL, params=params, timeout=timeout)

            if response.status_code == 403:
                raise PermissionError("HTTP 403")

            if response.status_code == 429 or 500 <= response.status_code <= 599:
                last_error = f"HTTP {response.status_code}"

                if attempt < attempts:
                    time.sleep(pause)
                    continue

                raise RuntimeError(last_error)

            response.raise_for_status()
            rate_day, rate = parse_rate_xml(response.text, currency)

            return rate_day, rate, attempt

        except PermissionError:
            raise

        except requests.RequestException as exc:
            last_error = f"{type(exc).__name__}: {exc}"

            if attempt < attempts:
                time.sleep(pause)
                continue

            raise RuntimeError(last_error) from exc

    raise RuntimeError(last_error or "Не удалось получить курс")


def ensure_rates(days: list[date], currency: str, db_path: str | Path, session=requests, timeout: float = 5, attempts: int = 3, pause: float = 1) -> dict[date, dict]:
    existing = saved_rates(db_path, currency)

    for day in days:
        if day in existing:
            continue

        try:
            rate_day, rate, _ = fetch_rate(day, currency, session=session, timeout=timeout, attempts=attempts, pause=pause)
            save_rate(db_path, day, currency, rate_day, rate)

        except PermissionError as exc:
            log_failure(db_path, day, currency, str(exc))

        except Exception as exc:
            log_failure(db_path, day, currency, str(exc))

    return saved_rates(db_path, currency)


def update_rate(db_path: str | Path, request_day: date, currency: str, session=requests, timeout: float = 5, attempts: int = 3, pause: float = 1) -> dict:
    before_count = count_rates(db_path, currency)
    before = saved_rates(db_path, currency).get(request_day)

    rate_day, rate, used_attempts = fetch_rate(request_day, currency, session=session, timeout=timeout, attempts=attempts, pause=pause)
    save_rate(db_path, request_day, currency, rate_day, rate)

    after_count = count_rates(db_path, currency)
    after = saved_rates(db_path, currency)[request_day]

    return {"request_day": request_day, "currency": currency, "before": before, "after": after, "attempts": used_attempts, "records_before": before_count, "records_after": after_count}


def add_rates(report, currency: str, db_path: str | Path):
    days = report["day"].tolist()
    rates = ensure_rates(days, currency, db_path)

    out = report.copy()
    out["currency"] = currency
    out["rate_day"] = out["day"].map(lambda d: rates.get(d, {}).get("rate_day"))
    out["rub_per_unit"] = out["day"].map(lambda d: rates.get(d, {}).get("rub_per_unit"))
    out["revenue_currency"] = out.apply(lambda row: round((row["revenue_kopecks"] / 100) / row["rub_per_unit"], 2) if row["rub_per_unit"] else None, axis=1)
    out["rate_status"] = out["rub_per_unit"].map(lambda value: "ok" if value is not None else "rate unavailable")

    return out


def week_days(first_day: date) -> list[date]:
    return [first_day + timedelta(days=i) for i in range(7)]