"""Validation tests.

The headline test here is `test_detects_july_export_doubling`. This dataset
contains a genuine utility billing error; the pipeline is expected to find it.
If that test ever fails, either the data was silently corrected upstream or the
validator regressed -- both are worth knowing about.
"""

from __future__ import annotations

import pandas as pd
import pytest

from solar_analytics.loaders import (
    assert_cumulative_integrity,
    derive_from_meters,
    load_bills,
    load_meter_readings,
    validate_bills,
)

# Cumulative readings at the end of 30 Nov 2026: generation and import from the portal table on
# 1 Dec (independent), export = the October bill reading plus the portal daily export.
EXPECTED_CUMULATIVE = {
    "generation_kwh": 3510.45,
    "import_kwh": 5549.54,
    "export_kwh": 1532.91,
}


@pytest.fixture(scope="module")
def bills() -> pd.DataFrame:
    return load_bills()


@pytest.fixture(scope="module")
def readings() -> pd.DataFrame:
    return load_meter_readings()


def test_bills_load_ten_periods(bills):
    assert len(bills) == 10
    assert bills["days"].sum() == 295   # 9 Feb (panels live) - 30 Nov, corrected reading dates


def test_cumulative_totals_match_meters(bills):
    """Per-period values must sum to the final cumulative readings."""
    totals = assert_cumulative_integrity(bills)
    for key, expected in EXPECTED_CUMULATIVE.items():
        assert totals[key] == pytest.approx(expected, abs=0.05), (
            f"{key}: bills sum to {totals[key]}, meter reads {expected}"
        )


def test_meter_deltas_are_monotonic(readings):
    """Cumulative meters can only increase."""
    for _, grp in readings.groupby("parameter"):
        vals = grp.sort_values("reading_date")["reading_kwh"]
        assert (vals.diff().dropna() >= 0).all()


def test_derived_deltas_match_bills(bills, readings):
    """Meter-derived per-period values must equal what bills.csv records."""
    derived = derive_from_meters(readings)
    col_for = {"generation": "generation_kwh", "import": "import_kwh", "export": "export_kwh"}
    for _, d in derived.iterrows():
        billed = bills.loc[bills["period_end"] == d["period_end"], col_for[d["parameter"]]]
        assert not billed.empty, f"no bill row for period ending {d['period_end']}"
        assert billed.iloc[0] == pytest.approx(d["delta_kwh"], abs=0.05)


def test_detects_july_export_doubling(bills):
    """The known defect: July's printed export is exactly 2x the meter delta.

    Meter annexure : 841.93 -> 943.98 = 102.05 kWh
    Bill summary   : 204.10 kWh
    Effect         : summary page only; the energy charge uses the correct 521 units
    """
    issues = validate_bills(bills)
    assert len(issues) == 1, f"expected exactly one defect, got {len(issues)}"

    issue = issues[0]
    assert issue.period_start == "2026-07-01"
    assert issue.field == "export_kwh"
    assert issue.expected == pytest.approx(102.05, abs=0.01)
    assert issue.found == pytest.approx(204.10, abs=0.01)
    assert issue.found / issue.expected == pytest.approx(2.0, abs=0.01)
    assert "2x" in issue.message


def test_all_other_periods_reconcile(bills):
    """Only July is defective; the other seven cycles are clean."""
    issues = validate_bills(bills)
    flagged = {i.period_start for i in issues}
    assert flagged == {"2026-07-01"}


def test_under_billing_amount(bills):
    """What the doubled figure would have been worth had it been billed (it was not)."""
    issue = validate_bills(bills)[0]
    over_credited_units = issue.found - issue.expected
    marginal_rate = 6.10 * 1.04
    assert over_credited_units == pytest.approx(102.05, abs=0.01)
    assert over_credited_units * marginal_rate == pytest.approx(647.4, abs=5)


def test_occupancy_adjusts_only_may():
    """Mostly empty 8 days in May (dated from the daily data); every other period is full."""
    from solar_analytics.loaders import load_occupancy, occupied_days

    bills = load_bills()
    occ = occupied_days(bills, load_occupancy())
    expected = bills["days"].astype(float).copy()
    may = bills["period_start"] == pd.Timestamp("2026-05-01")
    assert may.sum() == 1
    expected[may] -= 8.0
    assert occ.tolist() == pytest.approx(expected.tolist())


def test_may_demand_per_occupied_day_follows_heat():
    """Per occupied day, May demand sits between April and June, as the heat predicts."""
    from solar_analytics.loaders import load_occupancy, occupied_days

    b = load_bills()
    demand = b["import_kwh"] + b["generation_kwh"] - b["export_kwh"]
    per_day = demand / occupied_days(b, load_occupancy())
    apr, may, jun = per_day.iloc[2], per_day.iloc[3], per_day.iloc[4]
    assert may == pytest.approx(36.6, abs=0.2)
    assert apr < may
    assert abs(may - jun) < 2.0


def test_absence_days_match_daily_data():
    """The occupancy row is the away window located in the daily portal data, not a guess."""
    from solar_analytics.loaders import load_occupancy
    from solar_analytics.story import EVENTS

    a, b = (pd.Timestamp(x) for x in EVENTS["away"])
    assert load_occupancy()["absent_days"].iloc[0] == (b - a).days + 1


def test_daily_portal_reconciles_on_corrected_dates():
    """Every complete period matches the bill on both registers; the printed dates do not.
    February is the exception by design: the net meter was read on 8 Feb, a day before the
    panels went live and the portal's first day, so the bill carries 3.5 kWh more import."""
    from solar_analytics.loaders import reconcile_daily

    b = load_bills()
    r = reconcile_daily(b)
    assert 3.4 < -r.import_diff.iloc[0] < 3.6 and abs(r.export_diff.iloc[0]) < 0.05
    full = r[(r.portal_days == r.days)].iloc[1:]
    assert len(full) == 8
    assert full[["import_diff", "export_diff"]].abs().max().max() < 0.05
    p = b.copy()
    p["period_start"] = pd.to_datetime(p.printed_start)
    p["period_end"] = pd.to_datetime(p.printed_end)
    rp = reconcile_daily(p)
    assert abs(rp.import_diff.iloc[1]) / b.import_kwh.iloc[1] > 0.05   # March, printed dates


def test_daily_readings_chain_onto_the_exact_meter_table():
    """Daily solar-meter and import values for November add up, from the October bill's closing
    readings, to the portal's exact start-of-day cumulative readings on 1 December."""
    from solar_analytics.config import DATA_DIR as DATA  # noqa: PLC0415

    gen = pd.read_csv(DATA / "daily_generation.csv", parse_dates=["date"], index_col="date")
    meter = pd.read_csv(DATA / "daily_meter.csv", parse_dates=["date"], index_col="date")
    cum = pd.read_csv(DATA / "portal_cumulative.csv").set_index(["start_of_day", "parameter"])
    reads = pd.read_csv(DATA / "meter_readings.csv").set_index(["reading_date", "parameter"])
    cum, reads = cum.reading_kwh, reads.reading_kwh
    nov = slice("2026-11-01", "2026-11-30")
    g = reads["2026-10-31", "generation"] + gen.generation_kwh[nov].sum()
    i = reads["2026-10-31", "import"] + meter.import_kwh[nov].sum()
    assert abs(g - cum["2026-12-01", "generation"]) < 0.01
    assert abs(i - cum["2026-12-01", "import"]) < 0.01


def test_december_days_equal_the_steps_between_cumulative_readings():
    """Every exact December day is the step between two start-of-day readings; where the
    portal skipped rows (import, 3-4 Dec) the month picture's estimates still sum to the step,
    and its chained readings land on every reading the portal showed."""
    from solar_analytics.config import DATA_DIR as DATA  # noqa: PLC0415

    gen = pd.read_csv(DATA / "daily_generation.csv", parse_dates=["date"], index_col="date")
    cum = pd.read_csv(DATA / "portal_cumulative.csv", parse_dates=["start_of_day"])
    dec = gen.loc["2026-12-01":]
    for param, col in (("generation", "generation_kwh"), ("import", "import_kwh")):
        r = cum[cum.parameter == param].set_index("start_of_day").reading_kwh.sort_index()
        r = r.loc["2026-12-01":]
        for a, b in zip(r.index, r.index[1:], strict=False):
            span = dec[col].loc[a : b - pd.Timedelta(days=1)]
            if span.notna().all():
                assert abs(span.sum() - (r[b] - r[a])) < 0.005, (param, a)

    from solar_analytics.story import month_picture  # noqa: PLC0415

    p = month_picture("2026-12-01")
    t = p["days"]
    for param, col in (("generation", "gen"), ("import", "imp")):
        r = cum[cum.parameter == param].set_index("start_of_day").reading_kwh.loc["2026-12-01":]
        for day, v in r.items():
            if day in t.index:
                assert abs(t.loc[day, "r_" + col] - v) < 0.005, (param, day)
        assert abs(p["close"][param] - r[t.index[-1] + pd.Timedelta(days=1)]) < 0.005
    assert t.est.sum() == 2 and abs((t.gen - t.self - t.exp).abs().max()) < 1e-9
