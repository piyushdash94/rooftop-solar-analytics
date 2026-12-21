"""Every number the article uses, computed in one place.

`compute()` returns a plain dict (JSON-serialisable) that the figures, the
article renderer and the Streamlit app all read. Nothing in the article is
typed by hand: prose placeholders such as {sep_pred} are filled from
`bundle["facts"]`.

Inputs (all in data/):
    bills.csv, meter_readings.csv, occupancy.csv          the household
    raw/nasa_power_daily.csv                              weather for the billed days (2026)
    raw/nasa_power_daily_2016_2025.csv                    ten recent weather-years
    raw/nasa_power_monthly_1984_2025.csv                  the long record, monthly
    bbsr_annual_climate_1984_2025.csv                     the long record, annual
"""

from __future__ import annotations

import calendar
from functools import lru_cache

import numpy as np
import pandas as pd

from .config import DATA_DIR, RAW_DIR, SITE, Tariff
from .loaders import load_bills, load_daily_meter, load_occupancy, occupied_days, reconcile_daily
from .physics import effective_irradiation, load_daily, period_rollup

KWP = SITE.kwp
CDD_BASE = 25.0                 # degC, cooling-degree-day base on daily mean air temperature
WHITE_GAIN = 0.12               # modelled bifacial rear gain from a white roof (datasheet-based)
# Pre-registered experiment (published 2026-11-08, before the winter bills): dust, heat or sky?
# AMENDED 2026-11-18, still before any winter bill: daily portal data showed the bills' printed
# reading dates were wrong (March covered 29 days, not 31), so the discovery set was recomputed
# on the corrected periods. The original rule is kept verbatim below and scored as well.
# AMENDED AGAIN 2026-11-24, still before any winter bill: generation started on 9 Feb (22-day first
# period), and the heat derate now uses sunlit-hours air temperature. On this model none of the
# three proxies tracks the residuals and their winter forecasts overlap, so no dust/heat/sky
# verdict is attempted any more. Both earlier rules are kept verbatim and still scored.
PREREG_DATE = "2026-11-08"
AMEND_DATE = "2026-11-18"
AMEND2_DATE = "2026-11-24"
ETA_FROZEN = 0.9289              # η at the second amendment; winter residuals are scored against it
PREREG_AMEND1 = {                # as amended on 2026-11-18 (24-h temperature, 23-day Feb); never recomputed
    "eta": 0.9186, "pdj_dust": -0.8, "pdj_kt": -2.6, "pdj_tcell": 3.2, "heat_above": 1.2,
    "rho": {"dust": -0.23, "tcell": -0.29, "kt": -0.55}, "p": {"dust": 0.28, "tcell": 0.22, "kt": 0.066},
}
PREREG_ORIGINAL = {              # as registered on 2026-11-08 (old periods); never recomputed
    "eta": 0.9132, "pdj_dust": -7.2, "pdj_kt": -2.2, "pdj_tcell": 5.0,
    "dust_below": -4.7, "heat_above": 1.4, "rho": {"dust": -0.63, "tcell": -0.66, "kt": -0.73},
    "p": {"dust": 0.039, "tcell": 0.029, "kt": 0.016},
}
EXP_N = 9                        # the discovery set: Feb-Oct 2026. Hypothesis tests never use later months.
DUST_RAIN_MM = 5.0               # a day with this much rain resets the dust clock (primary choice)
WINTER = [11, 12, 1, 2]          # the test season
GUEST_MONTH = "Oct"             # owner: guests stayed about a week in October (demand only)
# Household events located in the daily portal data (owner-confirmed where noted). Demand only.
EVENTS = {"away": ("2026-05-16", "2026-05-23"),      # owner: house mostly empty
          "guests": ("2026-09-30", "2026-10-08"),    # owner: guests for about a week
          "dip": ("2026-07-10", "2026-07-11"),       # unexplained two-day drop
          "away_dec": ("2026-12-13", "2026-12-19")}  # owner: house emptier from 13 Dec (ongoing; extend the end)
PUBLISHED_OCT_FORECAST = 388.8  # kWh, typical-October forecast published 2026-10-06, before the bill
SURROUND_COOL = 1.3             # degC, module cooling over a cool-roof coating, measured on monofacial panels
                                # (Mahmood et al. 2023); used only as the other bound of the white-roof heat effect
PAINT_COST = (8000, 12000)      # INR, paint and labour
AGEING_PER_YEAR = 0.004         # datasheet warranty: 99% after year 1, 87.4% after year 30
LIFE_YEARS = 30                 # datasheet power-output warranty
HIST_YEARS = (2016, 2025)


def _r(x, n=1):
    return None if x is None or (isinstance(x, float) and np.isnan(x)) else round(float(x), n)


def _loo(X: np.ndarray, y: np.ndarray, days: np.ndarray, actual: np.ndarray) -> np.ndarray:
    """Leave-one-out % error of a linear model y ~ X (per-day units)."""
    out = []
    for i in range(len(y)):
        k = np.arange(len(y)) != i
        A = np.c_[np.ones(k.sum()), X[k]]
        beta = np.linalg.lstsq(A, y[k], rcond=None)[0]
        pred = float(np.r_[1, X[i]] @ beta) * days[i]
        out.append((pred / actual[i] - 1) * 100)
    return np.array(out)


def _loo_physics(e_total: np.ndarray, actual: np.ndarray) -> np.ndarray:
    eta = actual / (e_total * KWP)
    return np.array([(e_total[i] * KWP * np.median(np.delete(eta, i)) / actual[i] - 1) * 100
                     for i in range(len(eta))])


def _trend(x, y):
    from scipy import stats
    r = stats.linregress(x, y)
    return {"slope_decade": r.slope * 10, "p": r.pvalue, "r2": r.rvalue ** 2,
            "fit": (r.intercept + r.slope * np.asarray(x)).tolist()}


def _perm_spearman(x: np.ndarray, y: np.ndarray) -> tuple[float, float]:
    """Spearman rho and exact one-sided permutation p (H1: rho < 0)."""
    from itertools import permutations
    rx = pd.Series(x).rank().to_numpy() - (len(x) + 1) / 2
    ry = pd.Series(y).rank().to_numpy() - (len(y) + 1) / 2
    den = np.sqrt((rx ** 2).sum() * (ry ** 2).sum())
    obs = float((rx * ry).sum() / den)
    perms = np.array(list(permutations(range(len(y)))))
    null = (rx[None, :] * ry[perms]).sum(1) / den
    return obs, float((null <= obs + 1e-12).mean())


def _partial_rank(x, y, z) -> float:
    """Rank correlation of x and y after removing a linear effect of z from both."""
    rx, ry, rz = (pd.Series(v).rank().to_numpy() for v in (x, y, z))
    ex = rx - np.polyval(np.polyfit(rz, rx, 1), rz)
    ey = ry - np.polyval(np.polyfit(rz, ry, 1), rz)
    return float(np.corrcoef(ex, ey)[0, 1])


def _dust_clock(rain: pd.Series, start_clean: bool) -> pd.Series:
    """Days since the last day with >= DUST_RAIN_MM of rain (0 on the first day if the panels start clean)."""
    out, c = [], 0
    for i, v in enumerate(rain.fillna(0).to_numpy()):
        c = 0 if v >= DUST_RAIN_MM or (start_clean and i == 0) else c + 1
        out.append(c)
    return pd.Series(out, rain.index)


def _feels_like_check(n: pd.DataFrame, r2_air: float, tb: float, c) -> dict | None:
    """Does the "feels like" (apparent) temperature, which adds humidity, explain daily use better
    than air temperature? Same hinge, same ordinary days; apparent temperature from ERA5 (Open-Meteo).
    Also: on days above the knee, does humidity line up with what air temperature leaves unexplained?"""
    path = RAW_DIR / "openmeteo_daily_feelslike_2026.csv"
    if not path.exists():
        return None
    o = pd.read_csv(path, parse_dates=["date"], index_col="date")
    m = n.join(o).dropna(subset=["apparent_temperature_mean"])
    y = m.demand.to_numpy()
    best = None
    for k in np.arange(22.0, 38.0, 0.25):
        X = np.c_[np.ones(len(m)), np.maximum(0, m.apparent_temperature_mean - k)]
        cf, res, *_ = np.linalg.lstsq(X, y, rcond=None)
        r2 = 1 - res[0] / ((y - y.mean()) ** 2).sum()
        if best is None or r2 > best[0]:
            best = (float(r2), float(k), cf)
    hot = m[tb < m.T2M]
    res_air = hot.demand - (c[0] + c[1] * (hot.T2M - tb))
    # the feels-like fit, placed back on each day's AIR temperature: mean prediction per 1 °C of air
    pf = best[2][0] + best[2][1] * np.maximum(0, m.apparent_temperature_mean - best[1])
    by = pd.DataFrame({"t": m.T2M.round(), "y": pf, "f": m.apparent_temperature_mean}).groupby("t").agg(
        y=("y", "mean"), f=("f", "mean"), n=("y", "size"))
    by = by[by.n >= 3]
    on_air = [{"t": float(t), "y": float(x.y), "f": float(x.f), "n": int(x.n)} for t, x in by.iterrows()]
    return {"r2": best[0], "tb": best[1], "slope": float(best[2][1]), "base": float(best[2][0]),
            "tmin": float(m.apparent_temperature_mean.min()), "tmax": float(m.apparent_temperature_mean.max()),
            "on_air": on_air,
            "r2_air": float(r2_air), "n": int(len(m)),
            "hum_r": float(np.corrcoef(res_air, hot.relative_humidity_2m_mean)[0, 1]),
            "corr_air": float(np.corrcoef(m.T2M, m.apparent_temperature_mean)[0, 1])}


def _daily_demand(w26: pd.DataFrame, bills: pd.DataFrame) -> dict:
    """Daily household demand from the portal's import/export plus modelled generation.

    The portal has no generation, so each billing period's metered generation is spread over
    its days in proportion to the physics model's daily energy. Demand = import + generation
    - export. A hinge model then asks at what daily mean temperature cooling starts.
    """
    dm = load_daily_meter()
    w = w26.copy()
    w.index = w.index.tz_localize(None).normalize() if w.index.tz is not None else w.index.normalize()
    d = dm.join(w[["e_eff", "T2M", "ALLSKY_SFC_SW_DWN"]], how="left")
    d["gen"] = np.nan
    for b in bills.itertuples():
        ee = w.loc[b.period_start:b.period_end, "e_eff"]
        m = (d.index >= b.period_start) & (d.index <= b.period_end)
        d.loc[m, "gen"] = b.generation_kwh * d.loc[m, "e_eff"] / ee.sum()
    d["self"] = (d.gen - d.export_kwh).clip(lower=0)
    d["demand"] = d.import_kwh + d.self
    d = d[d.index > bills.period_start.iloc[0] + pd.Timedelta(days=1)].dropna(subset=["demand", "T2M"])
    d["event"] = ""
    for k, (a, b) in EVENTS.items():
        d.loc[a:b, "event"] = k
    n = d[d.event == ""]
    best = None
    for tb in np.arange(22.0, 32.0, 0.25):
        X = np.c_[np.ones(len(n)), np.maximum(0, n.T2M - tb)]
        c, res, *_ = np.linalg.lstsq(X, n.demand, rcond=None)
        r2 = 1 - res[0] / ((n.demand - n.demand.mean()) ** 2).sum()
        if best is None or r2 > best[0]:
            best = (float(r2), float(tb), c)
    r2, tb, c = best
    d["pred"] = c[0] + c[1] * np.maximum(0, d.T2M - tb)
    d["res"] = d.demand - d.pred
    n = d[d.event == ""]
    ev = {}
    for k in EVENTS:
        s = d[d.event == k]
        if s.empty:       # an event in a month that has no bill yet
            continue
        ev[k] = {"days": len(s), "start": str(s.index.min().date()), "end": str(s.index.max().date()),
                 "dem": float(s.demand.mean()), "pred": float(s.pred.mean()), "total": float(s.res.sum()),
                 "imp_min": float(s.import_kwh.min()), "exp": float(s.export_kwh.mean())}
    rest = n[(n.index >= "2026-10-01")]
    sunny = d[d.ALLSKY_SFC_SW_DWN >= 4.5]
    share = sunny.export_kwh / sunny.gen
    cut = sunny[(share < 0.05) & (sunny.import_kwh < sunny.import_kwh.median())]
    wd = n.groupby(n.index.dayofweek).res.mean()
    feels = _feels_like_check(n, r2, tb, c)
    return {"base": float(c[0]), "slope": float(c[1]), "tb": tb, "r2": r2, "sd": float(n.res.std()),
            "feels": feels,
            "n": int(len(n)), "events": ev, "oct_rest": float(rest.res.mean()),
            "outage_days": [str(i.date()) for i in cut.index], "wd_range": float(wd.max() - wd.min()),
            "imp_p5": float(n.import_kwh.quantile(0.05)),
            "points": [{"d": i.strftime("%Y-%m-%d"), "t": _r(r.T2M, 2), "y": _r(r.demand, 2), "e": r.event}
                       for i, r in d.iterrows()]}


def _daytime_air_check(w26: pd.DataFrame, bills: pd.DataFrame) -> dict:
    """What changed when the heat derate moved from 24-hour to sunlit-hours air temperature?

    Since 24 Nov 2026 the model uses sunlit-hours temperature (T_DAY, see physics.load_daily).
    This re-runs the old 24-hour-mean version and reports the difference: the monthly gap
    between the two temperatures, the heat loss each implies, and how far residuals moved.
    """
    P_NOCT, P_TC = SITE.module.noct, SITE.module.temp_coeff_pmax
    w = w26.copy()
    w.index = w.index.tz_localize(None).normalize() if w.index.tz is not None else w.index.normalize()
    w["f_24"] = 1 + P_TC * (w.T2M + (P_NOCT - 20) / 800 * w.g_w - 25)
    w["e_24"] = w.poa * w.f_24
    e_now, e_24 = [], []
    for b in bills.itertuples():
        s = w.loc[b.period_start:b.period_end]
        e_now.append(s.e_eff.sum())
        e_24.append(s.e_24.sum())
    g = bills.generation_kwh.values
    r_now = g / (np.array(e_now) * KWP)
    r_24 = g / (np.array(e_24) * KWP)
    res_now = r_now / np.median(r_now) - 1
    res_24 = r_24 / np.median(r_24) - 1
    m = w.index.month
    gap = (w.t_air - w.T2M).groupby(m).mean()
    loss = lambda f: (1 - (w.poa * f).groupby(m).sum() / w.poa.groupby(m).sum()) * 100  # noqa: E731
    l_now, l_24 = loss(w.f_temp), loss(w.f_24)
    return {"gap": {int(k): float(v) for k, v in gap.items()},
            "t_air": {int(k): float(v) for k, v in w.t_air.groupby(m).mean().items()},
            "t_24": {int(k): float(v) for k, v in w.T2M.groupby(m).mean().items()},
            "loss_model": {int(k): float(v) for k, v in l_now.items()},
            "loss_24h": {int(k): float(v) for k, v in l_24.items()},
            "shift_max": float(np.max(np.abs(res_now - res_24)) * 100),
            "may_24h": float(res_24[3] * 100), "eta_24h": float(np.median(r_24))}


def _weather_crosscheck(w26: pd.DataFrame, bills: pd.DataFrame) -> dict | None:
    """A second, independent weather source: ECMWF's ERA5 reanalysis via Open-Meteo.

    NASA POWER (satellite, about 50 km) stays the model's input. ERA5 (a weather model with
    observations folded in, about 25 km) is run through the same physics to see which findings
    depend on the source. ERA5 is known to read high under cloud (Urraca et al. 2018).
    """
    path = RAW_DIR / "openmeteo_hourly_2026.csv"
    if not path.exists():
        return None
    h = pd.read_csv(path, index_col=0, parse_dates=True)
    G = h.shortwave_radiation                        # W/m², mean over the hour ending at the label
    T = (h.temperature_2m + h.temperature_2m.shift(1).fillna(h.temperature_2m)) / 2
    day = h.index.floor("D")
    om = pd.DataFrame({"ALLSKY_SFC_SW_DWN": G.groupby(day).sum() / 1000,
                       "T2M": h.temperature_2m.groupby(day).mean(),
                       "T_DAY": (T * G).groupby(day).sum() / G.groupby(day).sum(),
                       "PRECTOTCORR": h.precipitation.groupby(day).sum(),
                       "active": (G >= 50).groupby(day).sum()})
    om.index = om.index.tz_localize(SITE.timezone)
    eo = effective_irradiation(om)
    ro = period_rollup(eo, bills)
    rn = period_rollup(w26, bills)
    loo = lambda r: float(np.mean(np.abs(_loo_physics(r.e_eff_total.to_numpy(), r.actual_kwh.to_numpy()))))  # noqa: E731
    a = eo.ALLSKY_SFC_SW_DWN.rename("era5").to_frame().join(w26.ALLSKY_SFC_SW_DWN.rename("nasa"))
    a = a.loc[bills.period_start.iloc[0].tz_localize(SITE.timezone):].dropna()
    ta = eo.T_DAY.rename("era5").to_frame().join(w26.t_air.rename("nasa")).dropna()
    return {"months": [b.period_start.strftime("%b") for b in bills.itertuples()],
            "ghi_nasa": rn.ghi_mean.tolist(), "ghi_era5": ro.ghi_mean.tolist(),
            "resid_nasa": rn.residual_pct.tolist(), "resid_era5": ro.residual_pct.tolist(),
            "loo_nasa": loo(rn), "loo_era5": loo(ro),
            "r_daily": float(np.corrcoef(a.era5, a.nasa)[0, 1]), "ratio": float(a.era5.sum() / a.nasa.sum()),
            "n_days": int(len(a)), "tday_gap": float((ta.era5 - ta.nasa).mean()),
            "daily": eo}


def _daily_holdout(w26: pd.DataFrame, bills: pd.DataFrame, yr_mo: pd.DataFrame) -> dict | None:
    """Blind test on the solar meter's daily readings.

    The models are fitted only on the bills that ended before the first daily reading (Feb-Sep),
    so they never see a daily value or the bill that contains one. Baselines: yesterday's
    reading (persistence) and the typical day for the month from ten weather-years. A second
    test refits a daily regression on every earlier reading and predicts the next day.
    """
    path = DATA_DIR / "daily_generation.csv"
    if not path.exists():
        return None
    g = pd.read_csv(path, parse_dates=["date"], index_col="date")
    w = w26.copy()
    w.index = w.index.tz_localize(None).normalize()
    train = bills[bills.period_end < g.index.min()]
    roll = period_rollup(w26, train)
    eta_b = float(np.median(roll.eta_implied))
    a_b, c_b = np.polyfit(roll.ghi_mean, roll.actual_kwh / train.days.to_numpy(), 1)
    d = g[["generation_kwh"]].join(w[["ALLSKY_SFC_SW_DWN", "e_eff"]]).dropna()
    y = d.generation_kwh.to_numpy()
    sun = d.ALLSKY_SFC_SW_DWN.to_numpy()
    pred = {"physics": d.e_eff.to_numpy() * KWP * eta_b, "line": a_b * sun + c_b,
            "persistence": d.generation_kwh.shift(1).to_numpy(),
            "typical": np.array([yr_mo[m].mean() for m in d.index.month])}
    ok = ~np.isnan(pred["persistence"])

    def score(p, m):
        e = p[m] - y[m]
        return {"n": int(m.sum()), "bias": float((p[m].sum() / y[m].sum() - 1) * 100),
                "mae": float(np.abs(e).mean()),
                "r2": float(1 - (e ** 2).sum() / ((y[m] - y[m].mean()) ** 2).sum())}

    out = {k: score(p, ok) for k, p in pred.items()}
    clear = sun >= 4
    for k in ("physics", "line"):
        out[k]["clear_bias"] = score(pred[k], ok & clear)["bias"]
        out[k]["cloudy_bias"] = score(pred[k], ok & ~clear)["bias"]
    out["skill"] = float(1 - out["physics"]["mae"] / out["persistence"]["mae"])
    # rolling origin: a daily regression on sunlight, refitted on all earlier readings
    start = 10
    rl = np.full(len(y), np.nan)
    for t in range(start, len(y)):
        k, b = np.polyfit(sun[:t], y[:t], 1)
        rl[t] = k * sun[t] + b
    m = ~np.isnan(rl)
    out["rolling"] = {"n": int(m.sum()), "daily_fit_mae": float(np.abs(rl[m] - y[m]).mean()),
                      "physics_mae": float(np.abs(pred["physics"][m] - y[m]).mean())}
    out.update({"eta": eta_b, "a": float(a_b), "c": float(c_b), "train_bills": int(len(train)),
                "n_clear": int((ok & clear).sum()), "n_cloudy": int((ok & ~clear).sum()),
                "from": d.index.min(), "to": d.index.max()})
    return out


def _daily_split_check(w26: pd.DataFrame, bills: pd.DataFrame) -> dict:
    """Does the model's day-by-day generation agree with the portal's daily export?

    Export = generation - solar used at home. Within each month, regress daily export on the
    modelled daily generation (plus a cooling term for daytime use), and compare ways of
    splitting a month's metered generation across its days. Also count physically impossible
    days, where export would exceed the modelled generation.
    """
    dm = load_daily_meter()
    w = w26.copy()
    w.index = w.index.tz_localize(None).normalize() if w.index.tz is not None else w.index.normalize()
    w["flat"] = 1.0
    d = dm.join(w[["e_eff", "ALLSKY_SFC_SW_DWN", "flat", "T2M"]])
    d["period"] = -1
    for i, b in enumerate(bills.itertuples()):
        d.loc[b.period_start:b.period_end, "period"] = i
    d = d[(d.index > bills.period_start.iloc[0] + pd.Timedelta(days=1)) & (d.period >= 0)].dropna()
    out = {}
    for key, col in (("physics", "e_eff"), ("ghi", "ALLSKY_SFC_SW_DWN"), ("flat", "flat")):
        g = pd.Series(index=d.index, dtype=float)
        for i, b in enumerate(bills.itertuples()):
            m = d.period == i
            g[m] = b.generation_kwh * d.loc[m, col] / w.loc[b.period_start:b.period_end, col].sum()
        X = pd.get_dummies(d.period, prefix="m").astype(float)
        X["gen"] = g
        X["hot"] = np.maximum(0, d.T2M - 25.5)
        c, *_ = np.linalg.lstsq(X.values, d.export_kwh.values, rcond=None)
        resid = d.export_kwh - X.values @ c
        within = d.export_kwh - d.export_kwh.groupby(d.period).transform("mean")
        out[key] = {"r2": float(1 - (resid ** 2).sum() / (within ** 2).sum()),
                    "beta": float(c[list(X.columns).index("gen")]),
                    "viol": int((d.export_kwh > g + 0.05).sum())}
    out["n"] = int(len(d))
    return out


def _experiment(w26: pd.DataFrame, hist: pd.DataFrame, monthly: list[dict], roll: pd.DataFrame) -> dict:
    """Dust, heat or sky: three explanations for the residual pattern, tested on the nine discovery
    months and turned into a written-down forecast for the winter bills."""
    w = w26.copy()
    w["dust"] = _dust_clock(w["PRECTOTCORR"], start_clean=True)       # new panels on 8 February
    h = hist.copy()
    h["dust"] = _dust_clock(h["PRECTOTCORR"], start_clean=False)

    def wmean(df, col):      # sunlight-weighted: a dusty or hot day matters more when it is bright
        d = df.dropna(subset=["poa"])
        return float((d[col] * d.poa).sum() / d.poa.sum())

    rows = []
    for i, m in enumerate(monthly):
        d = w.loc[m["start"]:m["end"]]
        r = roll.iloc[i]
        frozen = r.actual_kwh / (r.e_eff_total * KWP * ETA_FROZEN) - 1
        frozen0 = r.actual_kwh / (r.e_eff_total * KWP * PREREG_ORIGINAL["eta"]) - 1
        frozen1 = r.actual_kwh / (r.e_eff_total * KWP * PREREG_AMEND1["eta"]) - 1
        rows.append({"month": m["month"], "start": m["start"], "resid": m["resid"],
                     "frozen": _r(frozen * 100, 1), "frozen_original": _r(frozen0 * 100, 1),
                     "frozen_amend1": _r(frozen1 * 100, 1),
                     "dust": _r(wmean(d, "dust"), 1), "tcell": _r(wmean(d, "t_cell"), 1),
                     "kt": _r(wmean(d, "kt"), 3)})
    disc = pd.DataFrame(rows[:EXP_N])
    # Residuals against the FROZEN efficiency, not the live median: the live one moves whenever a
    # bill is added, which would quietly refit a pre-registered rule.
    y = disc.frozen.to_numpy(float)
    names = {"dust": "Dust", "tcell": "Heat", "kt": "Sky"}
    tests = {}
    for k in names:
        x = disc[k].to_numpy(float)
        rho, p = _perm_spearman(x, y)
        slope, icpt = np.polyfit(x, y, 1)
        tests[k] = {"rho": rho, "p": p, "slope": float(slope), "icpt": float(icpt),
                    "lo": float(x.min()), "hi": float(x.max())}
    order = sorted(tests, key=lambda k: tests[k]["p"])          # Holm, three one-sided tests
    adj, run = {}, 0.0
    for i, k in enumerate(order):
        run = max(run, min(1.0, tests[k]["p"] * (len(order) - i)))
        adj[k] = run
    for k in tests:
        tests[k]["p_holm"] = adj[k]
    part = {"dust_given_sky": _partial_rank(disc.dust, y, disc.kt),
            "sky_given_dust": _partial_rank(disc.kt, y, disc.dust),
            "heat_given_sky": _partial_rank(disc.tcell, y, disc.kt)}
    collin = disc[["dust", "tcell", "kt"]].corr(method="spearman")

    g = h.groupby(h.index.month)
    typ = {mo: {k: wmean(g.get_group(mo), k) for k in ("dust", "t_cell", "kt")} for mo in WINTER}
    pred = []
    for mo in WINTER:
        t = typ[mo]
        row = {"label": calendar.month_abbr[mo]}
        for k, v in (("dust", t["dust"]), ("tcell", t["t_cell"]), ("kt", t["kt"])):
            row[k] = _r(tests[k]["icpt"] + tests[k]["slope"] * v, 1)
            row[k + "_x"] = _r(v, 2)
            row[k + "_extrap"] = bool(v > tests[k]["hi"] * 1.05 or v < tests[k]["lo"] * 0.95)
        pred.append(row)
    outcome = [r for r in rows[EXP_N:] if pd.Timestamp(r["start"]).month in WINTER]
    return {"rows": rows, "tests": tests, "partial": part,
            "collin": {"dust_kt": float(collin.loc["dust", "kt"]),
                       "dust_tcell": float(collin.loc["dust", "tcell"]),
                       "tcell_kt": float(collin.loc["tcell", "kt"])},
            "pred": pred, "outcome": outcome, "sd": float(np.std(y, ddof=1))}


def _gap_backtest(ex: pd.DataFrame) -> dict:
    """Cut every two-day gap out of the exact days, fill it with each rule, score against the truth.

    Export rules: the fitted self-use line (refitted without the gap), the neighbours' self-use
    share, and their average. Import rules (the gap's total is known): even split, equal demand,
    demand on a line between the neighbours. Mean absolute error per day, kWh."""
    d = ex.dropna(subset=["generation_kwh", "export_kwh", "imp"]).copy()
    d["self"] = d.generation_kwh - d.export_kwh
    d["dem"] = d.imp + d.self
    err = {k: [] for k in ("line", "neighbours", "average", "even", "equal_demand", "demand_line")}
    gap2 = []
    idx = d.index
    for i in range(1, len(idx) - 2):
        tb, t0, t1, ta = idx[i - 1], idx[i], idx[i + 1], idx[i + 2]
        if (ta - tb).days != 3:
            continue
        p, rest = d.loc[[t0, t1]], d.drop([t0, t1])
        b, a = np.polyfit(rest.generation_kwh, rest.self, 1)
        fit = a + b * p.generation_kwh
        nb = (d.self[tb] / d.generation_kwh[tb] + d.self[ta] / d.generation_kwh[ta]) / 2 * p.generation_kwh
        for k, sv in (("line", fit), ("neighbours", nb), ("average", (fit + nb) / 2)):
            e = (p.generation_kwh - sv) - p.export_kwh
            err[k] += list(e.abs())
            if k == "average":
                gap2.append(abs(e.sum()))
        sv, tot = (fit + nb) / 2, p.imp.sum()
        w = np.array([2 * d.dem[tb] + d.dem[ta], d.dem[tb] + 2 * d.dem[ta]])
        for k, v in (("even", np.full(2, tot / 2)), ("equal_demand", (tot + sv.sum()) / 2 - sv.values),
                     ("demand_line", (tot + sv.sum()) * w / w.sum() - sv.values)):
            err[k] += list(np.abs(v - p.imp.values))
    return {"n": len(gap2), **{k: _r(np.mean(v), 2) for k, v in err.items()}, "gap2_exp": _r(np.mean(gap2), 2)}


def month_picture(start: str) -> dict:
    """Day-by-day account of an unbilled month, with meter readings, from `start` (first day).

    Exact where the portal gave it: generation (solar meter table), import and export (net
    meter). Where the portal skipped days, the cumulative readings still fix the TOTAL over the
    gap, and the days inside it are estimates, flagged `est`:
    - export = generation - self-use, by whichever rule scores best in `gap_backtest` (two-day gaps
      cut out of the exact days): self-use = a + b*generation fitted on the exact days (the 0.37
      kWh-per-kWh relation found in November), the neighbouring exact days' self-use share times
      the day's generation, or the average of the two;
    - import: the gap's exact total, split by whichever scores best: evenly, at equal demand, or
      with demand on a line between the neighbouring exact days.
    Start-of-day readings: generation and import from the portal table where shown, otherwise
    chained; export chained from the month's opening reading (not an independent reading).
    """
    gen = pd.read_csv(DATA_DIR / "daily_generation.csv", parse_dates=["date"], index_col="date")
    dm = load_daily_meter()
    cum = pd.read_csv(DATA_DIR / "portal_cumulative.csv", parse_dates=["start_of_day"])
    reads = pd.read_csv(DATA_DIR / "meter_readings.csv", parse_dates=["reading_date"])
    t0 = pd.Timestamp(start)
    g = gen.generation_kwh.loc[t0:].dropna()
    if g.empty:
        return {}
    last_exp = dm.export_kwh.dropna().index.max()                # the account needs export: stop at its last day
    days = pd.date_range(t0, min(g.index.max(), last_exp))
    ex = gen[gen.gen_source.str.contains("exact", na=False)].join(dm.export_kwh, how="inner").dropna(
        subset=["generation_kwh", "export_kwh"])
    b, a = np.polyfit(ex.generation_kwh, ex.generation_kwh - ex.export_kwh, 1)
    resid = (ex.generation_kwh - ex.export_kwh) - (a + b * ex.generation_kwh)
    t = pd.DataFrame(index=days)
    t["gen"] = g.reindex(days)
    t["imp"] = dm.import_kwh.reindex(days)
    t["exp"] = dm.export_kwh.reindex(days)
    t["est"] = t.exp.isna()
    bt = _gap_backtest(ex.join(dm.import_kwh.rename("imp")))
    exp_rule = min(("line", "neighbours", "average"), key=bt.get)     # the rule that scored best
    imp_rule = min(("even", "equal_demand", "demand_line"), key=bt.get)
    known = t[~t.est].dropna(subset=["gen", "imp"])
    share = (known.gen - known.exp) / known.gen
    dem_k = known.imp + known.gen - known.exp
    for day in t.index[t.est]:
        before, after = known.index[known.index < day], known.index[known.index > day]
        nb = [x for x in (before[-1:].tolist() + after[:1].tolist())]
        s_nb, s_fit = share[nb].mean() * t.gen[day], a + b * t.gen[day]
        s_use = {"line": s_fit, "neighbours": s_nb, "average": (s_fit + s_nb) / 2}[exp_rule]
        t.loc[day, "exp"] = t.gen[day] - s_use
    t["self"] = t.gen - t.exp
    ci = cum[cum.parameter == "import"].set_index("start_of_day").reading_kwh.sort_index()
    gaps = t.index[t.imp.isna()]
    for lo in ci.index[ci.index <= days[-1]]:                 # each run of missing import days
        hi = ci.index[ci.index > lo]
        if not len(hi):
            break
        span = t.loc[lo:hi[0] - pd.Timedelta(days=1)]
        miss = span.index.intersection(gaps)
        if len(miss):
            left = ci[hi[0]] - ci[lo] - span.imp.sum()        # the gap's exact total
            pb, pa = known.index[known.index < miss[0]][-1], known.index[known.index > miss[-1]][0]
            sv = span.loc[miss, "self"].values
            if imp_rule == "even":
                t.loc[miss, "imp"] = left / len(miss)
            else:
                w = (np.ones(len(miss)) if imp_rule == "equal_demand" else np.array(
                    [dem_k[pb] + (dem_k[pa] - dem_k[pb]) * (x - pb).days / (pa - pb).days for x in miss]))
                t.loc[miss, "imp"] = (left + sv.sum()) * w / w.sum() - sv
    t["demand"] = t.imp + t.self
    t["net"] = t.imp - t.exp
    shown = cum.set_index(["start_of_day", "parameter"]).reading_kwh
    open_ = {p: float(shown[t0, p]) if (t0, p) in shown.index else    # portal table (3 dp) first
             float(reads[(reads.parameter == p) & (reads.reading_date == t0 - pd.Timedelta(days=1))]
                   .reading_kwh.iloc[0]) for p in ("generation", "import", "export")}
    for p, col in (("generation", "gen"), ("import", "imp"), ("export", "exp")):
        t["r_" + col] = open_[p] + t[col].cumsum().shift(fill_value=0)
    t["r_imp_shown"] = [(d, "import") in shown.index for d in t.index]
    tot = t[["gen", "imp", "exp", "self", "demand", "net"]].sum()
    return {"gap_backtest": {**bt, "exp_rule": exp_rule, "imp_rule": imp_rule},
        "days": t, "fit": {"a": float(a), "b": float(b), "n": len(ex), "sd": float(resid.std(ddof=2))},
        "close": {"generation": open_["generation"] + tot.gen, "import": open_["import"] + tot.imp,
                  "export": open_["export"] + tot.exp},
        "totals": tot.to_dict(),
    }


def _in_winter(idx: pd.DatetimeIndex) -> np.ndarray:
    """Winter = 15 October to 14 March, the cool, dry half of the year in Bhubaneswar."""
    md = idx.month * 100 + idx.day
    return (md >= 1015) | (md <= 314)


def _typical_seasons(hist: pd.DataFrame, dd: dict) -> dict:
    """A typical year for THIS household: generation from ten weather-years (live eta), demand from
    the hinge fitted on 2026 daily data, applied day by day to the same years' 24-h temperatures.

    Bills are monthly, so money is worked month by month with the slab tariff (energy charge and
    duty only; fixed charges are the same with or without solar). Net metering: units billed =
    demand - generation. Estimates, labelled as such wherever they are shown.
    """
    h = hist[["gen", "T2M"]].copy()
    h["dem"] = dd["base"] + dd["slope"] * np.maximum(0, h.T2M - dd["tb"])
    h["doy"] = h.index.strftime("%m-%d")
    day = h[h.doy != "02-29"].groupby("doy")[["gen", "dem"]].mean()
    day.index = pd.to_datetime("2027-" + day.index)               # one typical (non-leap) year
    win = _in_winter(day.index)
    tar = Tariff()
    months = []
    for mo, g in day.groupby(day.index.month):
        gen, dem = g.gen.sum(), g.dem.sum()
        net = max(0.0, dem - gen)
        months.append({"m": calendar.month_abbr[mo], "gen_day": _r(g.gen.mean(), 1), "dem_day": _r(g.dem.mean(), 1),
                       "cover": _r(gen / dem * 100, 0), "without": _r(tar.cost(dem), 0),
                       "paid": _r(tar.cost(net), 0), "saved": _r(tar.cost(dem) - tar.cost(net), 0),
                       "cut": _r((1 - tar.cost(net) / tar.cost(dem)) * 100, 0)})
    def part(mask):
        g = day[mask]
        return {"days": int(mask.sum()), "gen_day": _r(g.gen.mean(), 1), "dem_day": _r(g.dem.mean(), 1),
                "cover": _r(g.gen.sum() / g.dem.sum() * 100, 0)}
    wm = [m for m in months if m["m"] in ("Nov", "Dec", "Jan", "Feb")]
    sm = [m for m in months if m["m"] in ("Apr", "May", "Jun", "Jul", "Aug", "Sep")]
    avg = lambda L, k: _r(sum(x[k] for x in L) / len(L), 0)   # noqa: E731
    return {"months": months, "winter": part(win), "summer": part(~win),
            "money": {"w_saved": avg(wm, "saved"), "s_saved": avg(sm, "saved"),
                      "w_cut": avg(wm, "cut"), "s_cut": avg(sm, "cut"),
                      "year_saved": _r(sum(m["saved"] for m in months), 0),
                      "year_without": _r(sum(m["without"] for m in months), 0)}}


def sky_check(start: str = "2026-10-21") -> dict:
    """Is the daily output gap cloud, haze or something on the panels?

    The model's sunlight (NASA all-sky GHI) already includes cloud. ERA5 cloud cover and CAMS
    haze (PM2.5, aerosol optical depth; Open-Meteo, model values, not measurements) are averaged
    over 08-16 h. Residual = metered generation / physics (frozen eta) - 1, on metered days with
    NASA sunlight. Cloud: does the residual still move with it? Haze and dust: on days under 30%
    cloud, regress the residual on PM2.5 and on days since rain >= 5 mm. Cross-checks only.
    """
    cp, ap = RAW_DIR / "openmeteo_cloud_hourly_2026.csv", RAW_DIR / "openmeteo_aerosol_hourly_2026.csv"
    if not (cp.exists() and ap.exists()):
        return {}
    def day(f):
        h = pd.read_csv(f, index_col=0, parse_dates=True)
        h = h[(h.index.hour >= 8) & (h.index.hour <= 16)]
        return h.groupby(h.index.floor("D")).mean()
    wd = load_daily()
    w = effective_irradiation(wd)
    w.index = w.index.tz_localize(None)
    rain = wd.PRECTOTCORR.copy()
    rain.index = rain.index.tz_localize(None)
    wet = rain[rain >= 5].index
    gen = pd.read_csv(DATA_DIR / "daily_generation.csv", parse_dates=["date"], index_col="date").generation_kwh
    d = pd.DataFrame({"gen": gen, "m": w.e_eff * SITE.kwp * ETA_FROZEN}).join(day(cp)[["cloud_cover"]]).join(
        day(ap)[["pm2_5", "aerosol_optical_depth"]]).loc[start:].dropna()
    d["res"] = d.gen / d.m - 1
    d["dsr"] = [(t - wet[wet <= t].max()).days for t in d.index]
    dec = d.index >= d.index[-1].to_period("M").start_time
    out = {"n": len(d), "to": d.index[-1].strftime("%-d %B"), "month": d.index[-1].strftime("%B"),
           "cloud_before": _r(d.cloud_cover[~dec].mean(), 0), "cloud_now": _r(d.cloud_cover[dec].mean(), 0),
           "r_cloud_now": _r(d.res[dec].corr(d.cloud_cover[dec]), 2)}
    clear = d[d.cloud_cover < 30]
    cb, cn = clear[clear.index < d.index[-1].to_period("M").start_time], clear[clear.index >= d.index[-1].to_period("M").start_time]
    X = np.c_[np.ones(len(clear)), clear.pm2_5, clear.dsr]
    b, *_ = np.linalg.lstsq(X, clear.res, rcond=None)
    e = clear.res - X @ b
    r2 = 1 - (e ** 2).sum() / ((clear.res - clear.res.mean()) ** 2).sum()
    drop = cn.res.mean() - cb.res.mean()
    haze = b[1] * (cn.pm2_5.mean() - cb.pm2_5.mean())
    out.update({"n_clear": len(clear), "clear_before": _r(cb.res.mean() * 100, 0), "clear_now": _r(cn.res.mean() * 100, 0),
                "pm_before": _r(cb.pm2_5.mean(), 0), "pm_now": _r(cn.pm2_5.mean(), 0),
                "r_pm": _r(clear.res.corr(clear.pm2_5), 2), "r2_both": _r(r2, 2),
                "haze_share": _r(haze / drop * 100, 0), "dust_per_day": _r(-b[2] * 100, 1),
                "last_wet": wet.max().strftime("%-d %B")})
    return out


@lru_cache(maxsize=1)
def compute() -> dict:
    tariff = Tariff()
    bills = load_bills()
    occ = occupied_days(bills, load_occupancy())

    # ---------------------------------------------------------------- the billed months
    w26 = effective_irradiation(load_daily())
    roll = period_rollup(w26, bills)
    eta = roll.attrs["eta_ref"]
    raw = load_daily()

    monthly, ghi_raw = [], []
    for i, b in bills.iterrows():
        s = raw.loc[str(b.period_start.date()):str(b.period_end.date())]
        d, od = int(b.days), float(occ.iloc[i])
        gen, imp, exp = float(b.generation_kwh), float(b.import_kwh), float(b.export_kwh)
        self_used = gen - exp
        demand = imp + self_used
        scr_occ = min(self_used / (gen / d * od), 1.0)
        dem_cf = demand / od * d
        self_cf = scr_occ * gen
        imp_cf, exp_cf = dem_cf - self_cf, gen - self_cf
        ghi_raw.append(float(s.ALLSKY_SFC_SW_DWN.mean()))
        r = roll.iloc[i]
        ww = w26.loc[str(b.period_start.date()):str(b.period_end.date())].dropna(subset=["poa"])
        poa_day = float(ww.poa.mean())
        heat = float(ww.e_eff.sum() / ww.poa.sum())
        monthly.append({
            "month": b.period_start.strftime("%b"), "start": str(b.period_start.date()),
            "end": str(b.period_end.date()), "days": d, "occ_days": od,
            "gen": gen, "imp": imp, "exp": exp, "self": _r(self_used, 2), "demand": _r(demand, 2),
            "gen_day": _r(gen / d, 2), "dem_day": _r(demand / d, 2), "imp_day": _r(imp / d, 2),
            "dem_occ": _r(demand / od, 2), "imp_occ": _r(imp / od, 2),
            "ghi": _r(ghi_raw[-1], 3), "rain": _r(s.PRECTOTCORR.sum(), 1),
            "tmean": _r(s.T2M.mean(), 1), "tmax": _r(s.T2M_MAX.mean(), 1),
            "cdd": _r((s.T2M - CDD_BASE).clip(lower=0).mean(), 2),
            "yield_": _r(gen / KWP / d, 2), "scr": _r(self_used / gen * 100, 1),
            "scr_occ": _r(scr_occ * 100, 1), "offset": _r(gen / demand * 100, 1),
            "offset_norm": _r(gen / dem_cf * 100, 1), "selfsuff": _r(self_used / demand * 100, 1),
            "expected": _r(r.expected_kwh, 1), "resid": _r(r.residual_pct, 1), "eta": _r(r.eta_implied, 3),
            "poa": _r(poa_day, 3), "f_temp": _r(r.f_temp_mean, 3), "heat": _r(heat, 4),
            "geo": _r(poa_day / float(ww.ALLSKY_SFC_SW_DWN.mean()), 4),
            "exp_yield": _r(poa_day * heat * eta, 3), "act_yield": _r(gen / KWP / d, 3),
            "t_rise": _r(float(((ww.t_cell - ww.t_air) * ww.poa).sum() / ww.poa.sum()), 1),
            "billed": float(b.billed_amount_inr),
            "saved": _r(tariff.cost(demand) - tariff.cost(imp - exp), 0),
            "cf_imp": _r(imp_cf, 1), "cf_exp": _r(exp_cf, 1), "cf_net": _r(imp_cf - exp_cf, 1),
            "cf_charge": _r(tariff.cost(imp_cf - exp_cf) - tariff.cost(imp - exp), 0),
            "net": _r(imp - exp, 1), "charge": _r(tariff.cost(imp - exp), 0),
        })
    M = pd.DataFrame(monthly)
    x = np.array(ghi_raw)
    y = M.gen_day.to_numpy(float)
    days = M.days.to_numpy(float)
    actual = M.gen.to_numpy(float)

    # ---------------------------------------------------------------- the simple line
    a, c = np.polyfit(x, y, 1)
    r2 = float(np.corrcoef(x, y)[0, 1] ** 2)
    sd = float(np.std(y - (a * x + c), ddof=2))
    a7, c7 = np.polyfit(x[:-1], y[:-1], 1)
    sep_pred = float((a7 * x[-1] + c7) * days[-1])
    loo_sun = _loo(x[:, None], y, days, actual)

    # ---------------------------------------------------------------- which features earn a place
    # Temperature as the physics model sees it: air during generating hours. The 24-hour mean is
    # kept as a second row only to show why it once looked useful: it is coldest in February, when
    # the tilt's winter gain makes the line fall short, so it stands in for the season, not heat.
    T24 = M.tmean.to_numpy(float)
    rain_day = (M.rain / M.days).to_numpy(float)
    e_tot = roll.e_eff_total.to_numpy(float)
    poa_only, t_gen = [], []
    for b in bills.itertuples():
        win = w26.loc[str(b.period_start.date()):str(b.period_end.date())]
        poa_only.append(win["poa"].sum() / (win["poa"].notna().sum() / b.days))
        t_gen.append(win["t_air"].mean())
    T = np.array(t_gen, float)
    candidates = [
        ("Sunlight only", "gen/day = a·sun + b", 2, _loo(x[:, None], y, days, actual)),
        ("Sunlight + temperature", "gen/day = a·sun + b·T + c", 3, _loo(np.c_[x, T], y, days, actual)),
        ("Sunlight + 24-hour temperature", "gen/day = a·sun + b·T24 + c", 3, _loo(np.c_[x, T24], y, days, actual)),
        ("Sunlight + rain", "gen/day = a·sun + b·rain + c", 3, _loo(np.c_[x, rain_day], y, days, actual)),
        ("Rain only", "gen/day = a·rain + b", 2, _loo(rain_day[:, None], y, days, actual)),
        ("Temperature only", "gen/day = a·T + b", 2, _loo(T[:, None], y, days, actual)),
        ("Physics: panel-plane sun", "E = POA·kWp·η", 1, _loo_physics(np.array(poa_only), actual)),
        ("Physics: panel-plane sun × heat", "E = POA·f(T)·kWp·η", 1, _loo_physics(e_tot, actual)),
    ]
    models = [{"name": n, "form": f, "params": p, "mae": _r(np.abs(e).mean(), 2),
               "worst": _r(np.abs(e).max(), 1), "errs": [_r(v, 1) for v in e]} for n, f, p, e in candidates]

    # ---------------------------------------------------------------- ten weather-years through the same model
    hist = effective_irradiation(load_daily(RAW_DIR / "nasa_power_daily_2016_2025.csv"))
    hist["gen"] = hist["e_eff"] * KWP * eta
    yr_mo = hist.groupby([hist.index.year, hist.index.month])["gen"].mean().unstack()   # kWh/day
    annual = hist.groupby(hist.index.year)["gen"].sum()
    ghi_mo = hist.groupby([hist.index.year, hist.index.month])["ALLSKY_SFC_SW_DWN"].mean().unstack()

    last = pd.Timestamp(bills.period_end.iloc[-1])
    start = (last + pd.offsets.MonthBegin(0)) if last.day != 1 else last
    start = pd.Timestamp(start.year, start.month, 1)
    window = pd.date_range(start, periods=12, freq="MS")
    fc = []
    for mstart in window:
        mo, nd = mstart.month, calendar.monthrange(mstart.year, mstart.month)[1]
        col = yr_mo[mo]
        reg = (a * ghi_mo[mo].mean() + c) * nd
        fc.append({"label": mstart.strftime("%b %y"), "month": mo, "days": nd,
                   "mean": _r(col.mean() * nd, 1), "p10": _r(col.quantile(.1) * nd, 1),
                   "p90": _r(col.quantile(.9) * nd, 1), "min": _r(col.min() * nd, 1),
                   "max": _r(col.max() * nd, 1), "regression": _r(reg, 1),
                   "ghi_normal": _r(ghi_mo[mo].mean(), 2)})
    fc_total = sum(f["mean"] for f in fc)
    reg_total = sum(f["regression"] for f in fc)

    # how unusual was 2026? same calendar windows in each of the ten years
    normal = []
    hraw = load_daily(RAW_DIR / "nasa_power_daily_2016_2025.csv")
    for b, g in zip(bills.itertuples(), ghi_raw, strict=True):
        vals, rains = [], []
        for yr in range(HIST_YEARS[0], HIST_YEARS[1] + 1):
            s0 = b.period_start.replace(year=yr)
            s1 = b.period_end.replace(year=yr)
            win = hraw.loc[str(s0.date()):str(s1.date())]
            vals.append(win.ALLSKY_SFC_SW_DWN.mean())
            rains.append(win.PRECTOTCORR.sum())
        normal.append({"month": b.period_start.strftime("%b"), "ghi_2026": _r(g, 2),
                       "ghi_normal": _r(np.mean(vals), 2), "ghi_min": _r(np.min(vals), 2),
                       "ghi_max": _r(np.max(vals), 2), "pct": _r((g / np.mean(vals) - 1) * 100, 1),
                       "rain_2026": None, "rain_normal": _r(np.mean(rains), 0)})
    for n, m in zip(normal, monthly, strict=True):
        n["rain_2026"] = m["rain"]

    # ---------------------------------------------------------------- the long record
    ann = pd.read_csv(DATA_DIR / "bbsr_annual_climate_1984_2025.csv")
    tg, tc, tk = _trend(ann.year, ann.ghi), _trend(ann.year, ann.clr), _trend(ann.year, ann.kt)
    mon = pd.read_csv(RAW_DIR / "nasa_power_monthly_1984_2025.csv")
    season_of = {12: "Winter", 1: "Winter", 2: "Winter", 3: "Pre-monsoon", 4: "Pre-monsoon", 5: "Pre-monsoon",
                 6: "Monsoon", 7: "Monsoon", 8: "Monsoon", 9: "Monsoon", 10: "Post-monsoon", 11: "Post-monsoon"}
    mon["season"] = mon.month.map(season_of)
    seasons = []
    for sname in ["Pre-monsoon", "Monsoon", "Post-monsoon", "Winter"]:
        e = mon[(mon.season == sname) & (mon.year <= 1993)].ghi.mean()
        l_ = mon[(mon.season == sname) & (mon.year >= 2016)].ghi.mean()
        seasons.append({"season": sname, "early": _r(e, 2), "late": _r(l_, 2), "pct": _r((l_ / e - 1) * 100, 1)})
    recent_ghi = ann[ann.year >= 2016].ghi.mean()
    dim_rate = -tg["slope_decade"] / 10 / recent_ghi            # fraction per year
    life = []
    for k in range(0, LIFE_YEARS):
        age = 1 - AGEING_PER_YEAR * k
        dim = 1 - dim_rate * k
        life.append({"year": 2026 + k, "flat": _r(fc_total, 0), "age": _r(fc_total * age, 0),
                     "both": _r(fc_total * age * dim, 0)})

    # ---------------------------------------------------------------- white surface, money
    # The rear side's extra light is also extra heat. Rear irradiance rises by
    # gain / bifaciality relative to the front; the NOCT rise scales with it.
    dr = WHITE_GAIN / SITE.module.bifaciality
    t_w = hist["t_air"] + (SITE.module.noct - 20) / 800 * hist["g_w"] * (1 + dr)
    f_w = 1 + SITE.module.temp_coeff_pmax * (t_w - 25)
    hist["gen_white"] = hist["poa"] * (1 + WHITE_GAIN) * f_w * KWP * eta
    hist["t_cell_w"] = t_w
    hist["f_w"] = f_w
    wmo = hist.groupby([hist.index.year, hist.index.month])["gen_white"].mean().unstack()
    paint = []
    for f in fc:
        mo = f["month"]
        paint.append({"label": f["label"], "base": f["mean"], "light": _r(f["mean"] * (1 + WHITE_GAIN), 1),
                      "white": _r(wmo[mo].mean() * f["days"], 1)})
    paint_net = sum(p["white"] for p in paint) - fc_total
    # Other bound: cooler roof and air shave SURROUND_COOL off the cells while the sun is up.
    f_w2 = 1 + SITE.module.temp_coeff_pmax * (t_w - SURROUND_COOL - 25)
    g2 = hist["poa"] * (1 + WHITE_GAIN) * f_w2 * KWP * eta
    wmo2 = g2.groupby([hist.index.year, hist.index.month]).mean().unstack()
    paint_net_cool = sum(wmo2[f["month"]].mean() * f["days"] for f in fc) - fc_total
    heat_tab = []
    for mo in range(1, 13):
        h = hist[hist.index.month == mo]
        heat_tab.append({"month": calendar.month_abbr[mo],
                         "loss_now": _r((1 - (h.poa * h.f_temp).sum() / h.poa.sum()) * 100, 2),
                         "loss_white": _r((1 - (h.poa * h.f_w).sum() / h.poa.sum()) * 100, 2),
                         "rise_now": _r(((h.t_cell - h.t_air) * h.poa).sum() / h.poa.sum(), 1),
                         "rise_white": _r(((h.t_cell_w - h.t_air) * h.poa).sum() / h.poa.sum(), 1),
                         "cdd": _r((h.T2M - CDD_BASE).clip(lower=0).mean(), 2)})
    paint_kwh = paint_net
    paint_inr = paint_kwh * tariff.marginal_rate

    daily = [{"d": i.strftime("%Y-%m-%d"),
              "g": None if pd.isna(r.ALLSKY_SFC_SW_DWN) else _r(r.ALLSKY_SFC_SW_DWN, 2),
              "r": None if pd.isna(r.PRECTOTCORR) else _r(r.PRECTOTCORR, 1)}
             for i, r in raw.loc[str(bills.period_start.iloc[0].date()):str(bills.period_end.iloc[-1].date())].iterrows()]

    # ---------------------------------------------------------------- facts for prose
    tot = {k: float(M[k].sum()) for k in ["gen", "imp", "exp", "demand", "saved"]}
    tot_days = int(M.days.sum())
    self_tot = tot["gen"] - tot["exp"]
    may = M[M.occ_days < M.days].iloc[0] if (M.occ_days < M.days).any() else None
    cdd_raw = float(np.corrcoef(M.cdd, M.dem_day)[0, 1])
    cdd_occ = float(np.corrcoef(M.cdd, M.dem_occ)[0, 1])
    # Guests: fit demand-vs-heat on the other months, then see how far the guest month sits above it.
    host = M.month != GUEST_MONTH
    cdd_host = float(np.corrcoef(M.cdd[host], M.dem_occ[host])[0, 1])
    g = M[~host].iloc[0]
    ka, kb = np.polyfit(M.cdd[host], M.dem_occ[host], 1)
    guest_heat_dem = float(ka * g.cdd + kb)
    guest_excess = float((g.dem_occ - guest_heat_dem) * g.days)
    prev = M.iloc[list(M.month).index(GUEST_MONTH) - 1]
    sun_only = models[0]
    by_name = {m["name"]: m for m in models}
    norm = pd.DataFrame(normal)

    def f0(v):
        return f"{v:,.0f}"

    facts = {
        "n_months": len(M), "n_days": tot_days, "kwp": f"{KWP:g}",
        "first": bills.period_start.iloc[0].strftime("%-d %B %Y"),
        "last": bills.period_end.iloc[-1].strftime("%-d %B %Y"),
        "gen_total": f0(tot["gen"]), "imp_total": f0(tot["imp"]), "exp_total": f0(tot["exp"]),
        "dem_total": f0(tot["demand"]), "saved_total": f0(tot["saved"]),
        "saved_k": f"{tot['saved'] / 1000:.1f}",
        "yield_avg": f"{tot['gen'] / KWP / tot_days:.2f}",
        "offset_life": f"{tot['gen'] / tot['demand'] * 100:.0f}",
        "ss_life": f"{self_tot / tot['demand'] * 100:.0f}",
        "tilt": f"{SITE.tilt_deg:g}",
        "fit_a": f"{a:.2f}", "fit_c": f"{c:.2f}", "fit_r2": f"{r2:.2f}", "fit_r2_pct": f"{r2 * 100:.0f}",
        "fit_sd": f"{sd:.2f}",
        "sep_pred": f0(sep_pred), "sep_act": f0(actual[-1]),
        "sep_err": f"{(actual[-1] / sep_pred - 1) * 100:+.1f}".replace("-", "−"),
        "loo_mae": f"{sun_only['mae']:.0f}", "loo_worst": f"{sun_only['worst']:.0f}",
        "mae_sun": f"{by_name['Sunlight only']['mae']:.1f}",
        "mae_sun_t": f"{by_name['Sunlight + temperature']['mae']:.1f}",
        "mae_sun_rain": f"{by_name['Sunlight + rain']['mae']:.1f}",
        "mae_rain": f"{by_name['Rain only']['mae']:.1f}",
        "mae_temp": f"{by_name['Temperature only']['mae']:.1f}",
        "mae_poa": f"{by_name['Physics: panel-plane sun']['mae']:.1f}",
        "mae_phys": f"{by_name['Physics: panel-plane sun × heat']['mae']:.1f}",
        "eta": f"{eta:.3f}",
        "r_mar": f"{M.resid.iloc[1]:+.1f}".replace("-", "−"), "r_may": f"{M.resid.iloc[3]:+.1f}".replace("-", "−"),
        "r_sep": f"{M.resid.iloc[7]:+.1f}".replace("-", "−"),
        "may_gap": f0(M.expected.iloc[3] - M.gen.iloc[3]),
        "may_gap_days": f"{(M.expected.iloc[3] - M.gen.iloc[3]) / M.gen_day.iloc[3]:.1f}",
        "fc_total": f0(fc_total), "reg_total": f0(reg_total),
        "fc_start": fc[0]["label"], "fc_end": fc[-1]["label"],
        "yr_mean": f0(annual.mean()), "yr_min": f0(annual.min()), "yr_max": f0(annual.max()),
        "yr_min_year": str(int(annual.idxmin())), "yr_max_year": str(int(annual.idxmax())),
        "yr_cv": f"{annual.std() / annual.mean() * 100:.1f}",
        "jul_pct": f"{norm.pct.iloc[5]:+.0f}".replace("-", "−"), "aug_pct": f"{norm.pct.iloc[6]:+.0f}".replace("-", "−"),
        "y26_pct": f"{(np.average(norm.ghi_2026, weights=days) / np.average(norm.ghi_normal, weights=days) - 1) * 100:+.0f}".replace("-", "−"),
        "ghi_trend": f"{tg['slope_decade']:.2f}".replace("-", "−"), "clr_trend": f"{tc['slope_decade']:.2f}".replace("-", "−"),
        "kt_trend": f"{tk['slope_decade']:+.3f}".replace("-", "−"), "kt_p": f"{tk['p']:.2f}",
        "ghi_early": f"{ann[ann.year <= 1993].ghi.mean():.2f}", "ghi_late": f"{recent_ghi:.2f}",
        "dim_rate": f"{dim_rate * 100:.2f}",
        "life_end": f0(life[-1]["both"]), "life_drop": f"{(1 - life[-1]['both'] / fc_total) * 100:.0f}",
        "life_gap": f"{(life[-1]['age'] - life[-1]['both']) / fc_total * 100:.0f}",
        "paint_kwh": f0(paint_kwh), "paint_total": f0(fc_total * (1 + WHITE_GAIN)),
        "paint_inr": f0(round(paint_inr, -2)),
        "pay_lo": f"{PAINT_COST[0] / paint_inr:.1f}", "pay_hi": f"{PAINT_COST[1] / paint_inr:.1f}",
        "cdd_raw": f"{cdd_raw:+.2f}", "cdd_occ": f"{cdd_occ:+.2f}", "cdd_host": f"{cdd_host:+.2f}",
        "guest_month": GUEST_MONTH, "guest_dem": f"{g.dem_occ:.1f}", "guest_prev_dem": f"{prev.dem_occ:.1f}",
        "guest_prev": pd.Timestamp(prev.start).strftime("%B"), "guest_rise": f"{(g.dem_occ / prev.dem_occ - 1) * 100:.0f}",
        "guest_heat_dem": f"{guest_heat_dem:.1f}", "guest_excess": f0(round(guest_excess, -1)),
        "guest_per_day": f"{guest_excess / 7:.0f}",
        "dem_feb": f"{M.dem_day.iloc[0]:.0f}", "dem_jun": f"{M.dem_day.iloc[4]:.0f}",
        "dem_rise": f"{(M.dem_day.iloc[4] / M.dem_day.iloc[0] - 1) * 100:.0f}",
    }
    neg = lambda v: f"{v:+.1f}".replace("-", "−")  # noqa: E731
    for m in monthly:
        facts[f"r_{m['month'].lower()}"] = neg(m["resid"])
    facts.update({
        "unexpl": f"{(1 - r2) * 100:.0f}",
        "self_min": f"{M['self'].min():.0f}", "self_max": f"{M['self'].max():.0f}",
        "jul_rain": f0(normal[5]["rain_2026"]), "jul_rain_norm": f0(normal[5]["rain_normal"]),
        "phys_minus_reg": f"{(fc_total / reg_total - 1) * 100:.0f}",
        "fc_dec": f0(fc[[f['month'] for f in fc].index(12)]["mean"]),
        "fc_may": f0(fc[[f['month'] for f in fc].index(5)]["mean"]),
    })
    mfeb, mmay = monthly[0], monthly[3]
    facts.update({"feb_geo_abs": f"{abs(mfeb['geo'] - 1) * 100:.1f}", "may_geo_abs": f"{abs(mmay['geo'] - 1) * 100:.1f}",
                  "sep_band": f"{sd * days[-1]:.0f}",
                  "feb_gen": f"{mfeb['gen']:.1f}", "feb_days": str(mfeb["days"]),
                  "feb_gen_day": f"{mfeb['gen_day']:.1f}", "feb_ghi": f"{mfeb['ghi']:.2f}",
                  "feb_poa": f"{mfeb['poa']:.2f}", "may_poa": f"{mmay['poa']:.2f}", "may_ghi": f"{mmay['ghi']:.2f}"})
    H = {h["month"]: h for h in heat_tab}
    light_kwh = sum(p["light"] for p in paint) - fc_total
    peak = max(heat_tab, key=lambda h: h["loss_now"])
    facts.update({
        "feb_geo": f"{(mfeb['geo'] - 1) * 100:+.1f}".replace("-", "−"),
        "may_geo": f"{(mmay['geo'] - 1) * 100:+.1f}".replace("-", "−"),
        "feb_heat": f"{(1 - mfeb['heat']) * 100:.1f}", "may_heat": f"{(1 - mmay['heat']) * 100:.1f}",
        "feb_tmean": f"{mfeb['tmean']:.0f}", "may_tmean": f"{mmay['tmean']:.0f}",
        "feb_vs_may": f"{(mfeb['geo'] * mfeb['heat'] / (mmay['geo'] * mmay['heat']) - 1) * 100:.0f}",
        "pub_oct": f0(PUBLISHED_OCT_FORECAST),
        "pub_oct_err": f"{(actual[-1] / PUBLISHED_OCT_FORECAST - 1) * 100:+.1f}".replace("-", "−"),
        "loo_feb": f"{abs(loo_sun[0]):.0f}", "loo_may": f"{abs(loo_sun[3]):.0f}",
        "sep_sigma": f"{abs(actual[-1] - sep_pred) / (sd * days[-1]):.1f}",
        "used_share": f"{self_tot / tot['gen'] * 100:.0f}", "exp_share_life": f"{tot['exp'] / tot['gen'] * 100:.0f}",
        # shown as offset minus self-sufficiency so the two printed parts add up after rounding
        "credit_share": f"{round(tot['gen'] / tot['demand'] * 100) - round(self_tot / tot['demand'] * 100):.0f}",
        "paid_share": f"{(tot['imp'] - tot['exp']) / tot['demand'] * 100:.0f}",
        "net_total": f0(tot["imp"] - tot["exp"]), "self_total": f0(self_tot),
        "light_kwh": f0(light_kwh), "heat_cost_kwh": f0(light_kwh - paint_net),
        "surround_cool": f"{SURROUND_COOL:.1f}",
        "peak_rise_net": f"{peak['rise_white'] - peak['rise_now'] - SURROUND_COOL:.1f}",
        "heat_cost_cool_kwh": f0(light_kwh - paint_net_cool), "paint_kwh_cool": f0(paint_net_cool),
        "white_net_pct": f"{paint_net / fc_total * 100:.0f}", "white_light_pct": f"{WHITE_GAIN * 100:.0f}",
        "peak_heat_month": {"Apr": "April", "May": "May", "Mar": "March", "Jun": "June"}.get(peak["month"], peak["month"]),
        "peak_heat_now": f"{peak['loss_now']:.1f}", "peak_heat_white": f"{peak['loss_white']:.1f}",
        "peak_rise_now": f"{peak['rise_now']:.0f}", "peak_rise_add": f"{peak['rise_white'] - peak['rise_now']:.1f}",
        "dec_heat_now": f"{H['Dec']['loss_now']:.1f}",
        "rear_increase": f"{WHITE_GAIN / SITE.module.bifaciality * 100:.0f}",
        "gamma": f"{SITE.module.temp_coeff_pmax * 100:.2f}".replace("-", "−"), "noct": f"{SITE.module.noct:g}",
        "bifaciality": f"{SITE.module.bifaciality * 100:.0f}", "albedo": f"{SITE.ground_albedo:.2f}",
        "lat": f"{SITE.latitude:.3f}", "lon": f"{SITE.longitude:.3f}",
        "life_years": str(LIFE_YEARS), "life_end_year": str(life[-1]["year"]),
        "warranty_end": f"{(1 - AGEING_PER_YEAR * (LIFE_YEARS - 1)) * 100:.1f}",
        "age_rate": f"{AGEING_PER_YEAR * 100:.1f}",
        "r_june": facts.get("r_jun", ""),
    })
    if may is not None:
        facts.update({
            "absent": f"{may.days - may.occ_days:g}", "may_dem_raw": f"{may.dem_day:.1f}",
            "may_dem_occ": f"{may.dem_occ:.1f}", "apr_dem": f"{M.dem_day.iloc[2]:.1f}",
            "may_vs_apr": f"{abs(may.dem_day / M.dem_day.iloc[2] - 1) * 100:.0f}",
            "may_cf_imp": f0(may.cf_imp - may.imp), "may_cf_exp": f0(may.exp - may.cf_exp),
            "may_cf_net": f0(may.cf_net - may.net), "may_cf_inr": f0(may.cf_charge),
            "may_scr": f"{may.scr:.0f}", "may_scr_occ": f"{may.scr_occ:.0f}",
            "exp_share": f"{may.exp / may.gen * 100:.0f}",
            "may_imp": f0(may.imp), "may_cf_imp_t": f0(may.cf_imp), "may_exp": f0(may.exp),
            "may_cf_exp_t": f0(may.cf_exp), "may_net": f0(may.net), "may_cf_net_t": f0(may.cf_net),
            "may_charge": f0(may.charge), "may_cf_charge_t": f0(may.charge + may.cf_charge),
        })

    # ---------------------------------------------------------------- daily portal data
    DD = _daily_demand(w26, bills)
    rec = reconcile_daily(bills)
    full = rec[(rec.portal_days == rec.days)]
    pb = load_bills().copy()
    pb["period_start"], pb["period_end"] = pd.to_datetime(pb.printed_start), pd.to_datetime(pb.printed_end)
    prec = reconcile_daily(pb)
    E = DD["events"]
    TA = _daytime_air_check(w26, bills)
    SC = _daily_split_check(w26, bills)
    WX = _weather_crosscheck(w26, bills)
    HO = _daily_holdout(w26, bills, yr_mo)
    dry = [TA["gap"][k] for k in (2, 3, 4)]
    wet = [TA["gap"][k] for k in (7, 8, 9)]
    facts.update({
        "ta_gap_dry_lo": f"{min(dry):.0f}", "ta_gap_dry_hi": f"{max(dry):.0f}", "ta_gap_may": f"{TA['gap'][5]:.0f}",
        "ta_gap_wet": f"{np.mean(wet):.0f}",
        "ta_loss_apr_now": f"{TA['loss_24h'][4]:.1f}", "ta_loss_apr_day": f"{TA['loss_model'][4]:.1f}",
        "ta_loss_jul_now": f"{TA['loss_24h'][7]:.1f}", "ta_loss_jul_day": f"{TA['loss_model'][7]:.1f}",
        "ta_shift_max": f"{TA['shift_max']:.1f}", "ta_may_day": f"{TA['may_24h']:.1f}".replace("-", "−"),
        "sc_r2": f"{SC['physics']['r2'] * 100:.0f}", "sc_r2_ghi": f"{SC['ghi']['r2'] * 100:.0f}",
        "sc_r2_flat": f"{max(SC['flat']['r2'], 0) * 100:.0f}", "sc_beta": f"{SC['physics']['beta']:.2f}",
        "sc_viol": str(SC["physics"]["viol"]), "sc_n": str(SC["n"]),
        "rec_max": f"{max(full.import_diff.abs().max(), full.export_diff.abs().max()):.2f}",
        "rec_mar_printed": f"{abs(prec.import_diff.iloc[1] / bills.import_kwh.iloc[1] * 100):.0f}",
        "mar_days": str(int(bills.days.iloc[1])), "feb_days_true": str(int(bills.days.iloc[0])),
        "days_min": str(int(bills.days.min())), "days_max": str(int(bills.days.max())),
        "n_daily": str(len(load_daily_meter())),
        "hinge_base": f"{DD['base']:.0f}", "hinge_slope": f"{DD['slope']:.1f}", "hinge_tb": f"{DD['tb']:.1f}",
        "hinge_r2": f"{DD['r2']:.2f}", "hinge_r2_pct": f"{DD['r2'] * 100:.0f}", "hinge_sd": f"{DD['sd']:.0f}", "wd_range": f"{DD['wd_range']:.1f}",
        "imp_p5": f"{DD['imp_p5']:.0f}",
        "away_days": str(E["away"]["days"]), "away_kwh": f0(-E["away"]["total"]),
        "away_dem": f"{E['away']['dem']:.0f}", "away_pred": f"{E['away']['pred']:.0f}",
        "away_imp_min": f"{E['away']['imp_min']:.1f}",
        "guest_days": str(E["guests"]["days"]), "guest_kwh": f0(E["guests"]["total"]),
        "guest_daily": f"{E['guests']['total'] / E['guests']['days']:.0f}",
        "dip_kwh": f0(-E["dip"]["total"]), "oct_rest": f"{abs(DD['oct_rest']):.1f}", "oct_rest_dir": "above" if DD["oct_rest"] > 0 else "below",
        "outage_days": ", ".join(pd.Timestamp(x).strftime("%-d %B") for x in DD["outage_days"]) or "none",
    })

    # ---------------------------------------------------------------- the dust / heat / sky experiment
    X = _experiment(w26, hist, monthly, roll)
    T, P = X["tests"], X["pred"]

    def sg(v, n=2):
        return f"{v:+.{n}f}".replace("-", "−")

    def pdj(k):
        return float(np.mean([p[k] for p in P if p["label"] in ("Dec", "Jan")]))
    from scipy.stats import norm
    # Amended rule. On the corrected periods the dust and sky forecasts sit within noise of each
    # other, so the test can only separate heat from not-heat. One boundary, halfway between the
    # heat forecast and the higher of the other two.
    se2 = X["sd"] / np.sqrt(2)                     # rough noise on a two-month mean
    other = max(pdj("dust"), pdj("kt"))
    b_heat = (other + pdj("tcell")) / 2
    X["rule"] = {"heat_above": b_heat, "se": se2, "other": other,
                 "miss_other_heat": float(norm.sf((b_heat - other) / se2)),
                 "miss_heat_other": float(norm.cdf((b_heat - pdj("tcell")) / se2)),
                 "dust_sky_gap": abs(pdj("dust") - pdj("kt"))}
    X["original"] = PREREG_ORIGINAL
    X["amend1"] = PREREG_AMEND1
    # Second amendment: the current forecasts (pdj) are reported but too close to separate, so the
    # only standing tests are (a) a Nov->Feb fall of 5 points or more counts for dust, and (b)
    # whether Dec-Jan stays inside the model's normal scatter (|mean| <= 2 x se).
    X["rule2"] = {"spread": max(pdj(k) for k in ("dust", "kt", "tcell")) - min(pdj(k) for k in ("dust", "kt", "tcell")),
                  "band": 2 * se2}

    def verdict(mean, fall, below, above):
        if fall is not None and fall >= 5:
            return "dust"
        return "dust" if below is not None and mean < below else "heat" if mean > above else "sky"
    dj = [o for o in X["outcome"] if pd.Timestamp(o["start"]).month in (12, 1)]
    if len(dj) == 2:
        nov = [o for o in X["outcome"] if pd.Timestamp(o["start"]).month == 11]
        feb = [o for o in X["outcome"] if pd.Timestamp(o["start"]).month == 2]
        def fall(k):
            return nov[0][k] - feb[0][k] if nov and feb else None
        m_new = float(np.mean([o["frozen"] for o in dj]))
        m_a1 = float(np.mean([o["frozen_amend1"] for o in dj]))
        m_old = float(np.mean([o["frozen_original"] for o in dj]))
        X["verdict"] = {
            "amended2": "dust" if (fall("frozen") or 0) >= 5 else (
                "within normal scatter" if abs(m_new) <= 2 * se2 else "outside normal scatter"),
            "amended1": "heat" if m_a1 > PREREG_AMEND1["heat_above"] else (
                "dust" if (fall("frozen_amend1") or 0) >= 5 else "not heat"),
            "original": verdict(m_old, fall("frozen_original"), PREREG_ORIGINAL["dust_below"],
                                PREREG_ORIGINAL["heat_above"]),
            "mean_amended2": m_new, "mean_amended1": m_a1, "mean_original": m_old}
    po = PREREG_ORIGINAL
    facts.update({
        "b_heat": sg(b_heat, 1), "rule_se": f"{se2:.1f}", "pdj_other": sg(other, 1),
        "miss_oh": f"{X['rule']['miss_other_heat'] * 100:.0f}", "miss_ho": f"{X['rule']['miss_heat_other'] * 100:.0f}",
        "ds_gap": f"{X['rule']['dust_sky_gap']:.1f}",
        "o_eta": f"{po['eta']:.4f}", "o_b_sd": sg(po["dust_below"], 1), "o_b_sh": sg(po["heat_above"], 1),
        "o_pdj_dust": sg(po["pdj_dust"], 1), "o_pdj_kt": sg(po["pdj_kt"], 1), "o_pdj_tcell": sg(po["pdj_tcell"], 1),
        "o_rho_dust": sg(po["rho"]["dust"]), "o_rho_tcell": sg(po["rho"]["tcell"]), "o_rho_kt": sg(po["rho"]["kt"]),
        "o_p_kt": f"{po['p']['kt']:.3f}",
        "amend_date": "18 November 2026", "amend2_date": "24 November 2026", "eta_frozen_4": f"{ETA_FROZEN:.4f}",
        "spread2": f"{X['rule2']['spread']:.1f}", "band2": f"{X['rule2']['band']:.1f}",
        "prereg_date": "8 November 2026", "eta_frozen": f"{ETA_FROZEN:.3f}", "exp_n": str(EXP_N),
        "dust_mm": f"{DUST_RAIN_MM:.0f}", "exp_sd": f"{X['sd']:.1f}",
        **{f"rho_{k}": sg(T[k]["rho"]) for k in T},
        **{f"p_{k}": f"{T[k]['p']:.3f}" for k in T},
        **{f"ph_{k}": f"{T[k]['p_holm']:.3f}" for k in T},
        "part_dust_sky": sg(X["partial"]["dust_given_sky"]), "part_sky_dust": sg(X["partial"]["sky_given_dust"]),
        "part_heat_sky": sg(X["partial"]["heat_given_sky"]),
        "col_dust_kt": sg(X["collin"]["dust_kt"]), "col_dust_tcell": sg(X["collin"]["dust_tcell"]),
        **{f"pdj_{k}": sg(pdj(k), 1) for k in ("dust", "tcell", "kt")},
        "pnov_dust": sg(P[0]["dust"], 1), "pfeb_dust": sg(P[-1]["dust"], 1),
        "dust_nov_days": f"{P[0]['dust_x']:.0f}", "dust_feb_days": f"{P[-1]['dust_x']:.0f}",
        "dust_obs_max": f"{T['dust']['hi']:.0f}",
        "kt_winter_lo": f"{min(p['kt_x'] for p in P):.2f}", "kt_winter_hi": f"{max(p['kt_x'] for p in P):.2f}",
        "tc_winter_lo": f"{min(p['tcell_x'] for p in P):.0f}", "tc_winter_hi": f"{max(p['tcell_x'] for p in P):.0f}",
    })

    return {
        "experiment": X,
        "monthly": monthly, "daily": daily, "models": models, "daily_demand": DD,
        "daytime_air": TA, "daily_split": SC, "weather_xcheck": WX, "holdout": HO,
        "fit": {"a": a, "c": c, "r2": r2, "sd": sd, "a7": a7, "c7": c7, "sep_pred": sep_pred,
                "loo": [_r(v, 1) for v in loo_sun]},
        "forecast": fc, "typical_seasons": _typical_seasons(hist, DD), "backtest": [{"year": int(k), "kwh": _r(v, 0)} for k, v in annual.items()],
        "weather_years": {int(yr): [_r(yr_mo.loc[yr, mo] * calendar.monthrange(2027, mo)[1], 1) for mo in range(1, 13)]
                          for yr in yr_mo.index},
        "normal": normal, "seasons": seasons,
        "annual": ann[["year", "ghi", "clr", "kt"]].round(3).to_dict("records"),
        "trends": {"ghi": tg, "clr": tc, "kt": tk},
        "paint": paint, "heat": heat_tab, "life": life, "eta": eta, "facts": facts,
    }
