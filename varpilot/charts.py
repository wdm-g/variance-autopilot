"""Charts shared by the HTML dashboard and the slide deck (PNG bytes)."""
import io

import matplotlib
matplotlib.use("Agg")
import matplotlib.pyplot as plt

NAVY, RED, GREEN, GREY = "#1c3b66", "#b94a48", "#468847", "#9aa5b1"


def _png(fig) -> bytes:
    buf = io.BytesIO()
    fig.savefig(buf, format="png", dpi=150, bbox_inches="tight")
    plt.close(fig)
    return buf.getvalue()


def bridge_chart(bridge) -> bytes:
    """Waterfall: budget -> volume -> mix -> price -> FX -> actual."""
    steps = ["Volume", "Mix", "Price", "FX"]
    fig, ax = plt.subplots(figsize=(7, 3.2))
    ax.bar(0, bridge["Budget"] / 1e6, color=GREY)
    running = bridge["Budget"]
    for i, s in enumerate(steps, start=1):
        v = bridge[s]
        ax.bar(i, abs(v) / 1e6, bottom=min(running, running + v) / 1e6, color=GREEN if v >= 0 else RED)
        ax.text(i, max(running, running + v) / 1e6, f"{v / 1e6:+.2f}", ha="center", va="bottom", fontsize=8)
        running += v
    ax.bar(len(steps) + 1, bridge["Actual"] / 1e6, color=NAVY)
    ax.set_xticks(range(len(steps) + 2), ["Budget"] + steps + ["Actual"])
    levels = [bridge["Budget"]]
    for st in steps:
        levels.append(levels[-1] + bridge[st])
    ax.set_ylim(min(levels) / 1e6 * 0.95, max(levels) / 1e6 * 1.03)
    ax.set_ylabel("USD M")
    ax.set_title("YTD revenue: budget to actual")
    return _png(fig)


def kpi_trend(k, column: str, title: str, pct: bool = False) -> bytes:
    """This year vs last year, by month, for one KPI."""
    fig, ax = plt.subplots(figsize=(4.2, 2.4))
    for year, color, style in ((k.index.levels[0][0], GREY, "--"), (k.index.levels[0][-1], NAVY, "-")):
        s = k.xs(year, level="year")[column]
        ax.plot(s.index, s * (100 if pct else 1), style, color=color, label=str(year))
    ax.set_title(title, fontsize=9)
    ax.tick_params(labelsize=7)
    ax.legend(fontsize=7)
    return _png(fig)


def monthly_trend(series: dict, title: str) -> bytes:
    """Monthly lines (actual, budget, last year) for one department and account."""
    fig, ax = plt.subplots(figsize=(6, 2.8))
    styles = {"Actual": (NAVY, "-", "o"), "Budget": (GREY, "-", None), "Last year": (GREY, "--", None)}
    for name, s in series.items():
        c, ls, mk = styles[name]
        ax.plot(s.index, s / 1e3, ls, color=c, marker=mk, markersize=3, label=name)
    ax.set_xticks(range(1, 13))
    ax.set_ylabel("USD k")
    ax.set_title(title, fontsize=10)
    ax.tick_params(labelsize=8)
    ax.legend(fontsize=8)
    return _png(fig)
