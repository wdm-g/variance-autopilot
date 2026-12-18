# variance-autopilot

An automated month-end variance review: from raw transaction lines to a commented P&L pack.

It reads the general ledger lines, budget, forecast, FX rates, headcount and bookings, then produces in one run (about 3 seconds for 130,000 lines):

| Output | For whom | What it holds |
|---|---|---|
| HTML dashboard | Leadership | Proforma P&L, revenue bridge, material variances, KPIs |
| PowerPoint deck | Monthly business review | Proforma P&L slides, bridge, KPIs, one slide per key variance with its transactions and an owner comment box |
| Excel workbooks | Finance and budget owners | Summary workbook, plus one workbook per budget owner with their lines |
| Email drafts (.eml) | Budget owners | One draft per owner with a material variance, the questions to answer and their workbook attached. Drafts only: nothing is sent. |

All data is **synthetic** (`varpilot/generate.py`, fixed seed). The company is a fictional life-science tools business of about 185 FTE with entities in Switzerland (CHF), France (EUR) and the US (USD), reporting in USD.

![Dashboard](docs/dashboard.png)

## Quick start

```bash
pip install -r requirements.txt
python -m varpilot.generate          # writes ~130k lines to data/
python -m varpilot.run               # writes the review for the last closed month to output/
python -m varpilot.run --month 9     # or any other month
python -m varpilot.run --no-rd-capitalisation   # US GAAP: expense all R&D
python -m pytest -q
```

## What the review measures

**Proforma P&L** (Revenue, COGS, Gross margin, R&D, S&M, G&A, Operating result)

- Month vs same month last year, and vs prior month
- Quarter to date vs the same months of the prior quarter
- Year to date vs last year, budget and forecast (USD and %)

**Revenue bridge**, YTD budget to actual, split into volume, mix, price and FX. Prices are compared at the budget rate so FX is isolated; the four effects add up exactly to the total gap (tested).

**Material variances** by department and account. A variance is material when it passes both thresholds, USD 25,000 **and** 10% (set in `config.py`). For each one, the review shows the monthly trend against budget and last year, the vendors that moved most against last year (with vendors new this year flagged), and the largest lines.

**R&D capitalisation.** Development costs that meet the criteria (IFRS IAS 38, Swiss GAAP FER 10) are capitalised from project staff costs and amortised straight-line over 36 months; the P&L shows R&D net of both, and the review shows the bridge from gross spend to the P&L line. Under US GAAP (ASC 730), R&D is expensed as incurred: run with `--no-rd-capitalisation`. Rates per project and the amortisation period are in `config.py`.

**KPIs**, month and YTD average, this year vs last year:

- FTE total and by function
- R&D, S&M and G&A as % of revenue
- Revenue per FTE and per sales FTE
- Bookings per sales FTE and per USD of sales travel and entertainment
- Capitalised R&D per R&D FTE, R&D expense by project
- Software licenses per FTE, facilities per FTE

## Conventions

- Variance = actual minus comparator. Green is favourable: higher revenue, lower cost.
- FX: actuals at the actual monthly rate, budget at the budget rate. The forecast is an 8+4: actuals to August at actual rates, then forecast at budget rates.
- Costs are positive numbers; the operating result is revenue minus costs.
- Data quality: if a line has no FX rate, the run stops and lists the missing currency and months, instead of silently dropping lines from the totals.
- Simplification: only capitalisations inside the data window (from January last year) are amortised, so last year's amortisation is understated.

## What the planted data contains

The generator hides four overspends so the review has something to find. The test suite checks that all four are flagged:

| Department | Account | Story |
|---|---|---|
| Platform R&D | Consultants | Run-rate steps up from June (+90%) |
| Sales US | Travel & Entertainment | +50% from September |
| IT | Software licenses | +30% from April |
| Lab Operations | Lab materials | One-off spike in November (+45%) |

On revenue: licenses sell more than budget, service projects fewer, and kits carry a 7% discount, which shows as positive volume, negative mix and negative price in the bridge.

![Variance slide](docs/variance_slide.png)

## Layout

```
varpilot/
  config.py     entities, departments, owners, accounts, products, thresholds
  generate.py   synthetic ledger, budget, forecast, FX, FTE, bookings
  engine.py     FX conversion and checks, R&D capitalisation, P&L, comparisons, bridge, materiality, drill-down, KPIs
  charts.py     waterfall, KPI trends, monthly trends (matplotlib)
  outputs.py    Excel, email drafts, HTML dashboard, PowerPoint deck
  run.py        command line entry point
tests/          18 checks: subtotals, YTD = sum of months, bridge adds up, ties to the P&L, materiality rules,
                R&D net of capitalisation, straight-line amortisation, US GAAP mode, missing FX stops the run, outputs
```

## Using it on real data

Replace the CSVs in `data/` with extracts that have the same columns (see `generate.py` for each file's layout), and update departments, owners and accounts in `config.py`. In practice the extract comes from the ERP or the data warehouse; the review logic does not change.

## Why

In my FP&A work, a similar automation on 800,000 lines cut the monthly budget-vs-actual review by about 16 hours a week and sent each budget owner their own variances to comment on. This repository rebuilds the idea from scratch on synthetic data, since the original code and data are confidential.

## License

MIT
