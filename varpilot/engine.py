"""The review engine: loads the data, converts to USD and computes every measure.

Conventions
- All amounts are reported in USD.
- Actuals use the actual monthly FX rate; budget uses the budget rate;
  forecast uses the actual rate for months already closed and the budget rate after.
- Costs are positive numbers. Variance = actual - comparator.
  For revenue a positive variance is favourable; for costs it is unfavourable.
"""
from dataclasses import dataclass
from pathlib import Path

import numpy as np
import pandas as pd

from .config import (CLOSE_MONTH, DEPARTMENTS, FISCAL_YEAR, FORECAST_MONTH, MATERIALITY_ABS,
                     MATERIALITY_PCT, RD_AMORTISATION_MONTHS, RD_CAP_ACCOUNTS, RD_CAP_RATE,
                     RD_CAP_RATE_BUDGET, RD_CAPITALISATION, RD_DEPARTMENTS, SALES_DEPARTMENTS)

LY = FISCAL_YEAR - 1
PNL_LINES = ["Revenue", "COGS", "Gross margin", "R&D", "S&M", "G&A", "Total OPEX", "Operating result"]
COST_LINES = {"COGS", "R&D", "S&M", "G&A", "Total OPEX"}
CAPITALISED, AMORTISATION = "R&D capitalised", "R&D amortisation"


@dataclass
class Data:
    tx: pd.DataFrame          # expense transactions, with amount_usd
    budget: pd.DataFrame      # expense budget, with amount_usd
    forecast: pd.DataFrame    # expense forecast, with amount_usd
    inv: pd.DataFrame         # revenue lines, with amount_usd
    rev_budget: pd.DataFrame  # revenue budget, with amount_usd
    fte: pd.DataFrame
    bookings: pd.DataFrame
    cap: pd.DataFrame         # actual R&D capitalisation and amortisation by month, department, project
    fx: pd.DataFrame


def _to_usd(df: pd.DataFrame, fx: pd.DataFrame, rate: str) -> pd.DataFrame:
    """Convert amount_lc to USD. Stops if any line has no rate, instead of dropping it silently."""
    df = df.merge(fx[["year", "month", "currency", rate]], on=["year", "month", "currency"], how="left")
    missing = df[df[rate].isna()]
    if not missing.empty:
        keys = missing[["year", "month", "currency"]].drop_duplicates().sort_values(["year", "month", "currency"])
        listed = ", ".join(f"{r.currency} {r.year}-{r.month:02d}" for r in keys.itertuples())
        raise ValueError(f"No {rate} for {len(missing):,} lines ({missing['amount_lc'].sum():,.0f} in local "
                         f"currency): {listed}. Add the rates to fx_rates.csv.")
    df["amount_usd"] = df["amount_lc"] * df[rate]
    return df.drop(columns=rate)


def _capitalised(exp: pd.DataFrame, by_project: bool) -> pd.DataFrame:
    """Staff cost booked to development projects x capitalisation rate, by month and department
    (and project for actuals, which carry timesheet detail)."""
    keys = ["department", "project"] if by_project else ["department"]
    staff = exp[exp["department"].isin(RD_DEPARTMENTS) & exp["account"].isin(RD_CAP_ACCOUNTS)].copy()
    staff["rate"] = staff["project"].map(RD_CAP_RATE).fillna(0.0) if by_project else RD_CAP_RATE_BUDGET
    staff["capitalised_usd"] = staff["amount_usd"] * staff["rate"]
    return staff.groupby(["year", "month"] + keys)["capitalised_usd"].sum().reset_index()


def _amortise(c: pd.DataFrame, keys: list) -> pd.DataFrame:
    """Straight-line amortisation over RD_AMORTISATION_MONTHS, from the month after capitalisation.
    Simplification: only capitalisations inside the data window are amortised."""
    c = c.assign(t=c["year"] * 12 + c["month"] - 1)
    months = range(c["t"].min(), c["t"].max() + 1)
    out = []
    for key, g in c.groupby(keys):
        series = g.groupby("t")["capitalised_usd"].sum()
        for t in months:
            prior = series[(series.index < t) & (series.index >= t - RD_AMORTISATION_MONTHS)].sum()
            row = dict(zip(keys, key if isinstance(key, tuple) else (key,)))
            row.update(year=t // 12, month=t % 12 + 1, capitalised_usd=series.get(t, 0.0),
                       amortisation_usd=prior / RD_AMORTISATION_MONTHS)
            out.append(row)
    return pd.DataFrame(out)


def _with_capitalisation(exp: pd.DataFrame, cap: pd.DataFrame) -> pd.DataFrame:
    """Add capitalisation (negative) and amortisation (positive) as R&D lines, so every
    report (P&L, department variances, owner workbooks) is net of capitalisation."""
    if cap.empty:
        return exp
    rows = []
    for account, col, sign in ((CAPITALISED, "capitalised_usd", -1), (AMORTISATION, "amortisation_usd", 1)):
        r = cap.copy()
        r["account"], r["amount_usd"] = account, sign * r[col]
        rows.append(r.drop(columns=["capitalised_usd", "amortisation_usd"]))
    add = pd.concat(rows, ignore_index=True)
    add = add[add["amount_usd"] != 0]
    add["entity"] = add["department"].map(lambda x: DEPARTMENTS[x][0])
    add["function"] = "R&D"
    add["vendor"] = "Capitalisation (IAS 38)"
    if "date" in exp:
        add["date"] = add["year"].astype(str) + "-" + add["month"].map("{:02d}".format) + "-28"
    return pd.concat([exp, add], ignore_index=True)


def load(folder: str = "data", rd_capitalisation: bool = RD_CAPITALISATION) -> Data:
    p = Path(folder)
    r = lambda n: pd.read_csv(p / f"{n}.csv", low_memory=False)
    fx = r("fx_rates")
    tx = _to_usd(r("expense_transactions"), fx, "actual_rate")
    budget = _to_usd(r("expense_budget"), fx, "budget_rate")
    fc = r("expense_forecast")
    forecast = pd.concat([_to_usd(fc[fc["month"] <= FORECAST_MONTH], fx, "actual_rate"),
                          _to_usd(fc[fc["month"] > FORECAST_MONTH], fx, "budget_rate")], ignore_index=True)
    cap = pd.DataFrame(columns=["year", "month", "department", "project", "capitalised_usd", "amortisation_usd"])
    if rd_capitalisation:
        actual_cap = _capitalised(tx, by_project=True)
        cap = _amortise(actual_cap, ["department", "project"])
        # Budget and forecast: planned rate this year, plus amortisation of last year's actual asset.
        # Budget: planned rate this year, plus amortisation of last year's actual asset.
        # Forecast (8+4): actual capitalisation for closed months, planned rate after.
        by_dept = actual_cap.groupby(["year", "month", "department"])["capitalised_usd"].sum().reset_index()
        def planned(df, actual_until=0):
            known = by_dept[(by_dept["year"] == LY) |
                            ((by_dept["year"] == FISCAL_YEAR) & (by_dept["month"] <= actual_until))]
            plan = _capitalised(df[(df["year"] == FISCAL_YEAR) & (df["month"] > actual_until)], by_project=False)
            c = _amortise(pd.concat([known, plan], ignore_index=True), ["department"])
            return c[c["year"] == FISCAL_YEAR]
        tx = _with_capitalisation(tx, cap)
        budget = _with_capitalisation(budget, planned(budget))
        forecast = _with_capitalisation(forecast, planned(forecast, actual_until=FORECAST_MONTH))
    return Data(tx=tx, budget=budget, forecast=forecast,
                inv=_to_usd(r("revenue_transactions"), fx, "actual_rate"),
                rev_budget=_to_usd(r("revenue_budget"), fx, "budget_rate"),
                fte=r("fte"), bookings=r("bookings"), cap=cap, fx=fx)


# ---------------------------------------------------------------- P&L
def _pnl_from(expenses: pd.DataFrame, revenue: pd.DataFrame) -> pd.DataFrame:
    """Monthly P&L (rows: year, month; columns: P&L lines) from expense and revenue tables."""
    exp = expenses.pivot_table(index=["year", "month"], columns="function", values="amount_usd",
                               aggfunc="sum", fill_value=0)
    rev = revenue.groupby(["year", "month"])["amount_usd"].sum().rename("Revenue")
    p = exp.join(rev, how="outer").fillna(0)
    for col in ["COGS", "R&D", "S&M", "G&A"]:
        if col not in p:
            p[col] = 0.0
    p["Gross margin"] = p["Revenue"] - p["COGS"]
    p["Total OPEX"] = p["R&D"] + p["S&M"] + p["G&A"]
    p["Operating result"] = p["Gross margin"] - p["Total OPEX"]
    return p[PNL_LINES]


def monthly_pnl(d: Data) -> dict:
    """Actual (both years), budget and forecast P&L by month."""
    rev_fc = pd.concat([d.inv[(d.inv["year"] == FISCAL_YEAR) & (d.inv["month"] <= FORECAST_MONTH)],
                        d.rev_budget[d.rev_budget["month"] > FORECAST_MONTH]])
    return {"actual": _pnl_from(d.tx, d.inv), "budget": _pnl_from(d.budget, d.rev_budget),
            "forecast": _pnl_from(d.forecast, rev_fc)}


def _sum(p: pd.DataFrame, year: int, months) -> pd.Series:
    idx = [(year, m) for m in months if (year, m) in p.index]
    return p.loc[idx].sum() if idx else pd.Series(0.0, index=PNL_LINES)


def _var(a: pd.Series, b: pd.Series, name: str) -> pd.DataFrame:
    out = pd.DataFrame({f"{name}": b, f"Var vs {name}": a - b})
    out[f"Var % vs {name}"] = np.where(b != 0, (a - b) / b.abs(), np.nan)
    return out


def pnl_report(d: Data, month: int = CLOSE_MONTH) -> pd.DataFrame:
    """The proforma P&L with every comparison used in the review.

    Month vs last year, vs previous month; quarter-to-date vs the same months of the
    previous quarter; YTD vs last year, budget and forecast.
    """
    m = monthly_pnl(d)
    act, bud, fc = m["actual"], m["budget"], m["forecast"]
    q_start = 3 * ((month - 1) // 3) + 1
    qtd = range(q_start, month + 1)
    prev_q = range(q_start - 3, month - 2) if q_start > 1 else None
    ytd = range(1, month + 1)
    cur = _sum(act, FISCAL_YEAR, [month])
    out = pd.DataFrame({"Month": cur})
    out = out.join(_var(cur, _sum(act, LY, [month]), "Month LY"))
    pm = _sum(act, FISCAL_YEAR, [month - 1]) if month > 1 else _sum(act, LY, [12])
    out = out.join(_var(cur, pm, "Prior month"))
    q = _sum(act, FISCAL_YEAR, qtd)
    out["QTD"] = q
    if prev_q is not None:
        out = out.join(_var(q, _sum(act, FISCAL_YEAR, prev_q), "Prior QTD"))
    y = _sum(act, FISCAL_YEAR, ytd)
    out["YTD"] = y
    out = out.join(_var(y, _sum(act, LY, ytd), "YTD LY"))
    out = out.join(_var(y, _sum(bud, FISCAL_YEAR, ytd), "YTD Budget"))
    out = out.join(_var(y, _sum(fc, FISCAL_YEAR, ytd), "YTD Forecast"))
    return out.loc[PNL_LINES]


def favourable(line: str, variance: float) -> bool:
    return variance >= 0 if line not in COST_LINES else variance <= 0


# ---------------------------------------------------------------- department variances
def department_variances(d: Data, month: int = CLOSE_MONTH) -> pd.DataFrame:
    """YTD and month actual vs budget, forecast and last year, by department and account."""
    keys = ["department", "account"]
    ytd = lambda df, y: df[(df["year"] == y) & (df["month"] <= month)].groupby(keys)["amount_usd"].sum()
    mon = lambda df, y: df[(df["year"] == y) & (df["month"] == month)].groupby(keys)["amount_usd"].sum()
    t = pd.DataFrame({"ytd_actual": ytd(d.tx, FISCAL_YEAR), "ytd_budget": ytd(d.budget, FISCAL_YEAR),
                      "ytd_forecast": ytd(d.forecast, FISCAL_YEAR), "ytd_ly": ytd(d.tx, LY),
                      "month_actual": mon(d.tx, FISCAL_YEAR), "month_budget": mon(d.budget, FISCAL_YEAR),
                      "month_ly": mon(d.tx, LY)}).fillna(0)
    for c in ["budget", "forecast", "ly"]:
        t[f"ytd_var_{c}"] = t["ytd_actual"] - t[f"ytd_{c}"]
        t[f"ytd_var_{c}_pct"] = t[f"ytd_var_{c}"] / t[f"ytd_{c}"].replace(0, np.nan)
    t["month_var_budget"] = t["month_actual"] - t["month_budget"]
    t["month_var_budget_pct"] = t["month_var_budget"] / t["month_budget"].replace(0, np.nan)
    t["material"] = is_material(t["ytd_var_budget"], t["ytd_var_budget_pct"]) | \
                    is_material(t["month_var_budget"], t["month_var_budget_pct"])
    t = t.reset_index()
    t["owner"] = t["department"].map(lambda x: DEPARTMENTS[x][2])
    t["function"] = t["department"].map(lambda x: DEPARTMENTS[x][1])
    return t


def is_material(var_abs, var_pct):
    """Material if the variance passes BOTH the USD and the % threshold."""
    return (var_abs.abs() >= MATERIALITY_ABS) & (var_pct.abs() >= MATERIALITY_PCT)


def top_transactions(d: Data, department: str, account: str, month: int = CLOSE_MONTH, n: int = 8,
                     ytd: bool = True) -> pd.DataFrame:
    """Largest transactions behind a variance, with a flag for vendors not used last year."""
    tx = d.tx
    sel = (tx["year"] == FISCAL_YEAR) & (tx["department"] == department) & (tx["account"] == account)
    sel &= (tx["month"] <= month) if ytd else (tx["month"] == month)
    cur = tx[sel]
    ly_vendors = set(tx[(tx["year"] == LY) & (tx["department"] == department) &
                        (tx["account"] == account)]["vendor"])
    by_vendor = cur.groupby("vendor")["amount_usd"].agg(["sum", "count"]).sort_values("sum", ascending=False)
    ly = tx[(tx["year"] == LY) & (tx["department"] == department) & (tx["account"] == account) &
            ((tx["month"] <= month) if ytd else (tx["month"] == month))].groupby("vendor")["amount_usd"].sum()
    by_vendor["ly"] = ly.reindex(by_vendor.index).fillna(0.0)
    by_vendor["change_vs_ly"] = by_vendor["sum"] - by_vendor["ly"]
    by_vendor["new_vs_last_year"] = ~by_vendor.index.isin(ly_vendors)
    by_vendor = by_vendor.sort_values("change_vs_ly", ascending=False)
    top = cur.nlargest(n, "amount_usd")[["date", "vendor", "project", "amount_usd"]]
    top.attrs["by_vendor"] = by_vendor.head(n)
    return top


# ---------------------------------------------------------------- revenue bridge
def revenue_bridge(d: Data, month: int = CLOSE_MONTH) -> pd.Series:
    """YTD revenue vs budget split into volume, mix, price and FX effects (USD).

    Prices are compared in USD at the budget rate so that FX is isolated:
      volume = (actual total qty - budget total qty) x budget average price
      mix    = sum_i (actual qty_i - actual total qty x budget share_i) x budget price_i
      price  = sum_i actual qty_i x (actual price_i - budget price_i)        [at budget FX]
      fx     = actual revenue at actual FX - actual revenue at budget FX
    The four effects add up exactly to actual minus budget.
    """
    inv = d.inv[(d.inv["year"] == FISCAL_YEAR) & (d.inv["month"] <= month)]
    bud = d.rev_budget[d.rev_budget["month"] <= month]
    rates = d.fx[d.fx["year"] == FISCAL_YEAR][["month", "currency", "budget_rate"]]
    inv = inv.merge(rates, on=["month", "currency"])
    inv["amount_usd_budget_fx"] = inv["amount_lc"] * inv["budget_rate"]
    keys = ["entity", "product"]
    a = inv.groupby(keys).agg(q=("quantity", "sum"), rev=("amount_usd_budget_fx", "sum"))
    b = bud.groupby(keys).agg(q=("quantity", "sum"), rev=("amount_usd", "sum"))
    a, b = a.align(b, fill_value=0)
    p_b = b["rev"] / b["q"]
    p_a = (a["rev"] / a["q"]).fillna(p_b)
    Q_a, Q_b = a["q"].sum(), b["q"].sum()
    avg_p_b = b["rev"].sum() / Q_b
    volume = (Q_a - Q_b) * avg_p_b
    mix = ((a["q"] - Q_a * b["q"] / Q_b) * p_b).sum()
    price = (a["q"] * (p_a - p_b)).sum()
    fx = inv["amount_usd"].sum() - inv["amount_usd_budget_fx"].sum()
    budget_rev = b["rev"].sum()
    actual_rev = inv["amount_usd"].sum()
    return pd.Series({"Budget": budget_rev, "Volume": volume, "Mix": mix, "Price": price, "FX": fx,
                      "Actual": actual_rev})


# ---------------------------------------------------------------- KPIs
def kpis(d: Data) -> pd.DataFrame:
    """Monthly KPIs for last year and this year (closed months only)."""
    p = monthly_pnl(d)["actual"]
    fte = d.fte.dropna(subset=["fte_actual"])
    fte_tot = fte.groupby(["year", "month"])["fte_actual"].sum()
    fte_fn = fte.assign(function=fte["department"].map(lambda x: DEPARTMENTS[x][1])) \
        .pivot_table(index=["year", "month"], columns="function", values="fte_actual", aggfunc="sum")
    sales_fte = fte[fte["department"].isin(SALES_DEPARTMENTS)].groupby(["year", "month"])["fte_actual"].sum()
    rd_fte = fte[fte["department"].isin(RD_DEPARTMENTS)].groupby(["year", "month"])["fte_actual"].sum()
    book = d.bookings.dropna(subset=["bookings_usd"]).groupby(["year", "month"])["bookings_usd"].sum()
    tx = d.tx
    by_acc = lambda acc, depts=None: tx[(tx["account"] == acc) & (tx["department"].isin(depts) if depts else True)] \
        .groupby(["year", "month"])["amount_usd"].sum()
    sales_te = by_acc("Travel & Entertainment", SALES_DEPARTMENTS)
    lic = by_acc("Software licenses")
    fac = by_acc("Facilities & Rent")
    cap = d.cap.groupby(["year", "month"])["capitalised_usd"].sum() if not d.cap.empty else None
    k = pd.DataFrame(index=p.index)
    k["Revenue"] = p["Revenue"]
    k["FTE total"] = fte_tot
    for f in ["COGS", "R&D", "S&M", "G&A"]:
        k[f"FTE {f}"] = fte_fn[f]
    for f in ["R&D", "S&M", "G&A"]:
        k[f"{f} % of revenue"] = p[f] / p["Revenue"]
    k["Revenue per FTE"] = p["Revenue"] / fte_tot
    k["Revenue per sales FTE"] = p["Revenue"] / sales_fte
    k["Bookings per sales FTE"] = book / sales_fte
    k["Bookings per USD of sales T&E"] = book / sales_te
    k["R&D capitalised per R&D FTE"] = cap / rd_fte if cap is not None else np.nan
    k["Licenses per FTE"] = lic / fte_tot
    k["Facilities per FTE"] = fac / fte_tot
    return k.loc[[i for i in k.index if i[0] == LY or i[1] <= CLOSE_MONTH]]


def rd_by_project(d: Data, month: int = CLOSE_MONTH) -> pd.DataFrame:
    """R&D spend (before capitalisation) and capitalised amount by project, YTD this year vs last year."""
    tx = d.tx[(d.tx["department"].isin(RD_DEPARTMENTS)) & (d.tx["project"].notna()) & (d.tx["month"] <= month)
              & ~d.tx["account"].isin([CAPITALISED, AMORTISATION])]
    exp = tx.pivot_table(index="project", columns="year", values="amount_usd", aggfunc="sum")
    out = pd.DataFrame({"Spend YTD": exp[FISCAL_YEAR], "Spend YTD LY": exp[LY]})
    if not d.cap.empty:
        cap = d.cap[d.cap["month"] <= month].pivot_table(index="project", columns="year",
                                                         values="capitalised_usd", aggfunc="sum")
        out["Capitalised YTD"], out["Capitalised YTD LY"] = cap[FISCAL_YEAR], cap[LY]
    out["Spend var % vs LY"] = out["Spend YTD"] / out["Spend YTD LY"] - 1
    return out


def rd_capitalisation_summary(d: Data, month: int = CLOSE_MONTH) -> pd.DataFrame:
    """R&D bridge from gross spend to the P&L line, YTD: actual, budget and last year."""
    ytd = range(1, month + 1)
    def col(df, year):
        f = df[(df["year"] == year) & df["month"].isin(ytd) & (df["function"] == "R&D")]
        gross = f.loc[~f["account"].isin([CAPITALISED, AMORTISATION]), "amount_usd"].sum()
        capd = f.loc[f["account"] == CAPITALISED, "amount_usd"].sum()
        amort = f.loc[f["account"] == AMORTISATION, "amount_usd"].sum()
        return pd.Series({"R&D spend (gross)": gross, "Capitalised": capd, "Amortisation": amort,
                          "R&D in P&L (net)": gross + capd + amort})
    return pd.DataFrame({"YTD actual": col(d.tx, FISCAL_YEAR), "YTD budget": col(d.budget, FISCAL_YEAR),
                         "YTD last year": col(d.tx, LY)})


def monthly_series(d: Data, department: str, account: str) -> dict:
    """Actual, budget and last-year amounts by month for one department and account."""
    def pick(df, year, upto=12):
        f = df[(df["year"] == year) & (df["department"] == department) & (df["account"] == account) &
               (df["month"] <= upto)]
        return f.groupby("month")["amount_usd"].sum()
    return {"Actual": pick(d.tx, FISCAL_YEAR, CLOSE_MONTH), "Budget": pick(d.budget, FISCAL_YEAR),
            "Last year": pick(d.tx, LY)}


def kpi_summary(k: pd.DataFrame, month: int = CLOSE_MONTH) -> pd.DataFrame:
    """Each KPI for the closed month and its average YTD, this year vs last year."""
    cy, ly = k.xs(FISCAL_YEAR, level="year"), k.xs(LY, level="year")
    cols = [c for c in k.columns if c != "Revenue"]
    out = pd.DataFrame({"Month": cy.loc[month, cols], "Month LY": ly.loc[month, cols],
                        "YTD avg": cy.loc[:month, cols].mean(), "YTD avg LY": ly.loc[:month, cols].mean()})
    out["YTD change %"] = out["YTD avg"] / out["YTD avg LY"] - 1
    return out