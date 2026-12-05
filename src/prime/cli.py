from __future__ import annotations

import argparse
from datetime import date, timedelta
import json
import os
from pathlib import Path
import subprocess
import sys

import clickhouse_connect
from dotenv import load_dotenv

from prime.config import get_engine
from prime.payments import compare_reports, payments_clickhouse, payments_postgres
from prime.rates import add_rates, update_rate


CURRENCIES = ["USD", "CNY", "JPY"]


def variant_settings(variant: int) -> tuple[date, date, str]:
    first_day = date(2025, 4, 7) + timedelta(days=variant - 1)
    last_day = first_day + timedelta(days=6)
    currency = CURRENCIES[(variant - 1) % 3]

    return first_day, last_day, currency


def get_clickhouse_client():
    load_dotenv()

    return clickhouse_connect.get_client(host=os.environ["CH_HOST"], port=int(os.environ["CH_PORT"]), username=os.environ["CH_USER"], password=os.environ["CH_PASSWORD"], database=os.environ.get("CH_DATABASE", "default"), secure=True)


def report_command(variant: int, rates_db: str, output: str | None):
    first_day, last_day, currency = variant_settings(variant)

    engine = get_engine()
    client = get_clickhouse_client()

    pg = payments_postgres(engine, first_day)
    ch = payments_clickhouse(client, first_day)

    compare_reports(pg, ch)

    report = add_rates(pg, currency, rates_db)

    print(f"variant={variant}; period={first_day}..{last_day}; currency={currency}")
    print(report.to_string(index=False))

    if output:
        Path(output).parent.mkdir(parents=True, exist_ok=True)
        report.to_csv(output, index=False)
        print(f"\nСохранено: {output}")


def benchmark_command(variant: int, repeats: int):
    first_day, last_day, _ = variant_settings(variant)
    results = []

    for storage in ("postgres", "clickhouse"):
        proc = subprocess.run([sys.executable, "-m", "prime.benchmark", storage, first_day.isoformat(), str(repeats), "7"], capture_output=True, text=True, check=True)
        results.append(json.loads(proc.stdout.strip()))

    print(f"variant={variant}; period={first_day}..{last_day}")

    for row in results:
        print(f"{row['storage']}: repeats={row['times_ms']}; median={row['median_ms']} ms; peak={row['peak_mib']} MiB")


def benchmark_scale_command(variant: int, periods: list[int], repeats: int):
    first_day, _, _ = variant_settings(variant)

    print(f"variant={variant}; first_day={first_day}; repeats={repeats}")

    rows = []

    for days in periods:
        for storage in ("postgres", "clickhouse"):
            proc = subprocess.run([sys.executable, "-m", "prime.benchmark", storage, first_day.isoformat(), str(repeats), str(days)], capture_output=True, text=True, check=True)
            rows.append(json.loads(proc.stdout.strip()))

    print("days | storage | median_ms | peak_mib | repeats")

    for row in rows:
        print(f"{row['days']:>4} | {row['storage']:<10} | {row['median_ms']:>9.2f} | {row['peak_mib']:>8.2f} | {row['times_ms']}")


def refresh_rate_command(variant: int, day: date, rates_db: str):
    _, _, currency = variant_settings(variant)
    result = update_rate(rates_db, day, currency)

    print(f"request_day={day}; currency={currency}")
    print(f"before={result['before']}")
    print(f"after={result['after']}")
    print(f"requests={result['attempts']}")
    print(f"records_before={result['records_before']}; records_after={result['records_after']}")


def build_parser():
    parser = argparse.ArgumentParser(prog="prime-hw4")
    sub = parser.add_subparsers(dest="command", required=True)

    report = sub.add_parser("report")
    report.add_argument("--variant", type=int, required=True)
    report.add_argument("--rates-db", default="data/hw4_rates.sqlite")
    report.add_argument("--output", default="data/hw4_weekly_report.csv")

    bench = sub.add_parser("benchmark")
    bench.add_argument("--variant", type=int, required=True)
    bench.add_argument("--repeats", type=int, default=3)

    scale = sub.add_parser("benchmark-scale")
    scale.add_argument("--variant", type=int, required=True)
    scale.add_argument("--periods", type=int, nargs="+", default=[7, 30, 90, 365])
    scale.add_argument("--repeats", type=int, default=5)

    refresh = sub.add_parser("refresh-rate")
    refresh.add_argument("--variant", type=int, required=True)
    refresh.add_argument("--day", type=date.fromisoformat, required=True)
    refresh.add_argument("--rates-db", default="data/hw4_rates.sqlite")

    return parser


def main():
    args = build_parser().parse_args()

    if args.command == "report":
        report_command(args.variant, args.rates_db, args.output)

    elif args.command == "benchmark":
        benchmark_command(args.variant, args.repeats)

    elif args.command == "benchmark-scale":
        benchmark_scale_command(args.variant, args.periods, args.repeats)

    elif args.command == "refresh-rate":
        refresh_rate_command(args.variant, args.day, args.rates_db)


def report_main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--variant", type=int, required=True)
    parser.add_argument("--rates-db", default="data/hw4_rates.sqlite")
    parser.add_argument("--output", default="data/hw4_weekly_report.csv")

    args = parser.parse_args()

    report_command(args.variant, args.rates_db, args.output)


def benchmark_main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--variant", type=int, required=True)
    parser.add_argument("--repeats", type=int, default=3)

    args = parser.parse_args()

    benchmark_command(args.variant, args.repeats)


if __name__ == "__main__":
    main()