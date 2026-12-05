from datetime import date, timedelta

import pandas as pd
import requests
import requests_mock

from prime.rates import CBR_URL, add_rates, ensure_rates, init_rate_db, save_rate


CURRENCY = "JPY"
FIRST_DAY = date(2025, 5, 21)
FAILED_DAY = date(2025, 5, 24)


def xml_for(rate_day: date, rate: str = "0,55") -> str:
    return f"""<?xml version="1.0" encoding="windows-1251"?>
<ValCurs Date="{rate_day.strftime('%d.%m.%Y')}" name="Foreign Currency Market">
  <Valute ID="R01820">
    <NumCode>392</NumCode>
    <CharCode>JPY</CharCode>
    <Nominal>100</Nominal>
    <Name>Японских иен</Name>
    <Value>55,0000</Value>
    <VunitRate>{rate}</VunitRate>
  </Valute>
</ValCurs>"""


def sample_report():
    return pd.DataFrame({
        "day": [FIRST_DAY + timedelta(days=i) for i in range(7)],
        "attempts": [100] * 7,
        "successful": [90] * 7,
        "revenue_kopecks": [100000] * 7,
    })


def prefill_other_days(db_path):
    init_rate_db(db_path)
    for i in range(7):
        day = FIRST_DAY + timedelta(days=i)
        if day != FAILED_DAY:
            save_rate(db_path, day, CURRENCY, day, 0.55)


def test_503_keeps_ruble_revenue_and_retries_three_times(tmp_path):
    db = tmp_path / "rates.sqlite"
    prefill_other_days(db)
    report = sample_report()

    with requests_mock.Mocker(real_http=False) as api:
        failed = api.get(CBR_URL, status_code=503)
        result = add_rates(report, CURRENCY, db)

    row = result.loc[result["day"] == FAILED_DAY].iloc[0]

    assert failed.call_count == 3
    assert pd.isna(row["rub_per_unit"])
    assert pd.isna(row["revenue_currency"])
    assert row["revenue_kopecks"] == 100000
    assert len(result) == 7


def test_second_run_requests_only_missing_day(tmp_path):
    db = tmp_path / "rates.sqlite"
    prefill_other_days(db)
    report = sample_report()

    with requests_mock.Mocker(real_http=False) as api:
        ok = api.get(CBR_URL, text=xml_for(FAILED_DAY), status_code=200)
        result = add_rates(report, CURRENCY, db)

    row = result.loc[result["day"] == FAILED_DAY].iloc[0]

    assert ok.call_count == 1
    assert row["rub_per_unit"] == 0.55
    assert row["revenue_currency"] == round((100000 / 100) / 0.55, 2)


def test_third_run_uses_cache_and_makes_zero_requests(tmp_path):
    db = tmp_path / "rates.sqlite"
    report = sample_report()

    for i in range(7):
        day = FIRST_DAY + timedelta(days=i)
        save_rate(db, day, CURRENCY, day, 0.55)

    with requests_mock.Mocker(real_http=False) as api:
        unexpected = api.get(CBR_URL, status_code=500)
        result = add_rates(report, CURRENCY, db)

    assert unexpected.call_count == 0
    assert len(result) == 7
    assert result["rub_per_unit"].notna().all()
    assert result["revenue_currency"].notna().all()


def test_403_makes_one_request_and_keeps_ruble_revenue(tmp_path):
    db = tmp_path / "rates.sqlite"
    prefill_other_days(db)
    report = sample_report()

    with requests_mock.Mocker(real_http=False) as api:
        denied = api.get(CBR_URL, status_code=403)
        result = add_rates(report, CURRENCY, db)

    row = result.loc[result["day"] == FAILED_DAY].iloc[0]

    assert denied.call_count == 1
    assert pd.isna(row["rub_per_unit"])
    assert pd.isna(row["revenue_currency"])
    assert row["revenue_kopecks"] == 100000
    assert len(result) == 7
    