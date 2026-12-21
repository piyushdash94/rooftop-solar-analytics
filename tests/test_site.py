"""The published article is hand-written (site/index.html); only site/data.json is rebuilt.

These tests make sure the two stay in step: every number the page binds exists in the data,
the data matches the bills, and the frozen archive pages are still there.
"""

import json
import re
from pathlib import Path

import pandas as pd
import pytest

ROOT = Path(__file__).resolve().parents[1]
HTML = (ROOT / "site" / "index.html").read_text(encoding="utf-8")


@pytest.fixture(scope="module")
def data():
    return json.loads((ROOT / "site" / "data.json").read_text(encoding="utf-8"))


def _get(d, path):
    for k in path.split("."):
        d = d[int(k)] if isinstance(d, list) else d[k]
    return d


def test_every_bound_number_exists_in_data(data):
    keys = set(re.findall(r'data-k="([\w.]+)"', HTML))
    assert keys, "the page binds no numbers"
    for k in keys:
        assert _get(data, k) is not None, k


def test_data_is_current_with_the_bills(data):
    """Run scripts/update_data.py after adding a bill; this fails until you do."""
    bills = pd.read_csv(ROOT / "data" / "bills.csv")
    assert len(data["monthly"]) == len(bills)
    assert data["latest"]["gen"] == pytest.approx(bills.generation_kwh.iloc[-1], abs=0.06)
    assert data["latest"]["start"] == bills.period_start.iloc[-1]


def test_daily_generation_is_used(data):
    gen = pd.read_csv(ROOT / "data" / "daily_generation.csv")
    metered = [x for x in data["daily"] if x["gen"] is not None]
    assert len(metered) == gen.generation_kwh.notna().sum()   # import-only days carry no generation
    # bound was 5 until December 2026 ran ~10% under the model (see CLAUDE.md)
    assert data["check"]["n"] >= 20 and abs(data["check"]["total_err"]) < 8


def test_charts_and_theme():
    assert HTML.count('class="plot') == 13
    assert HTML.count('class="pies"') == 2   # winter/summer pies, drawn as SVG
    assert "https://cdnjs.cloudflare.com/ajax/libs/plotly.js/4.1.1/plotly-cartesian.min.js" in HTML
    assert "prefers-color-scheme: dark" not in HTML
    assert '<meta name="color-scheme" content="light">' in HTML


def test_archive_pages_are_frozen_and_linked():
    for p in ("site/archive/index.html", "site/cities/index.html"):
        assert "Archived snapshot" in (ROOT / p).read_text(encoding="utf-8")
    assert 'href="archive/"' in HTML and 'href="cities/"' in HTML


def _jsfmt(v):
    """The page's fmt(): thousands get separators, whole numbers drop the .0."""
    if isinstance(v, (int, float)) and not isinstance(v, bool):
        if abs(v) >= 1000:
            return f"{round(v):,}"
        return str(int(v)) if float(v).is_integer() else repr(float(v))
    return str(v)


def test_default_text_matches_data(data):
    """Each bound number's fallback text equals what the script would write, so the page reads
    correctly even if data.json fails to load. Run scripts/update_data.py, then sync defaults."""
    for k, txt in re.findall(r'data-k="([\w.]+)">([^<]*)<', HTML):
        assert txt == _jsfmt(_get(data, k)), f"{k}: page says {txt!r}"


def test_new_charts_have_their_data(data):
    """Peak sun hours, the calendar, panel temperature and the weather cross-check read data.json.
    Every day up to the last bill is either metered or estimated, never both."""
    D = data
    assert len(D["sun"]["months"]) == 12 and all(m["typ"] for m in D["sun"]["months"])
    billed = [x for x in D["daily"] if x["d"] <= "2026-10-31"]
    assert all((x["gen"] is None) != (x["est"] is None) for x in billed)
    assert D["heat"]["months"][0]["m"] == "Feb"
    assert all(m["tday"] > m["t24"] for m in D["heat"]["months"])
    assert len(D["xcheck"]["months"]) == len(D["monthly"])


def test_season_pies_close_and_typical_year_adds_up(data):
    S = data["seasons"]
    for k in ("winter", "summer"):
        assert S[k]["home"] + S[k]["out"] == 100
        assert S[k]["direct"] + S[k]["credit"] + S[k]["billed"] == 100
    T = S["typical"]
    assert len(T["months"]) == 12 and T["winter"]["days"] + T["summer"]["days"] == 365
    assert all(abs(m["paid"] + m["saved"] - m["without"]) <= 1 for m in T["months"])
    assert T["winter"]["cover"] > T["summer"]["cover"]
