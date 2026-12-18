"""Synthetic data: transactions (last year and this year), budget, forecast, FTE, bookings, FX.

Run: python -m varpilot.generate --rows 200000
A fixed seed makes every run identical. Output: data/*.parquet is avoided on purpose;
everything is written as CSV so it opens in Excel.
"""
import argparse
from pathlib import Path

import numpy as np
import pandas as pd

from .config import (ACCOUNTS, CLOSE_MONTH, DEPARTMENTS, ENTITIES, FISCAL_YEAR, FORECAST_MONTH,
                     PRODUCTS, RD_DEPARTMENTS, RD_PROJECTS, SALES_DEPARTMENTS)

LY = FISCAL_YEAR - 1
VENDORS = ["Alpine Supplies", "Lemanic IT", "Nordic Reagents", "Atlas Travel", "Cloudly",
           "BrightAds", "Vaud Facilities", "Helix Consulting", "Datastream", "Office Plus",
           "Quantum Labs", "Swiss Rail", "Metro Cabs", "Prime Events", "Codeworks"]

# Monthly base spend per department and account, in local currency (this year, before noise).
BASE = {
    "Lab Operations": {"Salaries": 210_000, "Social charges": 34_000, "Lab materials": 380_000,
                       "Depreciation": 60_000, "Facilities & Rent": 45_000, "Other": 8_000},
    "Platform R&D": {"Salaries": 420_000, "Social charges": 68_000, "Consultants": 60_000,
                     "Software licenses": 30_000, "Lab materials": 45_000, "Travel & Entertainment": 9_000},
    "Bioinformatics": {"Salaries": 250_000, "Social charges": 105_000, "Software licenses": 40_000,
                       "Consultants": 25_000, "Travel & Entertainment": 6_000},
    "Sales EMEA": {"Salaries": 190_000, "Social charges": 80_000, "Travel & Entertainment": 38_000,
                   "Consultants": 10_000, "Other": 5_000},
    "Sales US": {"Salaries": 260_000, "Social charges": 30_000, "Travel & Entertainment": 52_000,
                 "Software licenses": 12_000, "Other": 6_000},
    "Marketing": {"Salaries": 110_000, "Social charges": 18_000, "Marketing programs": 140_000,
                  "Travel & Entertainment": 12_000},
    "Finance": {"Salaries": 130_000, "Social charges": 21_000, "Consultants": 45_000, "Software licenses": 15_000},
    "People & Facilities": {"Salaries": 90_000, "Social charges": 15_000, "Facilities & Rent": 160_000,
                            "Other": 20_000},
    "IT": {"Salaries": 120_000, "Social charges": 14_000, "Software licenses": 95_000, "Depreciation": 25_000},
}
FTE_START = {"Lab Operations": 22, "Platform R&D": 38, "Bioinformatics": 24, "Sales EMEA": 15,
             "Sales US": 16, "Marketing": 9, "Finance": 11, "People & Facilities": 7, "IT": 9}
BUDGET_FX = {"CHF": 1.12, "EUR": 1.08, "USD": 1.0}   # USD per 1 unit of local currency


def fx_rates(rng) -> pd.DataFrame:
    rows = []
    for year in (LY, FISCAL_YEAR):
        for m in range(1, 13):
            for ccy, b in BUDGET_FX.items():
                drift = 0 if ccy == "USD" else (0.004 * (m - 6) + (0.02 if year == FISCAL_YEAR else -0.01))
                rows.append({"year": year, "month": m, "currency": ccy,
                             "actual_rate": round(b * (1 + drift + (0 if ccy == "USD" else rng.normal(0, 0.005))), 4),
                             "budget_rate": b})
    return pd.DataFrame(rows)


def fte_plan(rng) -> pd.DataFrame:
    rows = []
    for dept, start in FTE_START.items():
        for year in (LY, FISCAL_YEAR):
            for m in range(1, 13):
                t = (year - LY) * 12 + m
                budget = start * (1 + 0.012 * t)
                actual = budget * (1 - 0.04 + rng.normal(0, 0.01)) if year == FISCAL_YEAR else start * (1 + 0.008 * t)
                rows.append({"year": year, "month": m, "department": dept,
                             "fte_actual": round(actual, 1) if (year == LY or m <= CLOSE_MONTH) else np.nan,
                             "fte_budget": round(budget, 1) if year == FISCAL_YEAR else np.nan})
    return pd.DataFrame(rows)


def expense_amount(dept, account, year, m, rng, kind):
    """Monthly amount for one department/account. kind: actual, budget or forecast."""
    base = BASE[dept][account] * (0.88 if year == LY else 1.0) * (1 + 0.01 * m)
    if account == "Marketing programs":
        base *= 1.6 if m in (3, 9, 10) else 0.8        # events season
    if account == "Travel & Entertainment":
        base *= 0.6 if m in (7, 8, 12) else 1.1        # summer and year-end
    if kind == "budget":
        return base
    if kind == "forecast":
        return base * 1.03
    shock = 1.0
    # A few deliberate stories for the review to find.
    if year == FISCAL_YEAR and dept == "Platform R&D" and account == "Consultants" and m >= 6:
        shock = 1.9                                   # consultants replacing open roles
    if year == FISCAL_YEAR and dept == "Sales US" and account == "Travel & Entertainment" and m >= 9:
        shock = 1.5                                   # conference season overspend
    if year == FISCAL_YEAR and dept == "IT" and account == "Software licenses" and m >= 4:
        shock = 1.3                                   # new tool rolled out company-wide
    if year == FISCAL_YEAR and dept == "Lab Operations" and account == "Lab materials" and m == CLOSE_MONTH:
        shock = 1.45                                  # one-off reagent write-off in the close month
    return base * shock * (1 + rng.normal(0, 0.04))


def expenses(rng, target_rows: int):
    """Expense transactions for last year (12 months) and this year (to CLOSE_MONTH)."""
    cells = [(d, a) for d in BASE for a in BASE[d]]
    months = 12 + CLOSE_MONTH
    lines_per_cell = max(1, target_rows // (len(cells) * months))
    out, budget_rows, fc_rows = [], [], []
    for dept, account in cells:
        entity, function, *_ = DEPARTMENTS[dept]
        ccy = ENTITIES[entity]
        for year in (LY, FISCAL_YEAR):
            for m in range(1, 13):
                total = expense_amount(dept, account, year, m, rng, "actual")
                if year == FISCAL_YEAR:
                    budget_rows.append((year, m, entity, dept, function, account, ccy,
                                        expense_amount(dept, account, year, m, rng, "budget")))
                    # Forecast "8+4": actuals to FORECAST_MONTH, then the forecast view.
                    fc = total if m <= FORECAST_MONTH else expense_amount(dept, account, year, m, rng, "forecast")
                    fc_rows.append((year, m, entity, dept, function, account, ccy, fc))
                if year == FISCAL_YEAR and m > CLOSE_MONTH:
                    continue
                n = lines_per_cell if account not in ("Salaries", "Social charges", "Depreciation") else max(1, lines_per_cell // 4)
                weights = rng.dirichlet(np.ones(n) * 0.7)
                vendors = rng.choice(VENDORS, n)
                days = rng.integers(1, 28, n)
                projects = (rng.choice(RD_PROJECTS, n) if dept in RD_DEPARTMENTS else np.array([""] * n))
                for w, v, d, p in zip(weights, vendors, days, projects):
                    out.append((f"{year}-{m:02d}-{d:02d}", year, m, entity, dept, function, account, ccy,
                                round(total * w, 2), "Payroll" if account in ("Salaries", "Social charges") else v, p))
    cols = ["date", "year", "month", "entity", "department", "function", "account", "currency", "amount_lc",
            "vendor", "project"]
    tx = pd.DataFrame(out, columns=cols)
    bcols = ["year", "month", "entity", "department", "function", "account", "currency", "amount_lc"]
    return tx, pd.DataFrame(budget_rows, columns=bcols), pd.DataFrame(fc_rows, columns=bcols)


def revenue(rng):
    """Invoice lines: product, quantity, unit price in local currency. Plus budget by product."""
    rows, budget = [], []
    split = {"CH01": 0.3, "FR01": 0.3, "US01": 0.4}
    base_qty = {"Assay kit": 900, "Analysis license": 260, "Service project": 32, "Support": 700}
    for year in (LY, FISCAL_YEAR):
        for m in range(1, 13):
            for entity, share in split.items():
                ccy = ENTITIES[entity]
                for product, usd_price in PRODUCTS.items():
                    lc_budget_price = usd_price / BUDGET_FX[ccy]
                    qty_b = base_qty[product] * share * (1 + 0.015 * m) * (0.85 if year == LY else 1)
                    if year == FISCAL_YEAR:
                        budget.append((year, m, entity, product, ccy, qty_b, lc_budget_price))
                    if year == FISCAL_YEAR and m > CLOSE_MONTH:
                        continue
                    # Actual: licenses sell better, service projects slip, kits discounted.
                    qty = qty_b * {"Assay kit": 1.05, "Analysis license": 1.15, "Service project": 0.75,
                                   "Support": 1.0}[product] * (1 + rng.normal(0, 0.05))
                    price = lc_budget_price * {"Assay kit": 0.93, "Analysis license": 1.02,
                                               "Service project": 1.0, "Support": 1.0}[product]
                    if year == LY:
                        price *= 0.97
                    n_inv = max(1, int(qty // {"Assay kit": 20, "Analysis license": 5,
                                               "Service project": 1, "Support": 25}[product]))
                    q_split = rng.dirichlet(np.ones(n_inv)) * qty
                    for q in q_split:
                        rows.append((f"{year}-{m:02d}-{rng.integers(1, 28):02d}", year, m, entity, product, ccy,
                                     round(q, 2), round(price, 2), round(q * price, 2),
                                     f"Customer {rng.integers(1, 120):03d}"))
    inv = pd.DataFrame(rows, columns=["date", "year", "month", "entity", "product", "currency", "quantity",
                                      "unit_price_lc", "amount_lc", "customer"])
    bud = pd.DataFrame(budget, columns=["year", "month", "entity", "product", "currency", "quantity",
                                        "unit_price_lc"])
    bud["amount_lc"] = bud["quantity"] * bud["unit_price_lc"]
    return inv, bud


def bookings(rng):
    rows = []
    for year in (LY, FISCAL_YEAR):
        for m in range(1, 13):
            for dept, share in (("Sales EMEA", 0.45), ("Sales US", 0.55)):
                b = 2_600_000 * share * (1 + 0.02 * m) * (0.85 if year == LY else 1)
                actual = b * (1 + rng.normal(0.02, 0.08)) if (year == LY or m <= CLOSE_MONTH) else np.nan
                rows.append({"year": year, "month": m, "department": dept, "bookings_usd": actual,
                             "bookings_budget_usd": b if year == FISCAL_YEAR else np.nan})
    return pd.DataFrame(rows)


def rd_capitalisation(rng):
    """Share of R&D salaries capitalised, by project and month (USD)."""
    rows = []
    for year in (LY, FISCAL_YEAR):
        for m in range(1, 13 if year == LY else CLOSE_MONTH + 1):
            for p in RD_PROJECTS:
                rows.append({"year": year, "month": m, "project": p,
                             "capitalised_usd": round(max(0, rng.normal(38_000, 9_000)) * (0.8 if year == LY else 1), 2)})
    return pd.DataFrame(rows)


def main(rows: int = 200_000, out: str = "data"):
    rng = np.random.default_rng(7)
    path = Path(out)
    path.mkdir(exist_ok=True)
    tx, bud, fc = expenses(rng, rows)
    inv, rev_bud = revenue(rng)
    tables = {"expense_transactions": tx, "expense_budget": bud, "expense_forecast": fc,
              "revenue_transactions": inv, "revenue_budget": rev_bud, "fx_rates": fx_rates(rng),
              "fte": fte_plan(rng), "bookings": bookings(rng), "rd_capitalisation": rd_capitalisation(rng)}
    for name, df in tables.items():
        df.to_csv(path / f"{name}.csv", index=False)
    print(f"{len(tx) + len(inv):,} transaction lines written to {path}/")


if __name__ == "__main__":
    ap = argparse.ArgumentParser()
    ap.add_argument("--rows", type=int, default=200_000, help="approximate number of expense lines")
    ap.add_argument("--out", default="data")
    a = ap.parse_args()
    main(a.rows, a.out)
