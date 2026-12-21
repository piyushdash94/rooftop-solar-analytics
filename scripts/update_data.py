"""Rebuild site/data.json, the only part of the article that changes month to month.

    python scripts/update_data.py

The article (site/index.html) is hand-written and published as it is. Its charts and the
numbers marked with data-k="..." read from site/data.json. When a new bill or new portal data
arrives: update the CSVs in data/, run this script, and edit prose only if a conclusion changed.
"""

from __future__ import annotations

import json
import re
import sys
from datetime import date
from pathlib import Path

import numpy as np
import pandas as pd

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))

from solar_analytics import physics, story  # noqa: E402
from solar_analytics.config import RAW_DIR, SITE, Tariff  # noqa: E402
from solar_analytics.loaders import load_bills, load_daily_meter  # noqa: E402
from solar_analytics.story import ETA_FROZEN, PUBLISHED_OCT_FORECAST, compute  # noqa: E402

OUT = ROOT / "site" / "data.json"


def money_to_label(bills):
    return pd.Timestamp(bills.period_end.iloc[-1]).strftime("%-d %B")


def r(x, n=1):
    return None if x is None or (isinstance(x, float) and np.isnan(x)) else round(float(x), n)


def main() -> None:
    B = compute()
    f = B["facts"]

    # ---- daily: exact portal import/export, metered generation where we have it, model always
    w = physics.effective_irradiation(physics.load_daily())
    w.index = w.index.tz_localize(None).normalize()
    meter = load_daily_meter()
    gen = pd.read_csv(ROOT / "data" / "daily_generation.csv", parse_dates=["date"], index_col="date")
    d = pd.DataFrame(index=pd.date_range(meter.index.min(), max(meter.index.max(), gen.index.max())))
    d = d.join(meter).join(gen[["generation_kwh"]]).join(gen[["import_kwh"]].rename(columns={"import_kwh": "imp_chart"}))
    d["import_kwh"] = d.import_kwh.fillna(d.imp_chart)
    d = d.join(w[["ALLSKY_SFC_SW_DWN", "PRECTOTCORR", "T2M", "e_eff"]])
    d["model"] = d.e_eff * SITE.kwp * ETA_FROZEN
    fa, fc0 = float(f["fit_a"]), float(f["fit_c"])
    d["line"] = fa * d.ALLSKY_SFC_SW_DWN + fc0          # the sunlight regression, applied day by day
    # before the solar meter's daily readings, estimate each day: the month's METERED total shared
    # out in proportion to the model's day-by-day expectation (never used to fit anything)
    bills = load_bills()
    d["est"] = np.nan
    for b in bills.itertuples():
        win = d.loc[b.period_start:b.period_end]
        d.loc[win.index, "est"] = b.generation_kwh * win.model / win.model.sum()
    d.loc[d.generation_kwh.notna(), "est"] = np.nan
    daily = [{"d": i.strftime("%Y-%m-%d"), "gen": r(x.generation_kwh), "est": r(x.est), "model": r(x.model),
              "line": r(x.line), "imp": r(x.import_kwh), "exp": r(x.export_kwh), "sun": r(x.ALLSKY_SFC_SW_DWN, 2),
              "rain": r(x.PRECTOTCORR)} for i, x in d.iterrows()]

    # ---- best days: metered (solar meter), estimated (bill shared by the model), and the
    #      biggest export days, which are exact and a floor on that day's generation
    day = lambda i: i.strftime("%-d %b")  # noqa: E731
    top_m = d.generation_kwh.dropna().nlargest(5)
    top_e = d.est.dropna().nlargest(5)
    top_x = d.export_kwh.dropna().nlargest(5)
    best = {"metered": [{"d": day(i), "kwh": r(v)} for i, v in top_m.items()],
            "estimated": [{"d": day(i), "kwh": r(v)} for i, v in top_e.items()],
            "export": [{"d": day(i), "kwh": r(v)} for i, v in top_x.items()],
            "est_max_month": top_e.index[0].strftime("%B"),
            "worst_metered": {"d": day(d.generation_kwh.idxmin()), "kwh": r(d.generation_kwh.min(), 2)}}
    by_mo = d.generation_kwh.fillna(d.est).groupby(d.index.month)
    best["month_best"] = [{"m": pd.Timestamp(2026, k, 1).strftime("%b"), "max": r(g.max()), "mean": r(g.mean())}
                          for k, g in by_mo]

    both = d.dropna(subset=["generation_kwh", "model", "line"])
    clear = both[both.ALLSKY_SFC_SW_DWN >= 4]
    rr = np.corrcoef(both.generation_kwh, both.model)[0, 1]
    over = d.dropna(subset=["generation_kwh", "export_kwh"])
    self_use = over.generation_kwh - over.export_kwh
    check = {"n": len(both), "from": both.index.min().strftime("%-d %b"), "to": both.index.max().strftime("%-d %b"),
             "total_err": r((both.generation_kwh.sum() / both.model.sum() - 1) * 100),
             "total_err_abs": r(abs(both.generation_kwh.sum() / both.model.sum() - 1) * 100),
             "r2": r(rr * rr * 100, 0), "mae": r((both.generation_kwh - both.model).abs().mean()),
             "clear_mae_pct": r(((clear.generation_kwh / clear.model) - 1).abs().mean() * 100, 0),
             "self_share": r(self_use.sum() / over.generation_kwh.sum() * 100, 0),
             "self_kwh": r(self_use.mean()), "overlap_days": len(over)}
    rl = np.corrcoef(both.generation_kwh, both.line)[0, 1]
    check["line_total_err"] = r((both.generation_kwh.sum() / both.line.sum() - 1) * 100)
    check["line_r2"] = r(rl * rl * 100, 0)
    check["line_mae"] = r((both.generation_kwh - both.line).abs().mean())
    # signed "model vs meter": positive means the model expected more than the panels made
    check["phys_vs_meter"] = r((both.model.sum() / both.generation_kwh.sum() - 1) * 100)
    check["line_vs_meter"] = r((both.line.sum() / both.generation_kwh.sum() - 1) * 100)
    check["line_under"] = r(-check["line_vs_meter"])
    sg = lambda v: f"{v:+.1f}%".replace("-", "−")  # noqa: E731
    check["phys_vs_meter_s"], check["line_vs_meter_s"] = sg(check["phys_vs_meter"]), sg(check["line_vs_meter"])
    check["exact_days"] = int((gen.get("gen_source", pd.Series(dtype=str)) == "portal table, exact").sum())

    # ---- the two models side by side, month by month (leave-one-out: each month predicted
    #      by the model fitted on the other months), and their twelve-month forecasts
    mods = {m["name"]: m for m in B["models"]}
    line_m, phys_m = mods["Sunlight only"], mods["Physics: panel-plane sun × heat"]
    compare = {
        "months": [{"label": m["month"], "actual": r(m["gen"] / m["days"], 2),
                    "line": r(m["gen"] / m["days"] * (1 + le / 100), 2),
                    "phys": r(m["gen"] / m["days"] * (1 + pe / 100), 2), "line_err": le, "phys_err": pe}
                   for m, le, pe in zip(B["monthly"], line_m["errs"], phys_m["errs"], strict=True)],
        "line": {"mae": r(line_m["mae"]), "worst": r(line_m["worst"]), "year": f["reg_total"]},
        "phys": {"mae": r(phys_m["mae"]), "worst": r(phys_m["worst"]), "year": f["fc_total"]},
        "temp_mae": r(mods["Sunlight + temperature"]["mae"]), "rain_mae": r(mods["Sunlight + rain"]["mae"]),
        "temp24_mae": r(mods["Sunlight + 24-hour temperature"]["mae"]),
        "poa_mae": r(mods["Physics: panel-plane sun"]["mae"]),
    }

    # ---- months: billed periods, then the current month to date from daily generation
    monthly = [{"label": m["month"], "start": m["start"], "days": m["days"], "gen": r(m["gen"]),
                "imp": r(m["imp"]), "exp": r(m["exp"]), "demand": r(m["demand"]), "sun": r(m["ghi"], 2),
                "expected": r(m["expected"]), "resid": r(m["resid"]), "bill": r(m["billed"], 0),
                "saved": r(m["saved"], 0)} for m in B["monthly"]]
    fc = [{"label": x["label"], "month": x["month"], "mean": r(x["mean"], 0), "p10": r(x["p10"], 0),
           "p90": r(x["p90"], 0), "line": r(x["regression"], 0)} for x in B["forecast"]]

    last_end = pd.Timestamp(B["monthly"][-1]["end"]) if "end" in B["monthly"][-1] else None
    cur = d[d.index > (last_end if last_end is not None else d.index.min())].dropna(subset=["generation_kwh"])
    mtd, mtd_days, pic = None, [], None
    if len(cur):
        cur = cur[cur.index.to_period("M") == cur.index[0].to_period("M")]  # the first unbilled month only
        mo = cur.index[0].month
        fmo = next((x for x in fc if x["month"] == mo), None)
        dim = cur.index[0].days_in_month
        mtd = {"label": cur.index[0].strftime("%B"), "days": len(cur), "dim": dim,
               "gen": r(cur.generation_kwh.sum(), 0), "per_day": r(cur.generation_kwh.mean()),
               "fc": fmo["mean"] if fmo else None, "fc_per_day": r(fmo["mean"] / dim) if fmo else None,
               "imp": r(cur.import_kwh.sum(), 0), "to": cur.index[-1].strftime("%-d %B")}
        cum = pd.read_csv(ROOT / "data" / "portal_cumulative.csv", parse_dates=["start_of_day"])
        ci = cum[cum.parameter == "import"].set_index("start_of_day").reading_kwh
        a0, a1 = cur.index[0], cur.index[-1] + pd.Timedelta(days=1)
        if a0 in ci.index and a1 in ci.index:  # exact month-to-date import from the meter, skipped days included
            mtd["imp"] = r(ci[a1] - ci[a0], 0)
        pic = story.month_picture(cur.index[0].strftime("%Y-%m-01"))
        if pic:  # whole-month account: exact days plus flagged estimates where the portal skipped days
            T = pic["totals"]
            mtd.update({"acct_to": pic["days"].index[-1].strftime("%-d %B"), "acct_days": len(pic["days"]),
                        "acct_imp": r(T["imp"], 0), "exp": r(T["exp"], 0), "demand": r(T["demand"], 0),
                        "net": r(T["net"], 0), "ss": r((T["gen"] - T["exp"]) / T["demand"] * 100, 0),
                        "offset": r(T["gen"] / T["demand"] * 100, 0),
                        "scr": r((T["gen"] - T["exp"]) / T["gen"] * 100, 0),
                        "dem_day": r(T["demand"] / len(pic["days"])), "n_est": int(pic["days"].est.sum()),
                        "est_days": " and ".join(i.strftime("%-d") for i in pic["days"].index[pic["days"].est])})
            gb = pic["gap_backtest"]
            mtd.update({"gap_n": gb["n"], "gap_exp": gb[gb["exp_rule"]], "gap_imp": gb[gb["imp_rule"]],
                        "gap_line": gb["line"], "gap_nb": gb["neighbours"], "gap2": gb["gap2_exp"],
                        "exp_rule": {"line": "the fitted relation between generation and solar used at home",
                                     "neighbours": "the neighbouring days' share of solar used at home",
                                     "average": "the average of the fitted generation-to-home-use relation and "
                                                "the neighbouring days' share of solar used at home"}[gb["exp_rule"]],
                        "imp_rule": {"even": "split evenly", "equal_demand": "shared so both days use the same",
                                     "demand_line": "shared along a line between the neighbouring days' use"}[gb["imp_rule"]]})
            mtd_days = [{"d": i.strftime("%-d %b"), "gen": r(x.gen, 2), "imp": r(x.imp, 2), "exp": r(x.exp, 2),
                         "self": r(x.self, 2), "demand": r(x.demand, 2), "est": bool(x.est),
                         "r_gen": r(x.r_gen, 2), "r_imp": r(x.r_imp, 2), "r_exp": r(x.r_exp, 2),
                         "imp_shown": bool(x.r_imp_shown), "exp_est": bool(x.r_exp_est)}
                        for i, x in pic["days"].assign(r_exp_est=lambda t: t.est.cumsum().shift(fill_value=0) > 0)
                        .iterrows()]

    winter = [x for x in fc if x["month"] in (11, 12, 1, 2)]
    compare["gap_year"] = r(sum(x["mean"] - x["line"] for x in fc), 0)
    compare["gap_winter"] = r(sum(x["mean"] - x["line"] for x in winter), 0)

    tests = [{"label": "October", "kind": "published forecast", "fc": round(PUBLISHED_OCT_FORECAST),
              "actual": r(B["monthly"][-1]["gen"], 0) if B["monthly"][-1]["month"] == "Oct" else None}]

    # ---- peak sun hours by month: daily sunlight in kWh/m² equals the hours of full 1 kW/m² sun.
    #      Ground and panel plane; 2026 (NASA, and ERA5 as a cross-check) against 2016-2025.
    hist = physics.effective_irradiation(physics.load_daily(RAW_DIR / "nasa_power_daily_2016_2025.csv"))
    hist.index = hist.index.tz_localize(None)
    if mtd:  # the month so far against its weather: days NASA has published, same calendar days in 2016-2025
        wx = cur.join(d[["model", "ALLSKY_SFC_SW_DWN"]], rsuffix="_d").dropna(subset=["model"])
        if len(wx):
            same = hist[(hist.index.month == mo) & hist.index.day.isin(wx.index.day)]
            mtd.update({"wx_days": len(wx), "wx_to": wx.index[-1].strftime("%-d %B"),
                        "sun": r(wx.ALLSKY_SFC_SW_DWN.mean(), 2), "sun_typ": r(same.ALLSKY_SFC_SW_DWN.mean(), 2),
                        "sun_vs": r((wx.ALLSKY_SFC_SW_DWN.mean() / same.ALLSKY_SFC_SW_DWN.mean() - 1) * 100, 0),
                        "vs_fc": r((mtd["per_day"] / mtd["fc_per_day"] - 1) * 100, 0),
                        "vs_exp": r((wx.generation_kwh.sum() / wx.model.sum() - 1) * 100, 0)})
            h1, h2 = wx.iloc[: len(wx) // 2], wx.iloc[len(wx) // 2:]
            mtd.update({"exp_a": r(abs(h1.generation_kwh.sum() / h1.model.sum() - 1) * 100, 0),
                        "exp_b": r(abs(h2.generation_kwh.sum() / h2.model.sum() - 1) * 100, 0),
                        "a_to": h1.index[-1].strftime("%-d"), "b_from": h2.index[0].strftime("%-d")})
            rain = d.PRECTOTCORR.dropna() if "PRECTOTCORR" in d else pd.Series(dtype=float)
            if len(rain[rain >= 5]):
                mtd["last_rain"] = rain[rain >= 5].index.max().strftime("%-d %B")
            mtd["exp_short"] = abs(mtd["vs_exp"])
            mtd["exp_dir"] = "below" if mtd["vs_exp"] < 0 else "above"
    yr = hist.ALLSKY_SFC_SW_DWN.groupby([hist.index.year, hist.index.month]).mean().unstack()
    yp = hist.poa.groupby([hist.index.year, hist.index.month]).mean().unstack()
    WX = B["weather_xcheck"]
    e5 = WX["daily"].copy()
    e5.index = e5.index.tz_localize(None)
    live = slice(bills.period_start.iloc[0], bills.period_end.iloc[-1])
    w26, e26 = w.loc[live], e5.loc[live]
    mo = lambda s: s.groupby(s.index.month).mean()  # noqa: E731
    g26, p26, gE, act = mo(w26.ALLSKY_SFC_SW_DWN), mo(w26.poa), mo(e26.ALLSKY_SFC_SW_DWN), mo(e26.active)
    psh = [{"m": pd.Timestamp(2026, k, 1).strftime("%b"), "typ": r(yr[k].mean(), 2), "lo": r(yr[k].min(), 2),
            "hi": r(yr[k].max(), 2), "typ_poa": r(yp[k].mean(), 2),
            "nasa": r(g26.get(k), 2), "poa": r(p26.get(k), 2), "era5": r(gE.get(k), 2), "active": r(act.get(k))}
           for k in range(1, 13)]
    pk = [x for x in psh if x["nasa"] is not None]
    sun = {"months": psh,
           "best": max(pk, key=lambda x: x["nasa"])["m"], "best_v": max(x["nasa"] for x in pk),
           "worst": min(pk, key=lambda x: x["nasa"])["m"], "worst_v": min(x["nasa"] for x in pk),
           "may_vs_typ": r((psh[4]["nasa"] / psh[4]["typ"] - 1) * 100, 0),
           "dec_gain": r((psh[11]["typ_poa"] / psh[11]["typ"] - 1) * 100, 0),
           "jun_loss": r((1 - psh[5]["typ_poa"] / psh[5]["typ"]) * 100, 0),
           "active_lo": r(min(x["active"] for x in pk), 0), "active_hi": r(max(x["active"] for x in pk), 0)}

    # ---- temperature inside the generating hours (what the heat loss now uses) vs the 24-h mean
    TA = B["daytime_air"]
    tmo = mo(w26.t_cell)
    temps = [{"m": pd.Timestamp(2026, k, 1).strftime("%b"), "t24": r(TA["t_24"][k]), "tday": r(TA["t_air"][k]),
              "tcell": r(tmo[k]), "loss": r(TA["loss_model"][k]), "loss24": r(TA["loss_24h"][k]),
              "era5": r(mo(e26.T_DAY).get(k))} for k in sorted(TA["t_air"]) if k in tmo.index and 2 <= k <= 10]
    hot = max(temps, key=lambda x: x["loss"])
    heat = {"months": temps, "hot": hot["m"], "hot_loss": hot["loss"], "hot_loss24": hot["loss24"],
            "hot_tcell": hot["tcell"], "hot_tday": hot["tday"],
            "gap_dry": r(np.mean([TA["gap"][k] for k in (2, 3, 4)])), "gap_wet": r(np.mean([TA["gap"][k] for k in (7, 8, 9)])),
            "shift_max": r(TA["shift_max"]), "may_24h": r(TA["may_24h"]),
            "era5_gap": r(-WX["tday_gap"]), "era5_apr": r(TA["t_air"][4] - mo(e26.T_DAY)[4])}

    # ---- the second weather source, month by month
    xr = {m: (a, b2) for m, a, b2 in zip(WX["months"], WX["resid_nasa"], WX["resid_era5"], strict=True)}
    xcheck = {"months": [{"m": m, "nasa": r(a, 2), "era5": r(b2, 2), "rn": r(xr[m][0]), "re": r(xr[m][1])}
                         for m, a, b2 in zip(WX["months"], WX["ghi_nasa"], WX["ghi_era5"], strict=True)],
              "r": r(WX["r_daily"], 2), "more": r((WX["ratio"] - 1) * 100, 0), "n": WX["n_days"],
              "loo_nasa": r(WX["loo_nasa"]), "loo_era5": r(WX["loo_era5"]),
              "may_era5": r(xr["May"][1]), "monsoon_era5_lo": r(min(xr[m][1] for m in ("Jul", "Aug", "Sep"))),
              "monsoon_era5_hi": r(max(xr[m][1] for m in ("Jul", "Aug", "Sep"))),
              "monsoon_more": r(np.mean([WX["ghi_era5"][i] / WX["ghi_nasa"][i] - 1 for i in (5, 6, 7)]) * 100, 0)}

    # ---- blind daily test: models fitted only on the bills before the first daily reading
    H = B["holdout"]
    sg1 = lambda v: f"{v:+.0f}%".replace("-", "−")  # noqa: E731
    holdout = {k: {"bias": r(H[k]["bias"]), "bias_s": sg1(H[k]["bias"]), "mae": r(H[k]["mae"]),
                   "r2": r(H[k]["r2"] * 100, 0)} for k in ("physics", "line", "persistence", "typical")}
    for k in ("physics", "line"):
        holdout[k].update({"clear_s": sg1(H[k]["clear_bias"]), "cloudy_s": sg1(H[k]["cloudy_bias"])})
    holdout.update({"n": H["physics"]["n"], "train_bills": H["train_bills"], "skill": r(H["skill"] * 100, 0),
                    "n_clear": H["n_clear"], "n_cloudy": H["n_cloudy"],
                    "roll_n": H["rolling"]["n"], "roll_fit": r(H["rolling"]["daily_fit_mae"]),
                    "roll_phys": r(H["rolling"]["physics_mae"]),
                    "train_to": pd.Timestamp(bills.period_end[bills.period_end < H["from"]].max()).strftime("%B")})

    # ---- performance ratio (IEC 61724-1): output / (rated kW x sunlight on the panel plane in kWh/m²).
    #      It removes how sunny the month was. The temperature-corrected PR also divides out the heat
    #      loss (to 25 °C, the datasheet rating), so a healthy array should hold it flat. Front-plane
    #      sunlight only: bifacial rear gain lands in the numerator and lifts both above the usual
    #      0.80-0.85. Satellite sunlight, so compare months with each other, not with other systems.
    prs = []
    for b in bills.itertuples():
        s = w.loc[b.period_start:b.period_end]
        cov = b.days / s.poa.notna().sum()                       # same coverage scaling as the model
        H, He = s.poa.sum() * cov, s.e_eff.sum() * cov
        prs.append({"m": b.period_start.strftime("%b"), "pr": r(b.generation_kwh / (SITE.kwp * H), 3),
                    "prt": r(b.generation_kwh / (SITE.kwp * He), 3),
                    "tcell": r(np.average(s.t_cell.dropna(), weights=s.poa[s.t_cell.notna()]))})
    dpr = d.dropna(subset=["generation_kwh"]).join(w[["poa"]], rsuffix="_w").dropna(subset=["poa"])
    dpr = dpr.generation_kwh / (SITE.kwp * dpr.poa)
    prt = np.array([x["prt"] for x in prs])
    lo = min(prs, key=lambda x: x["pr"])
    days_live = (bills.period_end.iloc[-1] - bills.period_start.iloc[0]).days + 1
    pr = {"months": prs, "mean": r(np.mean([x["pr"] for x in prs]), 2),
          "lo_m": lo["m"], "lo": r(lo["pr"], 2), "hi_m": max(prs, key=lambda x: x["pr"])["m"],
          "hi": r(max(x["pr"] for x in prs), 2), "prt_lo": r(prt.min(), 2), "prt_hi": r(prt.max(), 2),
          "prt_med": r(np.median(prt), 2), "prt_cv": r(prt.std() / prt.mean() * 100, 0),
          "day_lo": r(dpr.min(), 2), "day_hi": r(dpr.max(), 2), "day_n": int(len(dpr)),
          "cuf": r(bills.generation_kwh.sum() / (SITE.kwp * 24 * days_live) * 100), "days_live": days_live}
    pr["below"] = [x["m"] for x in prs if x["prt"] < pr["prt_med"] * 0.95]
    pr["below_s"] = " and ".join(pd.Timestamp(f"2026-{x} 1").strftime("%B") for x in pr["below"]) or "no month"

    # ---- the latest bill against its typical-month forecast and against its actual weather
    lm = B["monthly"][-1]
    lfc = next(x for x in fc if x["month"] == pd.Timestamp(lm["start"]).month)
    ls = next(x for x in psh if x["m"] == pd.Timestamp(lm["start"]).strftime("%b"))
    yrs = yr[pd.Timestamp(lm["start"]).month]
    latest_check = {"fc": lfc["mean"], "fc_lo": lfc["p10"], "vs_fc": r((lm["gen"] / lfc["mean"] - 1) * 100),
                    "expected": r(lm["expected"], 0), "vs_exp": r((lm["gen"] / lm["expected"] - 1) * 100),
                    "sun": ls["nasa"], "sun_typ": ls["typ"], "sun_vs": r((ls["nasa"] / ls["typ"] - 1) * 100, 0),
                    "darker_years": int((yrs < ls["nasa"]).sum()), "n_years": int(len(yrs))}
    latest_check["sun_below"] = r(abs(latest_check["sun_vs"]), 0)
    latest_check["without"] = r(lm["billed"] + lm["saved"], 0)
    latest_check["exp_short"] = r(abs(latest_check["vs_exp"]))
    latest_check["exp_dir"] = "below" if latest_check["vs_exp"] < 0 else "above"

    # ---- what a solar unit is worth. Savings are slab-aware: the energy charge on the household's use
    #      minus the charge on the net units actually billed. A unit saved from the top slab is worth
    #      6.10 + 4% duty; once the net bill drops below 400 units, the last solar units come off the
    #      5.70 slab, and below 200 off the 4.70 slab, so each is worth less.
    tariff = Tariff()
    edges = np.cumsum([wdt for wdt, _ in tariff.slabs])
    def rate_at(units):  # noqa: E306
        return next(rt for e, (_, rt) in zip(edges, tariff.slabs, strict=True) if units <= e)
    val = []
    for b in bills.itertuples():
        dem = b.import_kwh + b.generation_kwh - b.export_kwh
        net = b.import_kwh - b.export_kwh
        sv = tariff.cost(dem) - tariff.cost(net)
        val.append({"m": b.period_start.strftime("%b"), "per_kwh": r(sv / b.generation_kwh, 2),
                    "net": r(net, 0), "slab": rate_at(net), "other": r(b.billed_amount_inr - tariff.cost(net), 0)})
    lowv = min(val, key=lambda x: x["per_kwh"])
    worth = {"months": val, "top": r(tariff.marginal_rate, 2),
             "avg": r(float(f["saved_total"].replace(",", "")) / bills.generation_kwh.sum(), 2),
             "low_m": lowv["m"], "low": lowv["per_kwh"], "low_net": lowv["net"],
             "top_months": sum(x["slab"] == tariff.slabs[-1][1] for x in val), "n": len(val),
             "latest": val[-1], "other_typ": r(np.median([x["other"] for x in val[1:-1]]), 0)}

    # ---- the grid account: what the daily import/export data says on its own
    dm = meter.dropna(subset=["import_kwh", "export_kwh"])
    netx = dm[dm.export_kwh > dm.import_kwh]
    jm = d.dropna(subset=["generation_kwh", "export_kwh"])
    su = jm.generation_kwh - jm.export_kwh
    sl, ic = np.polyfit(jm.generation_kwh, su, 1)
    wk = dm.import_kwh.groupby(dm.index.dayofweek).mean()
    mo_imp = dm.import_kwh.groupby(dm.index.to_period("M")).mean()
    gen_tot, exp_tot = float(bills.generation_kwh.sum()), float(bills.export_kwh.sum())
    grid = {"days": int(len(dm)), "netx_n": int(len(netx)), "netx": [day(i) for i in netx.index],
            "imp_max": {"d": day(dm.import_kwh.idxmax()), "kwh": r(dm.import_kwh.max())},
            "imp_min": {"d": day(dm.import_kwh.idxmin()), "kwh": r(dm.import_kwh.min())},
            "noexp_n": int((dm.export_kwh < 0.5).sum()),
            "self_slope": r(sl, 2), "self_third": r(sl * 100, 0), "self_n": int(len(jm)),
            "self_pts": [{"g": r(x, 2), "s": r(y, 2), "d": day(i)} for i, x, y in zip(jm.index, jm.generation_kwh, su, strict=True)],
            "self_ic": r(ic, 2),
            **{f"{k}_exp": r((1 - su[mk].sum() / jm.generation_kwh[mk].sum()) * 100, 0) for k, mk in
               (("dull", jm.generation_kwh < 6), ("sunny", jm.generation_kwh >= 12))},
            "sunny_n": int((jm.generation_kwh >= 12).sum()), "dull_n": int((jm.generation_kwh < 6).sum()),
            "sunny_use": r(su[jm.generation_kwh >= 12].mean()), "wk_lo": r(wk.min()), "wk_hi": r(wk.max()),
            "imp_first": r(mo_imp.iloc[0]), "imp_peak": r(mo_imp.max()), "imp_peak_m": mo_imp.idxmax().strftime("%B"),
            "imp_last": r(mo_imp.iloc[-1]), "imp_last_m": mo_imp.index[-1].strftime("%B"),
            "used_kwh": r(gen_tot - exp_tot, 0), "exp_kwh": r(exp_tot, 0),
            "used_pct": r((gen_tot - exp_tot) / gen_tot * 100, 0), "exp_pct": r(exp_tot / gen_tot * 100, 0)}

    # ---- use, import and export against the day's temperature: averages per 1 °C (ordinary days only)
    hp = pd.DataFrame(B["daily_demand"]["points"]).assign(d=lambda x: pd.to_datetime(x.d)).set_index("d")
    hp = hp[hp.e == ""].join(meter[["import_kwh", "export_kwh"]]).dropna(subset=["import_kwh", "export_kwh"])
    tb_ = hp.groupby(hp.t.round()).agg(use=("y", "mean"), imp=("import_kwh", "mean"), exp=("export_kwh", "mean"),
                                       n=("y", "size"))
    tb_ = tb_[tb_.n >= 3]
    by_temp = [{"t": int(t), "use": r(x.use), "imp": r(x.imp), "exp": r(x.exp), "n": int(x.n)} for t, x in tb_.iterrows()]
    cool, hot = tb_[tb_.index <= 24], tb_[tb_.index >= 32]
    temp_note = {"cool_use": r(np.average(cool.use, weights=cool.n)), "hot_use": r(np.average(hot.use, weights=hot.n)),
                 "cool_imp": r(np.average(cool.imp, weights=cool.n)), "hot_imp": r(np.average(hot.imp, weights=hot.n)),
                 "cool_exp": r(np.average(cool.exp, weights=cool.n)), "hot_exp": r(np.average(hot.exp, weights=hot.n))}

    temp_note["ratio"] = r(temp_note["hot_imp"] / temp_note["cool_imp"], 1)

    # ---- what one more kW of the same panels would have saved: each month's net bill falls by a
    #      third of that month's generation; the slabs decide what each extra unit is worth
    xs, xk = 0.0, 0.0
    for b in bills.itertuples():
        net = b.import_kwh - b.export_kwh
        extra = b.generation_kwh / SITE.kwp
        xs += tariff.cost(net) - tariff.cost(max(net - extra, 0.0))
        xk += extra
    extra_kw = {"saved": r(xs, 0), "kwh": r(xk, 0), "per_kwh": r(xs / xk, 2)}

    paid = float(bills.billed_amount_inr.sum())
    saved = float(f["saved_total"].replace(",", ""))
    money = {"paid": r(paid, 0), "without": r(paid + saved, 0), "cut": r(saved / (paid + saved) * 100, 0),
             "gen": r(bills.generation_kwh.sum(), 0), "imp": r(bills.import_kwh.sum(), 0),
             "exp": r(bills.export_kwh.sum(), 0), "net": r(bills.import_kwh.sum() - bills.export_kwh.sum(), 0)}

    # ---- the same ledger carried to the last day with meter data: the unbilled month is an estimate.
    #      Slabs are monthly, so its units are scaled to a full month, priced, and scaled back.
    led = {"to": money_to_label(bills), **{k: money[k] for k in ("gen", "imp", "exp", "net", "paid", "without")},
           "saved": r(saved, 0), "cut": money["cut"], "est_paid": 0, "est_saved": 0, "est_to": ""}
    if pic:
        T, nd = pic["totals"], len(pic["days"])
        mdays = pic["days"].index[0].days_in_month
        k = mdays / nd
        price = lambda u: tariff.cost(max(u, 0.0) * k) / k  # noqa: E731
        other = float(np.median([b.billed_amount_inr - tariff.cost(b.import_kwh - b.export_kwh)
                                 for b in bills.itertuples()])) * nd / mdays
        e_paid, e_without = price(T["net"]) + other, price(T["demand"]) + other
        tot_paid, tot_saved = paid + e_paid, saved + e_without - e_paid
        led.update({"to": pic["days"].index[-1].strftime("%-d %B"),
                    "gen": r(bills.generation_kwh.sum() + T["gen"], 0), "imp": r(bills.import_kwh.sum() + T["imp"], 0),
                    "exp": r(bills.export_kwh.sum() + T["exp"], 0),
                    "net": r(bills.import_kwh.sum() - bills.export_kwh.sum() + T["net"], 0),
                    "paid": r(tot_paid, 0), "without": r(tot_paid + tot_saved, 0), "saved": r(tot_saved, 0),
                    "cut": r(tot_saved / (tot_paid + tot_saved) * 100, 0), "est_paid": r(e_paid, 0),
                    "est_saved": r(e_without - e_paid, 0), "est_month": pic["days"].index[0].strftime("%B"),
                    "est_to": pic["days"].index[-1].strftime("%-d %B")})

    # ---- winter (15 Oct - 14 Mar) vs summer, from the meters: where the solar went, how the house's
    # units were covered. Generation before 21 Oct is each bill's metered total shared by the model.
    sd = d[["import_kwh", "export_kwh"]].copy()
    sd["gen"] = d.generation_kwh.fillna(d.est)
    if pic:
        pd_ = pic["days"]
        sd.loc[pd_.index, ["import_kwh", "export_kwh"]] = pd_[["imp", "exp"]].values
    sd = sd.dropna()
    md = sd.index.month * 100 + sd.index.day
    def share(x):
        g, e, i = x.gen.sum(), x.export_kwh.sum(), x.import_kwh.sum()
        dem = i + g - e
        return {"days": int(len(x)), "home": r((g - e) / g * 100, 0), "out": r(e / g * 100, 0),
                "direct": r((g - e) / dem * 100, 0), "credit": r(e / dem * 100, 0),
                "billed": r((i - e) / dem * 100, 0), "gen_day": r(g / len(x)), "dem_day": r(dem / len(x))}
    win = (md >= 1015) | (md <= 314)
    TS = B["typical_seasons"]
    seasons = {"winter": share(sd[win]), "summer": share(sd[~win]), "all": share(sd), "to": day(sd.index[-1]),
               "typical": TS}
    for k in ("winter", "summer"):  # the donut slices must close to 100 after rounding
        x = seasons[k]
        x["out"] = 100 - x["home"]
        x["billed"] = 100 - x["direct"] - x["credit"]
    tw, ts_ = TS["winter"], TS["summer"]
    seasons["ratio_w"], seasons["ratio_s"] = r(tw["dem_day"] / tw["gen_day"], 1), r(ts_["dem_day"] / ts_["gen_day"], 1)

    # ---- the models refitted on the metered DAYS (exact solar meter, NASA weather) beside the bill fits
    dfit = d.dropna(subset=["generation_kwh", "e_eff", "ALLSKY_SFC_SW_DWN"]).loc["2026-10-21":]
    eta_day = float(dfit.generation_kwh.sum() / (dfit.e_eff.sum() * SITE.kwp))
    la, lb = np.polyfit(dfit.ALLSKY_SFC_SW_DWN, dfit.generation_kwh, 1)
    eta_bill = float(B["eta"])
    yr_typ = sum(x["mean"] for x in fc)
    daily_fit = {"n": int(len(dfit)), "from": day(dfit.index[0]), "to": day(dfit.index[-1]),
                 "eta_day": r(eta_day, 3), "eta_bill": r(eta_bill, 3), "eta_gap": r((eta_day / eta_bill - 1) * 100),
                 "line_a": r(la, 2), "line_b": r(lb, 2), "bill_a": r(fa, 2), "bill_b": r(fc0, 2),
                 "year_bill": r(yr_typ, 0), "year_day": r(yr_typ * eta_day / eta_bill, 0)}
    daily_fit["eta_gap_abs"] = abs(daily_fit["eta_gap"])
    daily_fit.update({"n_bills": int(len(bills)), "bills_to": pd.Timestamp(bills.period_end.iloc[-1]).strftime("%B")})

    hinge = B["daily_demand"]
    out = {
        "updated": date.today().isoformat(),
        "bills_through": B["facts"]["last"],
        "headline": {"gen": f["gen_total"], "saved": f["saved_total"], "offset": f["offset_life"],
                     "self": f["ss_life"], "credit": f["credit_share"], "year": f["fc_total"],
                     "year_lo": f["yr_min"], "year_hi": f["yr_max"], "r2": f["fit_r2_pct"],
                     "bills": len(B["monthly"]), "days": f["n_days"], "fit_a": f["fit_a"], "fit_c": f["fit_c"],
                     "may": f["r_may"], "jul": f["jul_pct"].lstrip("−-"), "aug": f["aug_pct"].lstrip("−-"),
                     "white": f["paint_kwh"]},
        "latest": monthly[-1], "mtd": mtd, "sky": story.sky_check(), "mtd_days": mtd_days, "tests": tests, "check": check, "compare": compare,
        "coverage": {"bill_from": B["monthly"][0]["start"], "bills": len(monthly),
                     "meter_days": int(meter.import_kwh.notna().sum()),
                     "meter_from": meter.index.min().strftime("%-d %b"), "meter_to": meter.index.max().strftime("%-d %b"),
                     "gen_days": int(gen.generation_kwh.notna().sum()),
                     "gen_from": gen.index.min().strftime("%-d %b"), "gen_to": gen.generation_kwh.last_valid_index().strftime("%-d %b"),
                     "sun_to": w.ALLSKY_SFC_SW_DWN.last_valid_index().strftime("%-d %b")},
        "monthly": monthly, "forecast": fc, "daily": daily, "best": best, "sun": sun, "heat": heat,
        "money": money, "ledger": led, "seasons": seasons, "daily_fit": daily_fit, "grid": grid, "by_temp": by_temp, "temp_note": temp_note, "extra_kw": extra_kw, "xcheck": xcheck, "pr": pr, "latest_check": latest_check, "worth": worth, "holdout": holdout,
        "feels": {**{k: (r(v, 2) if not isinstance(v, list) else [{kk: r(vv, 2) for kk, vv in x.items()} for x in v])
                     for k, v in (hinge.get("feels") or {}).items()},
                  **({"pct": r(hinge["feels"]["r2"] * 100, 0), "air_pct": r(hinge["feels"]["r2_air"] * 100, 0)}
                     if hinge.get("feels") else {})},
        "hinge": {"base": r(hinge["base"]), "slope": r(hinge["slope"]), "tb": r(hinge["tb"]),
                  "points": [{"t": p["t"], "y": p["y"], "e": p["e"]} for p in hinge["points"]]},
    }
    OUT.write_text(json.dumps(out, separators=(",", ":")), encoding="utf-8")
    n = sync_defaults(out)
    print(f"wrote {OUT.relative_to(ROOT)} ({OUT.stat().st_size / 1024:.0f} KB): "
          f"{len(monthly)} bills, {len(daily)} days, check n={check['n']}; {n} fallback numbers refreshed")


def _jsfmt(v) -> str:
    """Mirror of the page's fmt(): thousands get separators, whole numbers drop the .0."""
    if isinstance(v, (int, float)) and not isinstance(v, bool):
        if abs(v) >= 1000:
            return f"{round(v):,}"
        return str(int(v)) if float(v).is_integer() else repr(float(v))
    return str(v)


def sync_defaults(data: dict) -> int:
    """Refresh the fallback text of every data-k number in site/index.html. Prose is untouched."""
    page = ROOT / "site" / "index.html"
    html = page.read_text(encoding="utf-8")

    def get(path):
        d = data
        for k in path.split("."):
            d = d[int(k)] if isinstance(d, list) else d[k]
        return d

    changed = 0

    def sub(m):
        nonlocal changed
        want = _jsfmt(get(m.group(1)))
        changed += want != m.group(2)
        return f'data-k="{m.group(1)}">{want}<'

    page.write_text(re.sub(r'data-k="([\w.]+)">([^<]*)<', sub, html), encoding="utf-8")
    return changed


if __name__ == "__main__":
    main()
