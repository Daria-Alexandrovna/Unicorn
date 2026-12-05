from datetime import date, timedelta

import pandas as pd
import requests
import requests_mock

from prime.rates import add_rates, count_rates, save_rate, update_rate


CURRENCY = "JPY"
FIRST_DAY = date(2025, 5, 21)
UPDATE_DAY = date(2025, 5, 24)


def xml_for(rate_day: date, rate: float) -> str:
    nominal = 100
    value = rate * nominal
    value_text = f"{value:.4f}".replace(".", ",")
    vunit_text = f"{rate:.6f}".replace(".", ",")

    return f"""<?xml version="1.0" encoding="windows-1251"?>
<ValCurs Date="{rate_day.strftime('%d.%m.%Y')}" name="Foreign Currency Market">
  <Valute ID="R01820">
    <NumCode>392</NumCode>
    <CharCode>JPY</CharCode>
    <Nominal>{nominal}</Nominal>
    <Name>Японских иен</Name>
    <Value>{value_text}</Value>
    <VunitRate>{vunit_text}</VunitRate>
  </Valute>
</ValCurs>"""


def sample_report():
    return pd.DataFrame({
        "day": [FIRST_DAY + timedelta(days=i) for i in range(7)],
        "attempts": [100 + i for i in range(7)],
        "successful": [90 + i for i in range(7)],
        "revenue_kopecks": [100000 + 1000 * i for i in range(7)],
    })


def test_rate_refresh_updates_one_record_only(tmp_path):
    db = tmp_path / "rates.sqlite"
    report = sample_report()

    for i in range(7):
        day = FIRST_DAY + timedelta(days=i)
        save_rate(db, day, CURRENCY, day, 0.55)

    before = add_rates(report, CURRENCY, db)
    before_count = count_rates(db, CURRENCY)

    with requests_mock.Mocker(real_http=False) as api:
        changed = api.get(
            "https://www.cbr.ru/scripts/XML_daily.asp",
            text=xml_for(UPDATE_DAY, 0.60),
            status_code=200,
        )
        result = update_rate(
            db,
            UPDATE_DAY,
            CURRENCY,
            session=requests,
            attempts=3,
            pause=0,
        )

    after = add_rates(report, CURRENCY, db)
    after_count = count_rates(db, CURRENCY)

    assert changed.call_count == 1
    assert before_count == 7
    assert after_count == 7
    assert result["records_before"] == 7
    assert result["records_after"] == 7

    assert before["revenue_kopecks"].equals(after["revenue_kopecks"])

    other_days = before["day"] != UPDATE_DAY
    assert before.loc[other_days, "rub_per_unit"].equals(
        after.loc[other_days, "rub_per_unit"]
    )
    assert before.loc[other_days, "revenue_currency"].equals(
        after.loc[other_days, "revenue_currency"]
    )

    before_target = before.loc[before["day"] == UPDATE_DAY].iloc[0]
    after_target = after.loc[after["day"] == UPDATE_DAY].iloc[0]

    assert before_target["rub_per_unit"] == 0.55
    assert after_target["rub_per_unit"] == 0.60
    assert before_target["revenue_currency"] != after_target["revenue_currency"]
