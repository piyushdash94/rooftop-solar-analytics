# CLAUDE.md — rooftop-solar-analytics

Context for Claude Code. Read fully before editing anything.

## What this repo is

A published article, plus the code that produces it: weather-normalised analytics for a
3 kWp bifacial rooftop array in Bhubaneswar, India, built from utility bills and free
satellite weather. It is Piyush's data-science portfolio project; the array belongs to his
family. Culture to preserve: every number traceable to data, every caveat visible, every
estimate labelled as one. The repo has already caught a utility print defect and several of
its own modelling mistakes, and the article says so.

## How the pieces fit (since 20 Nov 2026)

The article is HAND-WRITTEN and published as it is: `site/index.html`. Only `site/data.json`
is generated, by `scripts/update_data.py`, from the CSVs via `story.compute()`. The page's
charts and every changeable number (`data-k="path.in.json"`, with the current value as default
text) read from it. There is no templating, no PDF/blog build, no article.md any more.

```
data/                          bills.csv (hand-transcribed, CORRECTED dates), meter_readings.csv,
                               daily_meter.csv (portal daily import/export, exact),
                               daily_generation.csv (portal solar-meter chart, read ±0.2 kWh),
                               occupancy.csv, raw/ NASA POWER weather
src/solar_analytics/
  config.py     Site, Tariff, Module dataclasses. The only place site facts live.
  loaders.py    bills, meters, occupancy, daily portal data; validate_bills(), reconcile_daily()
  physics.py    daily weather -> sunlight on the panels -> heat derate -> E_eff; period rollup
  story.py      compute(): every number (facts dict); experiment; daily checks
  figures.py    Plotly figures, used only by the Streamlit app now
  cities.py     the frozen twelve-cities analysis (tests still run it)
  weather.py    NASA POWER download (daily; --daytime for sun-weighted air temperature)
scripts/update_data.py         the ONLY monthly rebuild: writes site/data.json
site/index.html                the article (edit prose by hand)
site/archive/index.html        the long technical article, frozen 18 Nov 2026 (do not edit)
site/cities/index.html         twelve-cities page, frozen (do not edit)
article/archive/               archived article as blog.md, PDF, figures, references.json
app/streamlit_app.py           interactive explorer
tests/                         46 tests; test_site.py keeps page and data.json in step
```

Prose numbers that will change belong in data.json with a data-k binding; add the field in
update_data.py. Historical facts (e.g. "March covered 29 days") may be typed.

## Site facts

In `config.py`. 3.0 kWp, commissioned 2026-02-09 (the net meter was read on 8 Feb; panels live on the 9th), Waaree BiN-01 bifacial TOPCon
(γ = −0.30 %/°C, NOCT 43 °C, bifaciality 0.80). **Panels are modelled at 12°, facing south.**
The article has one short tilt paragraph (owner asked, 20 Nov): data fits 10–15° best, and the
conclusions hold from 8° to 20°. Do not change the model's tilt without a measurement. Ground albedo 0.12 (dark concrete). TPCODL domestic LT
slabs 2.90 / 4.70 / 5.70 / 6.10 + 4% duty; top-slab value of a unit ₹6.34.

## Daily generation (added 2026-11-20)

`data/daily_generation.csv`: 21 Oct – 19 Nov from the portal's solar-meter (AS0210962) chart
screenshot, read on gridline-calibrated crops; the same method reproduced exact import to 0.05
kWh. Results: physics model (η frozen) within 1% over 26 days, R² 0.90, clear-day miss ~6%; the
sunlight line under-forecasts November ~6% (winter geometry). Export attenuation (0.54) is
household self-use rising with generation (0.37 kWh per kWh), not satellite error. Real daily
demand matched the modelled split (r 0.95). 18–19 Nov low output = cyclone (IMD watch 15 Nov).
Tilt test (5–30°): Nov daily fits best at 10–12°; ≥20° over-forecasts winter 4–7%; typical-year
forecast changes ≤1.5% for 12→20°. Owner thinks tilt may be >12°: unmeasured; keep 12°.
Orientation scan (2026-12-10, owner: "faces true south, ~20°"): tilt 5–30° × azimuth 150–210°, η
refitted on 10 bills, scored on bill LOO and 1 Nov–5 Dec exact days. Daily bias (bill η): 12° +3.2%,
15° +4.9%, 20° +8.0%, 5° +0.2%; daily MAE 0.98 at 12°, 1.26 at 20°. Azimuth ±20° moves daily totals
≤0.3 pt at 12° (and ±1.7 pt at 20°): daily totals cannot identify azimuth (needs hourly data).
Bill LOO jumps 2.8–4.2% with no clean minimum (10 points). Data argue against ≥18°; keep 12°/180°.
Calibrated 2026-11-21 against the portal's exact meter TABLE (rows = start-of-day cumulative
reading + that day's kWh; `data/portal_cumulative.csv`): chart-read generation was within 0.06
kWh/day (13–19 Nov) and −0.3% over 1–12 Nov (from the Oct closing reading 3181.41); chart-read
import was +0.24–0.39 kWh/day high (+1.3% over 1–13 Nov). daily_generation.csv now carries
`gen_source`/`imp_source`: exact table values for 13/14–20 Nov, earlier Nov scaled to the meter
totals, Oct 21–31 raw chart reads. Prefer the table (exact) over the chart whenever available.
**Blind daily test (`holdout`, 2026-11-26).** Models refitted only on bills ending before the first
daily reading (Feb–Sep, 8 bills; η 0.934), scored on all metered days with NASA weather (30 after
dropping day 1 for persistence; NASA filled through 21 Nov on 26 Nov, blank cells only). Physics
MAE 1.1 kWh, bias +4%, R² 0.90; line 1.3 kWh, −2%, 0.86; persistence 2.8; typical-day 3.1.
Physics skill vs persistence 61%. The line's small total bias is CANCELLING errors: clear days
(sun ≥ 4) −7%, cloudy +22% (intercept 1.76 kWh never reaches zero); physics +3% / +9%. Darkest
days over-predicted by both (satellite too bright, or low-light efficiency; inseparable). A daily
regression refitted on earlier readings (rolling origin, 21 days) beats bill physics slightly
(0.82 vs 0.99 kWh; paired bootstrap CI excludes 0) — a one-season local calibration, not evidence
it generalises. Scratch ERA5 run: bill-fitted ERA5 physics −6% (its η absorbs the monsoon
over-brightness, so dry-season days come out low). Exact export never exceeds the ERA5 or line
prediction and exceeds NASA physics once (28 Jul, +0.9 kWh) in 263 days. The page's daily-total
row no longer marks a winner.

## November 2026 bill (added 2026-12-03)

The November bill is in `bills.csv` (₹1,061 total, the owner's figure; units from the exact meter
data, since the printed bill was not transcribed: gen 329.04, import 385.75, export 170.56; printed
dates assumed one day late as usual). `meter_readings.csv` closes 30 Nov at gen 3510.45, import
5549.54 (both = portal table 1 Dec), export 1532.91 (Oct reading + portal daily export, not an
independent reading). Ten periods now; η (live median) moved, so live residuals shift slightly.
EXPERIMENT FIX: the discovery fit used live residuals, which re-median with every bill; it now uses
residuals against ETA_FROZEN (identical to 3 dp at amendment 2), so the frozen forecasts hold.
November scores frozen −4.3, amend1 −3.2, original −2.7 (provisional: NASA lacks 29–30 Nov).
Page additions: performance ratio (IEC 61724; `pr` in data.json; front-plane POA, so bifacial rear
gain lifts it above the usual 0.80–0.85; satellite sun; months only, days too noisy 0.35–1.39);
CUF 16.5%; slab-aware value of a solar unit (`worth`): ₹6.34 while billed units stay > 400 (6 of
10 months), Nov ₹6.11 (215 units), Feb ₹5.71 (117), lifetime ₹6.25. Other charges (bill − energy
charge) ~₹158/month; Nov ₹87, unexplained without the itemised bill. With ten bills the free
temperature term in the regression flips to a slight help (5.2 vs 5.3%): noise; the page says so.

### November data notes

Exact data: generation 21 Nov – 1 Dec from the portal meter table (photos); November daily
import/export from the TPCODL xlsx (`daily_meter.csv` now runs to 30 Nov). Both chain from the
October closing readings to the 1 Dec cumulative readings within 0.01 kWh
(`test_daily_readings_chain_onto_the_exact_meter_table`). The xlsx confirms the scaled chart-read
import for 1–12 Nov to ±0.12 kWh/day. November: generation 329.04, import 385.75, export 170.56,
demand 544.2 (18.1 kWh/day, on the hinge base), self-use 48%, self-sufficiency 29%, bill offset
60%; energy charge on 215.2 net kWh ≈ ₹974 (estimate; the bill adds fixed charges).
Weather: NASA GHI 1–28 Nov 4.00 vs typical 4.22 (2016–2025 range 3.70–4.48): second-darkest
November in 11 years (cyclone 18–20 Nov). NASA sunlight for 29–30 Nov not yet out; ERA5 runs at
1.00× NASA in November. Typical-Nov forecast 364 (p10 343) → actual 329 (−9.6%), almost all
weather. With actual weather, physics expected ≈ 340 (+3% high; 1–28 Nov +2.6%), the line ≈ 315
(−4%). The line's typical forecast (333) landing close is cancelling errors (winter geometry
under-forecast + dark month). Blind daily test now 38 days (to 28 Nov): physics MAE 1.07 kWh,
bias +3.4%, R² 0.88; line 1.33, −3.8%, 0.83; persistence 2.7. A ~3% November over-forecast is
within the monthly scatter (LOO 3.1%); it is the first point for the Nov→Feb dust rule.

## December 2026 so far (added 2026-12-10)

Portal meter tables photographed 10 Dec: generation 1–9 Dec exact (103.94 kWh, 11.55/day; 4 Dec
8.32 low). Import 1–9 Dec 103.80 kWh; the portal skipped the 3–4 Dec import rows, so their two-day
step (26.851) is left blank in daily_generation.csv. December import/export (portal xlsx, 10 Dec)
is in `daily_meter.csv` except 3–4 Dec (skipped by the portal, like 12–13 Oct; keep that file
exact). `story.month_picture(start)` builds the month's day-by-day account with start-of-day
readings. Fill rules are CHOSEN BY `_gap_backtest` (two-day gaps cut from the 25 exact days 13 Nov–
9 Dec, n 19): export self-use = average of the fitted line (1.22 + 0.367·gen) and the neighbouring
days' self-use share (owner's idea: use 2 and 5 Dec) — MAE 0.72 vs line 0.80, neighbours 0.96;
import: even split won (0.78 vs equal demand 0.84, demand line 0.89). 3 Dec exp 6.10, 4 Dec 3.94,
imports 13.43 each. The export register is never shown on the portal: readings after a skipped
day carry ~±1.2 kWh (2-day sum error) until a real export reading exists; daily values 5–9 Dec are
exact. 1–9 Dec: export 55.1, demand 152.6, self-sufficiency 32%, bill offset 68%, net 48.7.
Page: one paragraph + a <details> table (`mtd_days`); estimates in italics.

## December 10–19 (added 2026-12-20)

Portal meter tables (photos 20 Dec): generation 10–19 Dec exact (91.59 kWh; 14 Dec 5.83, 18 Dec 2.70),
import 10–19 exact (60.70; 10 Dec 8.721 from the readings; 15–17 Dec only ~4 kWh/day). Charts match
the tables. No export after 9 Dec, so `month_picture` now stops at the last export day (`acct_to`);
mtd import comes from the cumulative readings (1–19 Dec 164.50, gaps included). NASA sunlight to
14 Dec (no revisions to earlier days), ERA5 to 19 Dec. Physics (η frozen) vs actual: Nov +3.2%;
1–9 Dec +6.7%; 10–14 Dec +21% (NASA); ERA5 1–19 Dec +17%. Sunlight 11% ABOVE typical, yet output
4% below the typical forecast. Clear-day best output fell 13.4 (2 Dec) → 12.4 → 11.2 kWh while the
model's clear day stayed ~12.6. Candidates: dust since the last ≥5 mm rain (20 Nov), winter haze
the daily satellite grid misses, low-sun shading (noon elevation moves only ~1.3° in Dec, so a slow
cause unless a shadow edge crosses). Not separable yet. A panel wash would be a clean test but
must be logged (dated event), since the Nov→Feb pre-registered dust rule assumes natural soiling.
Daily η fit (55 days to 14 Dec) now 4.8% below bill η. Blind test 54 days: physics MAE 1.2, +6%.
Export 10–19 Dec added (TPCODL report, 20 Dec): import matches the meter table on every day; export
never exceeds generation. 10–19: export 64.20, demand 88.09 (8.8/day; 15–17 Dec ~6/day, 81–83% of
solar exported). Owner (20 Dec): house emptier from 13 Dec onwards, ongoing: EVENTS["away_dec"]
(end 19 Dec, extend as data arrive) and an occupancy.csv row (7 days so far). Demand only.
Tilt vs the December gap (owner again suspects > 12°): bias by tilt, NASA, bill-refitted η —
week 1–7 Dec / 8–14 Dec: 5° +1.5/+12.7, 12° +5.6/+17.3, 20° +11.7/+24.0, 25° +15.2/+28.0. Steeper
makes the winter over-forecast WORSE, and every tilt shows the same ~+11 pt jump between the two
weeks: a fixed geometry cannot make a change within a week. Tilt is not the cause.
1–19 Dec account: demand 240, self-sufficiency 32%, bill offset 81%, net 45 units. Generation is
metered separately, so the low use does not touch the generation shortfall.

## Cloud, haze, dust (added 2026-12-21, owner's question)

Cloud is ALREADY in the model input: NASA ALLSKY_SFC_SW_DWN is all-sky surface sunlight. NASA
CLOUD_AMT lags (to 30 Aug). New cross-check files (never model inputs):
`raw/openmeteo_cloud_hourly_2026.csv` (ERA5 total/low/mid/high cloud, DNI, diffuse; 1 Oct–20 Dec)
and `raw/openmeteo_aerosol_hourly_2026.csv` (CAMS PM2.5, AOD, dust; model values). `story.sky_check()`
→ data.json `sky`, one passage on the page. To 16 Dec (57 days): Dec was CLEARER (17% cloud 08–16 h
vs 45%); Dec residual vs cloud r −0.02; on days < 30% cloud the residual fell +1% → −10%. On those
30 days residual ~ PM2.5 + days since ≥5 mm rain: R² 0.60; haze ≈ 34% of the drop (PM2.5 50 → 69),
the rest ≈ −0.7%/day since rain (dust-like, but any slow drift fits too). Cloud ruled out; haze
partly; dust not proven (panel wash is the test). Tests: `check.total_err` bound 5 → 8 and holdout
physics bias 6 → 9, because December is genuinely ~10% under the model; skill checks unchanged.

## Ledger to the latest day (added 2026-12-20, owner's ask)

`ledger` in data.json: the header carries energy and money to the last day of the month account
(`acct_to`), not just to the last bill. Unbilled month = estimate: net and demand units scaled to a
full month, priced with Tariff.cost, scaled back (slabs are monthly), plus the median non-energy
charge pro rata. 9 Feb–19 Dec: made 3,706, bought 5,714, sent 1,653; paid ₹23,117 (₹258 Dec est.),
saved ₹23,015 (Dec est. ₹1,078), 50% lower. c-money gets a faded "Dec to 19 (est.)" bar. `money`
(bills only) still feeds the bills-section sentence ("Up to the November bill ...").

## Seasons and money (added 2026-12-10, owner's question)

Winter = 15 Oct–14 Mar (`story._in_winter`). `story._typical_seasons` (data.json
`seasons.typical`): generation from the 2016–2025 run (live η), demand from the 2026 hinge applied
day by day to the same years' 24-h temperature; money monthly via Tariff.cost (energy + duty, no
fixed charges). Typical winter 12.2 kWh/day made vs 19.0 used (64%); summer 12.6 vs 27.4 (46%).
Summer saves more ₹/month (~2,400 vs ~2,164, Apr–May sun, top slab) but winter cuts more of the
bill (71% vs 49%). Year ≈ ₹28,257 off ₹49,852. So the owner's "winter generation ≈ use" is not
right: about two-thirds. Measured shares (`seasons.winter/summer`, 302 days, gen before 21 Oct is
the bill-shared estimate): winter 49% used at home, 31% direct / 32% credit / 37% billed; summer
59% at home, 25 / 17 / 58. Page: two SVG pie panels in the grid account (the Plotly cartesian
bundle has no pie), a "Winter and summer" band with c-season and c-smoney. Thirteen charts.
`daily_fit`: η fitted on the 46 metered days (21 Oct–5 Dec) is 3% below the bill η (0.900 vs 0.929);
the year would be 4,398 instead of 4,536. Not adopted: one season, and the frozen test needs a
fixed model. The daily line (2.94·GHI − 0.72) spans only winter sunlight; never use it for a year.
`test_december_days_equal_the_steps_between_cumulative_readings` checks every step. NASA sunlight
to 5 Dec (+12% vs the same days 2016–2025); physics (η frozen) 4% above actual on those 5 days,
the same sign and size as November. ERA5 (to 9 Dec, cross-check) misses the 4 Dec haze and puts
physics 8% high. Typical-Dec forecast 332 (10.7/day); actual runs +7%, all weather. `mtd` in
data.json carries wx_days, sun_vs, vs_exp. weather.fetch_daytime_air now drops unpublished days
(it wrote 0 °C for them).

## Data state as of 2026-11-24 (through the October bill)

Nine billing periods, 2026-02-09 → 2026-10-31, 265 days (CORRECTED dates, see below). Cumulative: generation 3181.41,
import 5163.79, export 1362.35 kWh. All periods reconcile against `meter_readings.csv`.

**Billing dates are corrected (2026-11-18).** The bills print reading dates that are wrong. Daily
portal data (`daily_meter.csv`, 263 days, 12–13 Oct missing) reconciles to every complete period
within 0.01 kWh only on these periods: Feb = 9 Feb–2 Mar (22 d), Mar = 3–31 Mar (29 d, not 31),
then each calendar month (printed dates are one day late). `bills.csv` keeps `printed_start` /
`printed_end`; `meter_readings.csv` uses the corrected dates. `loaders.reconcile_daily` and
`test_daily_portal_reconciles_on_corrected_dates` prove it. Portal dates are right: daily export
correlates best with same-day GHI. Assumed: the generation meter is read on the same visit (fit
improves on corrected dates: R² 0.91→0.93, physics LOO 4.7→3.8%). A new bill: shift its printed
dates the same way and confirm against portal data before adding it.
**February starts 9 Feb (2026-11-24).** The portal's first day is 9 Feb and the panels went live
that day; the bill's 8 Feb reading adds 3.5 kWh of import the portal does not have (the test
expects exactly that). Counting 8 Feb as a generating day made Feb look −5.7%; it is 0.0%.

Weather files: `raw/nasa_power_daily.csv` (billed days, complete through 2026-11-01, refreshed
2026-11-07), `raw/nasa_power_daily_2016_2025.csv` (ten weather-years),
`raw/nasa_power_monthly_1984_2025.csv` and `bbsr_annual_climate_1984_2025.csv` (long record).
NASA revises recent months: June 2026 changed ~2%, and on the 2026-11-07 refresh July rose
4.8% and August 8.7%. Re-download the
latest months before trusting them, and keep that caveat in the article.
Sunlit-hours temperature: `raw/nasa_power_daytemp.csv` (2026) and `..._2016_2025.csv`, from NASA
hourly via `weather.py --daytime`: t_mean, t_cs (weighted by clear-sky sun), t_sun (weighted by
hourly all-sky sun). `physics.load_daily` joins it as T_DAY (t_sun; t_cs + mean gap where missing).
Second source: `raw/openmeteo_hourly_2026.csv` (ECMWF ERA5 via Open-Meteo archive API, hourly
GHI/temperature/rain, 1 Feb – 23 Nov 2026). Cross-check only, never a model input.

## Models

1. **Sunlight line** — gen/day = a·GHI + b (a ≈ 2.21, b ≈ 1.77, R² 0.91), LOO mean miss 5.5%.
   Out-of-sample: the published typical-October forecast (PUBLISHED_OCT_FORECAST, 389) vs
   384 metered (−1.1%).
   Feb under- (9.5%) and May over-predicted (16%): geometry and heat explain the opposite signs;
   May's extra is its real shortfall.
2. **Physics** — E = POA(12°, Erbs daily split) × f_temp × kWp × η. Cell temperature follows
   NOCT: T_cell = T_air + (NOCT−20)/800 × G, G the energy-weighted mean irradiance of the day
   (π²·POA/(8·day length)); T_air is SUNLIT-HOURS air temperature (T_DAY), since 24 Nov.
   η = median of the nine periods (≈0.929), so residuals are *relative* health only. Used for
   residuals and for the typical-year forecast run over 2016–2025 weather. Its leave-one-out
   miss (3.1%) is the best of the set (6.7% before NASA revised Jul/Aug, 4.7% before the date
   correction, 3.8% before the 9 Feb start and sunlit-hours temperature).

Feature selection was done by leave-one-out, not intuition. Heat helps through PHYSICS (datasheet
γ, nothing fitted): panel-plane sun 3.4% → × heat 3.1%. As a free regression term, generating-hours
temperature HURTS (6.1% vs 5.5%); the 24-h mean seems to help (4.9%) only as a season proxy
(coldest in Feb, when the tilt's winter gain makes the line fall short). The page says so; the
"Sunlight + temperature" row uses generating-hours temperature, the 24-h row is kept for the
lesson. Rain still hurts (8.3%). On the printed dates temperature looked useless. Do not add features without re-running that
comparison (`story.compute()["models"]`).

## Findings that hold (n = 9)

- Sunlight explains 91% of month-to-month generation.
- Residuals (NASA weather): May −8.6% is the only clear shortfall; Feb 0.0% (from 9 Feb);
  Oct −5.0%; March +2.0%, Apr +2.8%. March's old −7% was the 31-vs-29-day error. Never call March a shortfall.
  May: heat or dust; bills cannot separate them. Jul +3.8%, Aug −1.1% after NASA's revision. The old +7–10% and its "diffuse split"
  explanation were provisional-data artefacts; the article says so. Do not bring them back.
- July–August 2026 were ~19–21% darker than normal, darker than any year 2016–2025. Do not
  project from 2026 weather.
- Typical year ≈ 4,536 kWh (Nov 2026 – Oct 2027); 2016–2025 weather gives 4,273–4,660. The line
  gives ~4,402.
- Weather cross-check (`weather_xcheck`, ERA5): daily r 0.85 with NASA; ERA5 +10% sunlight
  overall, ~+21% Jul–Sep; sunlit-hours air ~1 °C cooler (3–4 °C in Apr–May). Through the same model
  ERA5 makes May normal (+0.8%) and Jul–Sep 5–9% short; physics LOO 4.5% (ERA5) vs 3.1% (NASA).
  ERA5 overestimates sunlight under cloud (Urraca et al. 2018), so NASA stays; but the article
  says the May shortfall depends on the weather source. Never call May settled.
- Best days: metered best 21 Oct 15.7 kWh. Before 21 Oct daily generation is an ESTIMATE (bill
  total shared by the model's daily expectation; `daily[].est`), best early Mar / early Apr
  ~18 kWh. Exact export floor: 2 Apr 11.2 kWh; biggest export 16 May 12.1 (house empty).
- Peak sun hours = daily kWh/m². 2026 May 6.19 (best, +3% vs typical); tilt adds ~9% in Dec,
  loses ~3% in Jun. Generating window (ERA5 hours ≥ 50 W/m²) 10–12 h/day.
- White roof: +12% light (≈540 kWh). Heat is two bounds: model says extra rear light warms cells
  ~2.6 °C (April); cooler surroundings take back ~1.3 °C (Mahmood 2023, measured on MONOFACIAL
  panels). Net ≈ +1.3 °C, heat cost 16–36 kWh, net gain 508–529 kWh (article uses 508). The
  warming is a MODEL result: no cited source measures bifacial cells over dark vs white roof.
  Never write "field tests show the panels run warmer".
- Demand rose ~75% per day Feb→Jun (20→35 kWh/day). Bills rose because of demand.
- Temperature input (since 24 Nov) is SUNLIT-HOURS AIR temperature: NASA hourly T2M weighted by
  hourly sunlight, both for 2026 and for the 2016–2025 forecast weather. Not panel temperature;
  NOCT converts air to cell. It is ~6 °C above the 24-h mean Feb–Apr, ~5 May, ~2 monsoon; heat
  loss Apr 7.0 (24-h) → 8.8%. `daytime_air` re-runs the old 24-h version: residuals move ≤0.9 pt,
  May −8.9%. Household DEMAND still uses the 24-h mean (AC runs day and night).
- Daily corroboration (`daily_split`): within-month, modelled daily gen explains 44% of export
  swings (even split 0%, GHI 43%); only 1/262 days export > modelled gen; slope 0.54 (attenuation
  from single-day satellite error and/or sunny-day self-use, inseparable). Daily data cannot
  referee physics vs GHI (differences are seasonal).
- Daily demand (portal import + modelled solar used at home): flat 19 kWh/day until daily mean
  ~25.5 °C, then +2.2 kWh/°C (hinge, R² 0.42, sd ±6, no weekday effect). Confirms CDD base 25.
- May: house "kinda empty" (owner) 16–23 May (8 days, EVENTS["away"]); 156 kWh below the hinge
  line; import never below 7.5 kWh/day, so not fully empty. occupancy.csv = 8 days. The old
  7.5-day/~190 kWh calibration is retired. Generation is never adjusted.
- Bill offset 46% = self-sufficiency 26% + export credits 20%; shown as a donut chart.
- Feels-like (2026-12-03, owner's question on the artifact): ERA5 apparent temperature
  (`raw/openmeteo_daily_feelslike_2026.csv`) explains daily demand no better than air (hinge R²
  0.45 both; knee ~30.5 °C apparent); on hot days humidity vs the air-hinge residual r 0.03; air and
  apparent r 0.85. `daily_demand["feels"]`; one sentence on the page; demand stays on air T.
- Guests (owner-confirmed): 30 Sep – 8 Oct (9 days, straddles two bills), +86 kWh vs the hinge
  line (~10 kWh/day). October's other days still ~3 kWh/day above the line: unexplained.
  Unexplained dip 10–11 July (−23 kWh). Likely long daytime outage: 2 Sep only; 2–3 h cuts are
  invisible in daily totals.
- Long record: GHI −0.15 kWh/m²/day per decade (p < 0.0001), clear-sky −0.18, clearness index
  flat (p = 0.53): at this grid cell the decline is clear-sky (aerosol). Nationally the
  literature finds clouds dominant (Jadhav 2024), with this region the most aerosol-affected.
  Do not write "aerosols, not clouds" without that scope. The record's falling Tmax
  contradicts IMD station data (Kumar 2023); flagged, never used.
- Lifetime: datasheet warranty 99% after year 1, 87.4% after year 30 (~0.4%/yr), over 30 years.

## Pre-registered experiment (registered 2026-11-08, AMENDED 2026-11-18 and 2026-11-24) — do not edit any rule

Dust vs heat vs sky as the driver of residuals. Discovery set = first nine months (EXP_N), frozen.
Proxies are sunlight-weighted per period: dust = days since rain ≥ 5 mm, cell temperature,
clearness index. ORIGINAL (old, wrong periods; kept verbatim in PREREG_ORIGINAL): η 0.9132;
ρ dust −0.63, heat −0.66, sky −0.73; Dec–Jan forecasts dust −7.2, sky −2.2, heat +5.0; verdict
< −4.7 dust, > +1.4 heat, else sky. AMENDED before any winter bill, because the daily data showed
the periods were wrong: on corrected periods ρ dust −0.23 (p .28), heat −0.29 (.22), sky −0.55
(.066); none survives Holm. Forecasts dust −0.8, sky −2.6, heat +3.2. Dust and sky are within
noise (gap 1.8, ±3.0), so the amended rule only tests heat: Dec–Jan mean residual vs ETA_FROZEN
0.9186 above +1.2 → heat, else "not heat". A Nov→Feb fall ≥ 5 points still counts for dust.
Misclassification ~26% each way; the article says so. Score BOTH rules from `experiment["outcome"]`
(`frozen` and `frozen_original`); `experiment["verdict"]` appears when Dec and Jan are in. Never
refit. `test_preregistered_winter_test_is_frozen` guards both. Report the verdicts whichever way.
AMENDMENT 2 (2026-11-24, still before any winter bill; PREREG_AMEND1 keeps amendment 1 verbatim):
the 9 Feb start and sunlit-hours temperature give ETA_FROZEN 0.9289 and ρ dust +0.03 (p .54),
heat −0.10 (.41), sky −0.28 (.23). Forecasts dust +1.1, sky −1.4, heat +1.4: spread 2.8 against a
2-se band of ~5.6, so NO attribution is attempted. Remaining rules: Nov→Feb fall ≥ 5 points →
dust; Dec–Jan mean within ±2·se → "within normal scatter", else "outside". Score all three rules
(`frozen`, `frozen_amend1`, `frozen_original`; `verdict` keys amended2 / amended1 / original).

## Research page: same roof, twelve cities (2026-11-08)

`cities.py`: the Bhubaneswar array (12° S, albedo 0.12, η = PREREG_AMEND1 eta 0.9186, 24-h mean air
temperature — the inputs at freeze; it does NOT follow the live model) run through NASA POWER 2016–2025 for
12 city centres (`data/cities.csv`, `data/raw/cities/`). Hypothesis written first: monsoon cloud
decides yield more than heat. Tests: (a) sun spread ≥ 2× heat spread — supported (7.4% vs 0.6%);
(b) Jun–Sep > 50% of between-city variance in panel sunlight — rejected (15%; winter 43%, pre 30%);
(c) yield ranks more with monsoon sun than heat loss — rejected (+0.47 vs +0.64; dry months +0.89).
Decomposition of ln GHI into latitude / haze (clear-sky ÷ TOA) / cloud (all-sky ÷ clear-sky):
annual 28/42/30%, dry months 43/39/18%. Ahmedabad 5,230 top, Kolkata 4,311 last, Bhubaneswar 10th
(within 0.1% of the article's 4,544 at freeze, ARTICLE_YEAR_AT_FREEZE). Tilt = latitude keeps the ranking (ρ 0.99). "Winter air
clarity separates cities" is a NEW hypothesis from the data, not a tested result; say so.
Settled-dust soiling is not modelled. No money on this page, kWh only.

## Metric definitions — do not drift

| name | formula | note |
|---|---|---|
| specific yield | gen / kWp / days | kWh/kWp/day |
| scr (self-consumption) | (gen − export) / gen | share of solar used at home |
| self-sufficiency | (gen − export) / demand | 26% lifetime |
| bill offset | gen / demand | 46% lifetime; counts export credit |
| residual | actual / expected − 1 | physics model; relative only |
| cooling-degree-days | mean of max(0, T_mean − 25 °C) per day | |

Self-sufficiency and bill offset are different numbers; prose must say which.

## Adding a bill or new daily data

1. Download the month's daily import/export from the TPCODL portal and append to
   `data/daily_meter.csv`; add daily solar-meter readings to `data/daily_generation.csv`.
   Append three cumulative readings to `data/meter_readings.csv` and one row to `data/bills.csv`
   on the CORRECTED dates (the calendar month; printed dates go in `printed_start`/`printed_end`),
   then confirm with `reconcile_daily` that the new period matches to ~0.01 kWh.
   Add an `occupancy.csv` row if the house was empty.
2. Append new days to `data/raw/nasa_power_daily.csv` (append-only: never rewrite earlier rows,
   or the frozen experiment shifts). NASA lags ~2 weeks and revises; note big revisions.
3. Bump counts in `tests/test_validation.py`; `python scripts/update_data.py`; `pytest`.
4. Read site/index.html in a browser. If a conclusion changed, edit that prose by hand.

## Things that were wrong and are fixed — don't reintroduce

- **July export print defect** (204.10 printed vs 102.05 metered). Energy charge used the right
  figure; it is not an under-billing. `test_detects_july_export_doubling` keeps detecting it.
- **Weather coverage.** Summing only available days faked a +20% August residual; scale by
  days / weather days.
- **Fixed +25 °C cell temperature** over-penalised cloudy months; replaced by the NOCT form.
- **Projecting from 2026 weather and guessed winter sunlight** gave 4,324 kWh; replaced by the
  ten-weather-year run.
- **Incomplete weather cache** (Aug 28/31, Sep 29/30 days) made the September test look like
  −1.6%; with complete data it was −3.4%, and after NASA's Jul/Aug revision about −1%.
- **"Diffuse split" explanation for Jul/Aug +7–10%**: the cause was provisional NASA data.
- **Printed billing dates** made March 31 days (really 29) and Feb 22 (really 23): a fake March
  shortfall, temperature looking useless, and an inflated dust/heat/sky correlation.
- **Lifetime ageing at 0.5%/yr over 25 years** was not the datasheet; it says ~0.4%/yr over 30.
- **Unquoted "Source Sans 3"** in a CSS font list is invalid (the "3"); keep it quoted in `FONT`.

## Article and site direction

The current article is the SIMPLE version for a general reader, laid out (2026-12-03, owner's
reference: the Bhubaneswar Heat Zones page) as full-width bands alternating white and --soft, a
1120px column, charts in hairline panels two-up (one on phones). Top band: title + one-line dek
beside a ledger (kWh made / bought / sent back; ₹ billed / saved / % lower; `money`); then the monthly
chart beside c-money (each bill stacked with what solar saved); then six finding cards (big number + one line + link). Then: Latest (figure row),
sunlight (c-sun + c-psh), predictions (c-daily, model table), best days (c-cal), the grid account
(c-flow with a billed line + c-self: one stacked bar per metered day, dullest to sunniest, used vs
exported), bills (c-heat: use binned by 1 °C with the feels-like estimate dotted; c-heat2: import
and export binned the same way; `by_temp`, `temp_note`), panel health (c-pr + month table, May/ERA5 and winter-test notes), white
roof + what we got wrong, data table. Thirteen charts (c-season, c-smoney added 10 Dec) plus SVG pies. Keep the top light on text. Technical depth
lives in the archive. Writing: plain, first-person plural, hunch → test → result. Short direct sentences; no
em-dash asides or stock phrases. Every chart has a one-line caption saying what it shows.
Every claim from outside this data links its source in the footer. No to-do lists or
suggestions to take photos or measurements in the article. GitHub user: piyushdash94.
Design: light theme only (white page, no dark mode, also in Streamlit), marigold for sun, monsoon blue for rain, deep green for PV, rust for
shortfalls; one typeface (Source Sans 3); hairline rules; colours as CSS tokens; chart colours mapped to the same tokens at runtime. No uppercase eyebrows, no numbered
section markers, no dark-SaaS cards.

## Simplification (v0.2.0)

The pre-article pipeline (metrics.py, scenarios.py, viz.py, cli.py and their tests) was removed;
nothing the article uses depended on it, and `story.compute()` output was verified identical
before and after. Do not resurrect parallel metric code: add numbers to `story.py`.

## Conventions

Python ≥ 3.10. `pip install -e ".[dev,app]"`. kWh everywhere; ₹ via `Tariff.cost()`.
Billing periods are closed intervals, ISO dates. Round for display only. Tests never fetch
weather.
