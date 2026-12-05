from datetime import date, datetime, time, timedelta, timezone

import pandas as pd
from sqlalchemy import text

REPORT_COLUMNS = ["day", "attempts", "successful", "revenue_kopecks"]


def week_bounds(first_day: date) -> tuple[datetime, datetime]:
    start = datetime.combine(first_day, time.min, tzinfo=timezone.utc)
    return start, start + timedelta(days=7)


def complete_week(rows, first_day: date) -> pd.DataFrame:
    days = pd.DataFrame({"day": [first_day + timedelta(days=i) for i in range(7)]})
    df = pd.DataFrame(rows, columns=REPORT_COLUMNS)
    if not df.empty:
        df["day"] = pd.to_datetime(df["day"]).dt.date
    result = days.merge(df, on="day", how="left")
    result[["attempts", "successful", "revenue_kopecks"]] = result[["attempts", "successful", "revenue_kopecks"]].fillna(0).astype("int64")
    return result[REPORT_COLUMNS]


def payments_postgres(engine, first_day: date) -> pd.DataFrame:
    start, end = week_bounds(first_day)
    sql = text("""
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
    with engine.connect() as conn:
        rows = conn.execute(sql, {"start": start, "end": end}).fetchall()
    return complete_week(rows, first_day)


def payments_clickhouse(client, first_day: date) -> pd.DataFrame:
    start, end = week_bounds(first_day)
    sql = """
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
    rows = client.query(sql, parameters={"start": start.replace(tzinfo=None), "end": end.replace(tzinfo=None)}).result_rows
    return complete_week(rows, first_day)


def compare_reports(pg: pd.DataFrame, ch: pd.DataFrame) -> bool:
    if len(pg) != 7 or len(ch) != 7:
        raise ValueError(f"В отчёте должно быть 7 строк: PostgreSQL={len(pg)}, ClickHouse={len(ch)}")
    for i in range(7):
        if pg.loc[i, "day"] != ch.loc[i, "day"]:
            raise ValueError(f"Расходятся даты: PostgreSQL={pg.loc[i, 'day']}, ClickHouse={ch.loc[i, 'day']}")
        for col in ("attempts", "successful", "revenue_kopecks"):
            pg_value = int(pg.loc[i, col])
            ch_value = int(ch.loc[i, col])
            if pg_value != ch_value:
                day = pg.loc[i, "day"]
                raise ValueError(f"Расхождение {day}: {col}: PostgreSQL={pg_value}, ClickHouse={ch_value}")
    return True
