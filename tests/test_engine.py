"""Checks that the numbers add up. Runs on a small generated dataset."""
import email
from pathlib import Path

import numpy as np
import pandas as pd
import pytest

from varpilot import engine, generate, outputs
from varpilot.config import CLOSE_MONTH, FISCAL_YEAR, MATERIALITY_ABS, MATERIALITY_PCT


@pytest.fixture(scope="session")
def data(tmp_path_factory):
    folder = tmp_path_factory.mktemp("data")
    generate.main(rows=20_000, out=str(folder))
    return engine.load(str(folder))


def test_revenue_bridge_adds_up(data):
    b = engine.revenue_bridge(data)
    effects = b["Volume"] + b["Mix"] + b["Price"] + b["FX"]
    assert effects == pytest.approx(b["Actual"] - b["Budget"], abs=0.01)


def test_bridge_actual_matches_pnl(data):
    b = engine.revenue_bridge(data)
    p = engine.pnl_report(data)
    assert b["Actual"] == pytest.approx(p.loc["Revenue", "YTD"], rel=1e-9)
    assert b["Budget"] == pytest.approx(p.loc["Revenue", "YTD Budget"], rel=1e-9)


def test_pnl_subtotals(data):
    p = engine.pnl_report(data)
    for col in ["Month", "QTD", "YTD", "YTD Budget", "YTD Forecast", "Var vs YTD Budget"]:
        c = p[col]
        assert c["Gross margin"] == pytest.approx(c["Revenue"] - c["COGS"])
        assert c["Total OPEX"] == pytest.approx(c["R&D"] + c["S&M"] + c["G&A"])
        assert c["Operating result"] == pytest.approx(c["Gross margin"] - c["Total OPEX"])


def test_ytd_equals_sum_of_months(data):
    m = engine.monthly_pnl(data)["actual"]
    ytd = engine.pnl_report(data)["YTD"]
    months = m.loc[[(FISCAL_YEAR, i) for i in range(1, CLOSE_MONTH + 1)]].sum()
    assert np.allclose(months[ytd.index], ytd)


def test_forecast_equals_actual_for_closed_months(data):
    """An 8+4 forecast keeps the actuals of the first 8 months."""
    m = engine.monthly_pnl(data)
    for i in range(1, 9):
        a, f = m["actual"].loc[(FISCAL_YEAR, i)], m["forecast"].loc[(FISCAL_YEAR, i)]
        assert np.allclose(a, f, rtol=1e-6)


def test_department_variances_tie_to_pnl(data):
    v = engine.department_variances(data)
    p = engine.pnl_report(data)
    total_costs = p.loc[["COGS", "R&D", "S&M", "G&A"], "YTD"].sum()
    assert v["ytd_actual"].sum() == pytest.approx(total_costs, rel=1e-9)


@pytest.mark.parametrize("abs_, pct, expected", [
    (MATERIALITY_ABS, MATERIALITY_PCT, True),       # both thresholds met
    (MATERIALITY_ABS * 10, MATERIALITY_PCT / 2, False),  # large in USD, small in %
    (MATERIALITY_ABS / 2, 0.9, False),              # large in %, small in USD
    (-MATERIALITY_ABS * 2, -0.5, True),             # favourable variances count too
])
def test_materiality_needs_both_thresholds(abs_, pct, expected):
    assert bool(engine.is_material(pd.Series([abs_]), pd.Series([pct])).iloc[0]) is expected


def test_planted_stories_are_found():
    """The full-size dataset hides four overspends; the review must surface all of them."""
    d = engine.load("data") if Path("data/expense_transactions.csv").exists() else None
    if d is None:
        pytest.skip("run `python -m varpilot.generate` first")
    v = engine.department_variances(d)
    found = set(map(tuple, v[v["material"]][["department", "account"]].values))
    assert {("Platform R&D", "Consultants"), ("Sales US", "Travel & Entertainment"),
            ("IT", "Software licenses"), ("Lab Operations", "Lab materials")} <= found


def test_favourable_sign():
    assert engine.favourable("Revenue", 10) and not engine.favourable("Revenue", -10)
    assert engine.favourable("COGS", -10) and not engine.favourable("COGS", 10)


def test_outputs_are_written(data, tmp_path):
    xl = outputs.write_excel(data, tmp_path / "excel")
    em = outputs.write_emails(data, tmp_path / "emails", workbooks=tmp_path / "excel" / "owners")
    dash = outputs.write_dashboard(data, tmp_path)
    deck = outputs.write_deck(data, tmp_path)
    assert xl and dash.exists() and deck.exists()
    for f in em:
        msg = email.message_from_bytes(f.read_bytes())
        assert msg["X-Unsent"] == "1"
        assert any(p.get_filename() for p in msg.walk()), "owner workbook should be attached"
