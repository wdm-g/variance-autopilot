"""Turns the engine results into the four review outputs:
Excel workbooks, email drafts, an HTML dashboard and a PowerPoint deck.
"""
import base64
import io
import html
from email.message import EmailMessage
from pathlib import Path

import pandas as pd
from pptx import Presentation
from pptx.dml.color import RGBColor
from pptx.enum.shapes import MSO_SHAPE
from pptx.enum.text import MSO_ANCHOR, PP_ALIGN
from pptx.util import Inches, Pt

from . import charts
from .config import (CLOSE_MONTH, DEPARTMENTS, FISCAL_YEAR, MATERIALITY_ABS, MATERIALITY_PCT,
                     RD_AMORTISATION_MONTHS)
from .engine import (Data, department_variances, favourable, kpi_summary, kpis, monthly_series, pnl_report,
                     rd_by_project, rd_capitalisation_summary, revenue_bridge, top_transactions)

MONTH_NAME = ["Jan", "Feb", "Mar", "Apr", "May", "Jun", "Jul", "Aug", "Sep", "Oct", "Nov", "Dec"]
NAVY = RGBColor(0x1C, 0x3B, 0x66)


def _period(month):
    return f"{MONTH_NAME[month - 1]} {FISCAL_YEAR}"


# ---------------------------------------------------------------- Excel
def write_excel(d: Data, out: Path, month: int = CLOSE_MONTH) -> list:
    out.mkdir(parents=True, exist_ok=True)
    files = []
    summary = out / f"review_{FISCAL_YEAR}_{month:02d}.xlsx"
    var = department_variances(d, month)
    with pd.ExcelWriter(summary) as xw:
        pnl_report(d, month).to_excel(xw, sheet_name="P&L")
        revenue_bridge(d, month).to_frame("USD").to_excel(xw, sheet_name="Revenue bridge")
        var.to_excel(xw, sheet_name="Variances by dept", index=False)
        kpis(d).to_excel(xw, sheet_name="KPIs")
        rd_by_project(d, month).to_excel(xw, sheet_name="R&D by project")
        rd_capitalisation_summary(d, month).to_excel(xw, sheet_name="R&D capitalisation")
    files.append(summary)
    for dept, (_, _, owner, _) in DEPARTMENTS.items():
        f = out / "owners" / f"{dept.replace(' ', '_').replace('&', 'and')}.xlsx"
        f.parent.mkdir(exist_ok=True)
        mine = var[var["department"] == dept]
        with pd.ExcelWriter(f) as xw:
            mine.to_excel(xw, sheet_name="My variances", index=False)
            for _, r in mine[mine["material"]].iterrows():
                tt = top_transactions(d, dept, r["account"], month)
                tt.to_excel(xw, sheet_name=r["account"][:28], index=False)
        files.append(f)
    return files


# ---------------------------------------------------------------- emails
def _questions(r) -> list:
    q = []
    if abs(r["ytd_var_budget"]) >= MATERIALITY_ABS:
        q.append("What drives the year-to-date gap to budget, and is it one-off or recurring?")
    if abs(r["month_var_budget_pct"]) >= MATERIALITY_PCT and abs(r["month_var_budget"]) >= MATERIALITY_ABS:
        q.append(f"What happened in {MONTH_NAME[CLOSE_MONTH - 1]} specifically?")
    q.append("Should the forecast for the remaining months change?")
    return q


def write_emails(d: Data, out: Path, month: int = CLOSE_MONTH, workbooks: Path = None) -> list:
    """One email draft (.eml) per owner with a material variance. Drafts are never sent."""
    out.mkdir(parents=True, exist_ok=True)
    var = department_variances(d, month)
    files = []
    for dept, (_, _, owner, email) in DEPARTMENTS.items():
        mine = var[(var["department"] == dept) & var["material"]]
        if mine.empty:
            continue
        rows = "".join(
            f"<tr><td>{html.escape(r['account'])}</td><td align=right>{r['ytd_actual']:,.0f}</td>"
            f"<td align=right>{r['ytd_budget']:,.0f}</td><td align=right>{r['ytd_var_budget']:+,.0f}</td>"
            f"<td align=right>{r['ytd_var_budget_pct']:+.0%}</td><td align=right>{r['month_var_budget']:+,.0f}</td>"
            f"<td>{'<br>'.join(_questions(r))}</td></tr>" for _, r in mine.iterrows())
        body = (f"<p>Hi {owner.split()[0]},</p><p>The {_period(month)} close shows the following variances "
                f"for <b>{html.escape(dept)}</b> (USD). Could you add a short comment on each by Friday?</p>"
                "<table border=1 cellpadding=4 cellspacing=0><tr><th>Account</th><th>YTD actual</th>"
                "<th>YTD budget</th><th>Var</th><th>Var %</th><th>Month var</th><th>Questions</th></tr>"
                f"{rows}</table><p>The transaction detail is in the attached workbook.</p><p>Thanks,<br>FP&amp;A</p>")
        msg = EmailMessage()
        msg["To"], msg["Subject"] = email, f"{_period(month)} close: variances to review for {dept}"
        msg["X-Unsent"] = "1"       # opens as a draft in Outlook / Apple Mail
        plain = "\n".join(f"- {r['account']}: YTD {r['ytd_var_budget']:+,.0f} vs budget ({r['ytd_var_budget_pct']:+.0%}). "
                          + " ".join(_questions(r)) for _, r in mine.iterrows())
        msg.set_content(f"Hi {owner.split()[0]},\n\nThe {_period(month)} close shows these variances for {dept} "
                        f"(USD). Could you add a short comment on each by Friday?\n\n{plain}\n\nThanks,\nFP&A")
        msg.add_alternative(body, subtype="html")
        name = dept.replace(' ', '_').replace('&', 'and')
        wb = workbooks / f"{name}.xlsx" if workbooks else None
        if wb and wb.exists():
            msg.add_attachment(wb.read_bytes(), maintype="application",
                               subtype="vnd.openxmlformats-officedocument.spreadsheetml.sheet", filename=wb.name)
        f = out / f"{name}.eml"
        f.write_bytes(bytes(msg))
        files.append(f)
    return files


# ---------------------------------------------------------------- HTML dashboard
def _img(png: bytes) -> str:
    return f'<img src="data:image/png;base64,{base64.b64encode(png).decode()}">'


PERIOD_COLS = ["Month", "Var vs Month LY", "Var vs Prior month", "QTD", "Var vs Prior QTD"]
YTD_COLS = ["YTD", "Var vs YTD LY", "Var % vs YTD LY", "YTD Budget", "Var vs YTD Budget", "Var % vs YTD Budget",
            "YTD Forecast", "Var vs YTD Forecast"]
TOTALS = ("Gross margin", "Total OPEX", "Operating result")


def _txt(c: str, v) -> str:
    if pd.isna(v):
        return ""
    if "%" in c:
        return f"{v:+.1%}"
    return f"{v:+,.0f}" if c.startswith("Var") else f"{v:,.0f}"


def _fmt_pnl(p: pd.DataFrame, cols: list) -> str:
    head = "".join(f"<th>{c}</th>" for c in ["USD"] + cols)
    body = ""
    for line, r in p[cols].iterrows():
        cells = ""
        for c in cols:
            cls = ("good" if favourable(line, r[c]) else "bad") if c.startswith("Var") and not pd.isna(r[c]) else ""
            cells += f'<td class="{cls}">{_txt(c, r[c])}</td>'
        bold = ' class="total"' if line in TOTALS else ""
        body += f"<tr{bold}><td>{line}</td>{cells}</tr>"
    return f"<table><tr>{head}</tr>{body}</table>"


def _pct(v) -> str:
    return "" if pd.isna(v) else f"{v:+.1%}"


def _fmt_kpi(v: float, name: str) -> str:
    if pd.isna(v):
        return ""
    if "%" in name:
        return f"{v:.1%}"
    return f"{v:,.1f}" if abs(v) < 100 else f"{v:,.0f}"


def _kpi_table(ks: pd.DataFrame) -> str:
    rows = "".join(f"<tr><td>{n}</td>" + "".join(f"<td>{_fmt_kpi(r[c], n)}</td>" for c in ks.columns[:4]) +
                   f"<td>{_pct(r['YTD change %'])}</td></tr>" for n, r in ks.iterrows())
    head = "".join(f"<th>{c}</th>" for c in ["KPI"] + list(ks.columns))
    return f"<table><tr>{head}</tr>{rows}</table>"


def _df_table(df: pd.DataFrame, pct_cols=()) -> str:
    head = "".join(f"<th>{c}</th>" for c in [df.index.name or ""] + list(df.columns))
    rows = "".join(f"<tr><td>{html.escape(str(i))}</td>" +
                   "".join(f"<td>{'' if pd.isna(v) else (f'{v:+.1%}' if c in pct_cols else f'{v:,.0f}')}</td>"
                           for c, v in r.items()) + "</tr>" for i, r in df.iterrows())
    return f"<table><tr>{head}</tr>{rows}</table>"


def write_dashboard(d: Data, out: Path, month: int = CLOSE_MONTH) -> Path:
    out.mkdir(parents=True, exist_ok=True)
    p = pnl_report(d, month)
    b = revenue_bridge(d, month)
    k = kpis(d)
    ks = kpi_summary(k, month)
    rd = rd_by_project(d, month)
    rd.index.name = "R&D project"
    capsum = rd_capitalisation_summary(d, month)
    capsum.index.name = "USD"
    cap_note = (f"Development costs capitalised (IAS 38 / Swiss GAAP FER 10) and amortised over "
                f"{RD_AMORTISATION_MONTHS} months." if not d.cap.empty else
                "R&D expensed as incurred (US GAAP, ASC 730): nothing capitalised.")
    var = department_variances(d, month)
    mat = var[var["material"]].sort_values("ytd_var_budget", key=abs, ascending=False)
    last = k.xs(FISCAL_YEAR, level="year").iloc[-1]
    tiles = [("Revenue YTD", f"{p.loc['Revenue', 'YTD'] / 1e6:,.1f}M", f"{p.loc['Revenue', 'Var % vs YTD LY']:+.0%} vs LY"),
             ("OPEX YTD", f"{p.loc['Total OPEX', 'YTD'] / 1e6:,.1f}M", f"{p.loc['Total OPEX', 'Var % vs YTD Budget']:+.0%} vs budget"),
             ("Operating result YTD", f"{p.loc['Operating result', 'YTD'] / 1e6:,.1f}M", f"{p.loc['Operating result', 'Var vs YTD Budget'] / 1e6:+.1f}M vs budget"),
             ("FTE", f"{last['FTE total']:,.0f}", f"monthly revenue/FTE {last['Revenue per FTE']:,.0f}"),
             ("Material variances", str(len(mat)), f"thresholds {MATERIALITY_ABS:,.0f} USD and {MATERIALITY_PCT:.0%}")]
    tile_html = "".join(f'<div class="tile"><div class="t">{t}</div><div class="v">{v}</div><div class="s">{s}</div></div>'
                        for t, v, s in tiles)
    kpi_imgs = "".join(_img(charts.kpi_trend(k, c, c, pct)) for c, pct in [
        ("FTE total", False), ("R&D % of revenue", True), ("S&M % of revenue", True), ("G&A % of revenue", True),
        ("Revenue per FTE", False), ("Bookings per sales FTE", False), ("Bookings per USD of sales T&E", False),
        ("R&D capitalised per R&D FTE", False), ("Licenses per FTE", False), ("Facilities per FTE", False)])
    mat_rows = "".join(f"<tr><td>{html.escape(r.department)}</td><td>{html.escape(r.account)}</td>"
                       f"<td>{html.escape(r.owner)}</td><td>{r.ytd_var_budget:+,.0f}</td><td>{r.ytd_var_budget_pct:+.0%}</td>"
                       f"<td>{r.month_var_budget:+,.0f}</td><td>{r.ytd_var_ly:+,.0f}</td></tr>" for r in mat.itertuples())
    page = f"""<!DOCTYPE html><html><head><meta charset="utf-8"><title>Review {_period(month)}</title><style>
body{{font-family:Arial,sans-serif;margin:24px;color:#222;max-width:1250px}} h1,h2{{color:#1c3b66}}
.tiles{{display:flex;gap:12px;flex-wrap:wrap}} .tile{{border:1px solid #d5dbe3;border-radius:6px;padding:10px 14px;min-width:150px}}
.t{{font-size:12px;color:#666}} .v{{font-size:22px;font-weight:bold;color:#1c3b66}} .s{{font-size:11px;color:#666}}
table{{border-collapse:collapse;font-size:12px;margin-bottom:10px}} td,th{{border-bottom:1px solid #e3e7ec;padding:4px 8px;text-align:right}}
td:first-child,th:first-child{{text-align:left}} .good{{color:#468847}} .bad{{color:#b94a48}} .total td{{font-weight:bold}}
img{{max-width:400px;margin:4px}} .note{{font-size:12px;color:#666}}</style></head><body>
<h1>Monthly review, {_period(month)}</h1><p class="note">Synthetic data. USD. Variance = actual minus comparator; green is favourable.
Forecast = 8+4 (actuals to Aug, then forecast).</p>
<div class="tiles">{tile_html}</div>
<h2>Proforma P&amp;L: month and quarter</h2>{_fmt_pnl(p, PERIOD_COLS)}
<h2>Proforma P&amp;L: year to date</h2>{_fmt_pnl(p, YTD_COLS)}
<h2>Revenue bridge</h2>{_img(charts.bridge_chart(b))}
<h2>Material variances (YTD vs budget)</h2><table><tr><th>Department</th><th>Account</th><th>Owner</th>
<th>YTD var</th><th>YTD var %</th><th>Month var</th><th>YTD var vs LY</th></tr>{mat_rows}</table>
<h2>KPIs</h2><p class="note">Ratios per FTE are monthly amounts per FTE. YTD avg = average of the monthly values.</p>
{_kpi_table(ks)}{kpi_imgs}
<h2>R&amp;D by project</h2>{_df_table(rd, pct_cols=("Spend var % vs LY",))}
<h2>R&amp;D: from spend to P&amp;L</h2><p class="note">{cap_note}</p>{_df_table(capsum)}</body></html>"""
    f = out / f"dashboard_{FISCAL_YEAR}_{month:02d}.html"
    f.write_text(page, encoding="utf-8")
    return f


# ---------------------------------------------------------------- PowerPoint
LIGHT = RGBColor(0xE9, 0xED, 0xF3)
RED_PPT, GREEN_PPT = RGBColor(0xB9, 0x4A, 0x48), RGBColor(0x46, 0x88, 0x47)


def _title(slide, text):
    slide.shapes.title.text = text
    slide.shapes.title.left, slide.shapes.title.top = Inches(0.4), Inches(0.25)
    slide.shapes.title.width, slide.shapes.title.height = Inches(12.5), Inches(0.8)
    para = slide.shapes.title.text_frame.paragraphs[0]
    para.font.size, para.font.bold, para.font.color.rgb = Pt(26), True, NAVY
    para.alignment = PP_ALIGN.LEFT


def _table(slide, rows: list, left, top, width, font=11, colors=None, bold_rows=()):
    """rows[0] is the header. colors maps (i, j) to an RGB colour for that cell's text."""
    n, m = len(rows), len(rows[0])
    t = slide.shapes.add_table(n, m, left, top, width, Inches(0.3) * n).table
    for i, row in enumerate(rows):
        for j, v in enumerate(row):
            cell = t.cell(i, j)
            cell.text = str(v)
            cell.margin_left = cell.margin_right = Inches(0.05)
            para = cell.text_frame.paragraphs[0]
            para.font.size = Pt(font)
            para.alignment = PP_ALIGN.LEFT if j == 0 else PP_ALIGN.RIGHT
            if i == 0 or i in bold_rows:
                para.font.bold = True
            if colors and (i, j) in colors:
                para.font.color.rgb = colors[(i, j)]
    return t


def _pnl_rows(p: pd.DataFrame, cols: list):
    rows, colors, bold = [["USD"] + cols], {}, []
    for i, (line, r) in enumerate(p[cols].iterrows(), start=1):
        rows.append([line] + [_txt(c, r[c]) for c in cols])
        for j, c in enumerate(cols, start=1):
            if c.startswith("Var") and not pd.isna(r[c]):
                colors[(i, j)] = GREEN_PPT if favourable(line, r[c]) else RED_PPT
        if line in TOTALS:
            bold.append(i)
    return rows, colors, bold


def _comment_box(slide, left, top, width, height, label):
    shp = slide.shapes.add_shape(MSO_SHAPE.RECTANGLE, left, top, width, height)
    shp.fill.solid()
    shp.fill.fore_color.rgb = LIGHT
    shp.line.color.rgb = NAVY
    tf = shp.text_frame
    tf.word_wrap = True
    tf.vertical_anchor = MSO_ANCHOR.TOP
    tf.text = label
    para = tf.paragraphs[0]
    para.font.size, para.font.bold, para.font.color.rgb = Pt(12), True, NAVY
    para.alignment = PP_ALIGN.LEFT


def _pic(slide, png, left, top, width):
    slide.shapes.add_picture(io.BytesIO(png), left, top, width=width)


def write_deck(d: Data, out: Path, month: int = CLOSE_MONTH, max_variance_slides: int = 6) -> Path:
    """Review deck: P&L, revenue bridge, KPIs, then one slide per key variance with its transactions."""
    out.mkdir(parents=True, exist_ok=True)
    prs = Presentation()
    prs.slide_width, prs.slide_height = Inches(13.333), Inches(7.5)
    s = prs.slides.add_slide(prs.slide_layouts[0])
    s.shapes.title.text = f"Monthly review, {_period(month)}"
    s.shapes.title.text_frame.paragraphs[0].font.color.rgb = NAVY
    s.placeholders[1].text = "Proforma P&L and key variances to review and comment on. Synthetic data, USD."

    p = pnl_report(d, month)
    for title, cols in (("Proforma P&L: month and quarter", PERIOD_COLS), ("Proforma P&L: year to date", YTD_COLS)):
        s = prs.slides.add_slide(prs.slide_layouts[5])
        _title(s, title)
        rows, colors, bold = _pnl_rows(p, cols)
        _table(s, rows, Inches(0.4), Inches(1.3), Inches(12.5), font=12, colors=colors, bold_rows=bold)
        _comment_box(s, Inches(0.4), Inches(5.0), Inches(12.5), Inches(1.9), "Key messages:")

    s = prs.slides.add_slide(prs.slide_layouts[5])
    _title(s, "Revenue: budget to actual, YTD")
    b = revenue_bridge(d, month)
    _pic(s, charts.bridge_chart(b), Inches(0.4), Inches(1.3), Inches(8.2))
    _comment_box(s, Inches(8.9), Inches(1.4), Inches(4.0), Inches(4.0), "Comment:")

    k = kpis(d)
    ks = kpi_summary(k, month)
    s = prs.slides.add_slide(prs.slide_layouts[5])
    _title(s, "KPIs: productivity and cost ratios")
    rows = [["KPI"] + list(ks.columns)]
    colors = {}
    for i, (n, r) in enumerate(ks.iterrows(), start=1):
        rows.append([n] + [_fmt_kpi(r[c], n) for c in ks.columns[:4]] + [_pct(r['YTD change %'])])
    _table(s, rows, Inches(0.4), Inches(1.2), Inches(12.5), font=11)
    s = prs.slides.add_slide(prs.slide_layouts[5])
    _title(s, "KPI trends, this year vs last year")
    for i, (c, pct) in enumerate([("FTE total", False), ("R&D % of revenue", True), ("S&M % of revenue", True),
                                  ("G&A % of revenue", True), ("Revenue per FTE", False),
                                  ("Bookings per sales FTE", False)]):
        _pic(s, charts.kpi_trend(k, c, c, pct), Inches(0.4 + 4.2 * (i % 3)), Inches(1.2 + 3.0 * (i // 3)), Inches(4))

    rd = rd_by_project(d, month)
    s = prs.slides.add_slide(prs.slide_layouts[5])
    _title(s, "R&D by project and capitalisation, YTD")
    rows = [["Project"] + list(rd.columns)] + [
        [i] + [_pct(v) if "%" in c else f"{v:,.0f}" for c, v in r.items()] for i, r in rd.iterrows()]
    _table(s, rows, Inches(0.4), Inches(1.2), Inches(12.5), font=11)
    capsum = rd_capitalisation_summary(d, month)
    rows = [["USD"] + list(capsum.columns)] + [[i] + [f"{v:,.0f}" for v in r] for i, r in capsum.iterrows()]
    _table(s, rows, Inches(0.4), Inches(3.4), Inches(7.5), font=11, bold_rows=[4])
    _comment_box(s, Inches(8.2), Inches(3.4), Inches(4.7), Inches(3.4), "Comment:")

    var = department_variances(d, month)
    key = var[var["material"]].sort_values("ytd_var_budget", key=abs, ascending=False).head(max_variance_slides)
    for r in key.itertuples():
        s = prs.slides.add_slide(prs.slide_layouts[5])
        _title(s, f"{r.department}: {r.account}")
        facts = (f"YTD actual {r.ytd_actual:,.0f} vs budget {r.ytd_budget:,.0f} ({r.ytd_var_budget:+,.0f}, "
                 f"{r.ytd_var_budget_pct:+.0%}).  {_period(month)}: {r.month_var_budget:+,.0f} vs budget.  "
                 f"YTD vs last year: {r.ytd_var_ly:+,.0f}.  Owner: {r.owner}.")
        tf = s.shapes.add_textbox(Inches(0.4), Inches(1.0), Inches(12.5), Inches(0.5)).text_frame
        tf.word_wrap = True
        tf.text = facts
        tf.paragraphs[0].font.size = Pt(14)
        _pic(s, charts.monthly_trend(monthly_series(d, r.department, r.account), "By month, USD k"),
             Inches(0.4), Inches(1.6), Inches(6.3))
        tt = top_transactions(d, r.department, r.account, month, n=6)
        bv = tt.attrs["by_vendor"].head(6)
        rows = [["Vendor", "YTD", "YTD LY", "Change", "New"]] + [
            [v, f"{x['sum']:,.0f}", f"{x['ly']:,.0f}", f"{x['change_vs_ly']:+,.0f}", "yes" if x["new_vs_last_year"] else ""]
            for v, x in bv.iterrows()]
        _table(s, rows, Inches(7.0), Inches(1.6), Inches(5.9), font=11)
        has_project = tt["project"].notna().any()
        rows = [["Largest lines", "Vendor"] + (["Project"] if has_project else []) + ["USD"]] + [
            [x.date, x.vendor] + ([x.project if isinstance(x.project, str) else ""] if has_project else [])
            + [f"{x.amount_usd:,.0f}"] for x in tt.itertuples()]
        _table(s, rows, Inches(7.0), Inches(4.0), Inches(5.9), font=10)
        _comment_box(s, Inches(0.4), Inches(4.9), Inches(6.3), Inches(2.1), "Owner comment (driver, one-off or run-rate, action):")
    f = out / f"review_deck_{FISCAL_YEAR}_{month:02d}.pptx"
    prs.save(f)
    return f
