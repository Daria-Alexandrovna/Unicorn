from __future__ import annotations

from datetime import date, datetime, time, timedelta, timezone
import json
import os
import statistics
import sys
import time as tm

import clickhouse_connect
from dotenv import load_dotenv
from sqlalchemy import text

from prime.config import get_engine


PG_SQL = text("""
    SELECT
        (paid_at AT TIME ZONE 'UTC')::date AS day,
        COUNT(*) AS attempts,
        COUNT(*) FILTER (WHERE status = 'success') AS successful,
        ROUND(COALESCE(SUM(amount) FILTER (WHERE status = 'success'), 0) * 100)::bigint AS revenue_kopecks
    FROM prime.payments
    WHERE paid_at >= :start AND paid_at < :end
    GROUP BY 1
    ORDER BY 1
""")

CH_SQL = """
    SELECT
        toDate(paid_at, 'UTC') AS day,
        count() AS attempts,
        countIf(status = 'success') AS successful,
        toInt64(round(sumIf(amount, status = 'success') * 100)) AS revenue_kopecks
    FROM prime.payments
    WHERE paid_at >= {start:DateTime} AND paid_at < {end:DateTime}
    GROUP BY day
    ORDER BY day
"""


def period_bounds(first_day: date, days: int):
    start = datetime.combine(first_day, time.min, tzinfo=timezone.utc)
    return start, start + timedelta(days=days)


def peak_mib() -> float:
    if sys.platform == "win32":
        import psutil
        return psutil.Process().memory_info().peak_wset / 2**20

    import resource
    peak = resource.getrusage(resource.RUSAGE_SELF).ru_maxrss
    return peak / (2**20 if sys.platform == "darwin" else 2**10)


def clickhouse_client():
    load_dotenv()
    return clickhouse_connect.get_client(host=os.environ["CH_HOST"], port=int(os.environ["CH_PORT"]), username=os.environ["CH_USER"], password=os.environ["CH_PASSWORD"], database=os.environ.get("CH_DATABASE", "default"), secure=True)


def benchmark_postgres(first_day: date, repeats: int = 3, days: int = 7) -> dict:
    engine = get_engine()
    start, end = period_bounds(first_day, days)

    with engine.connect() as conn:
        conn.execute(text("SELECT 1")).fetchall()
        times = []
        last_rows = None

        for _ in range(repeats):
            t0 = tm.perf_counter()
            last_rows = conn.execute(PG_SQL, {"start": start, "end": end}).fetchall()
            times.append((tm.perf_counter() - t0) * 1000)

    return {"storage": "PostgreSQL", "days": days, "rows": len(last_rows or []), "times_ms": [round(x, 2) for x in times], "median_ms": round(statistics.median(times), 2), "peak_mib": round(peak_mib(), 2)}


def benchmark_clickhouse(first_day: date, repeats: int = 3, days: int = 7) -> dict:
    client = clickhouse_client()
    start, end = period_bounds(first_day, days)

    client.query("SELECT 1").result_rows
    times = []
    last_rows = None

    for _ in range(repeats):
        t0 = tm.perf_counter()
        last_rows = client.query(CH_SQL, parameters={"start": start.replace(tzinfo=None), "end": end.replace(tzinfo=None)}).result_rows
        times.append((tm.perf_counter() - t0) * 1000)

    return {"storage": "ClickHouse", "days": days, "rows": len(last_rows or []), "times_ms": [round(x, 2) for x in times], "median_ms": round(statistics.median(times), 2), "peak_mib": round(peak_mib(), 2)}


def main():
    if len(sys.argv) < 3:
        raise SystemExit("Использование: python -m prime.benchmark postgres|clickhouse YYYY-MM-DD [repeats] [days]")

    storage = sys.argv[1].lower()
    first_day = date.fromisoformat(sys.argv[2])
    repeats = int(sys.argv[3]) if len(sys.argv) > 3 else 3
    days = int(sys.argv[4]) if len(sys.argv) > 4 else 7

    if storage == "postgres":
        result = benchmark_postgres(first_day, repeats, days)
    elif storage == "clickhouse":
        result = benchmark_clickhouse(first_day, repeats, days)
    else:
        raise SystemExit("Хранилище должно быть postgres или clickhouse")

    print(json.dumps(result, ensure_ascii=False))


if __name__ == "__main__":
    main()