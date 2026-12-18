"""One command for the whole review.

    python -m varpilot.run            # uses data/, writes output/
    python -m varpilot.run --month 10 # review an earlier month
    python -m varpilot.run --no-rd-capitalisation   # US GAAP (ASC 730): expense all R&D
"""
import argparse
import time
from pathlib import Path

from .config import CLOSE_MONTH
from .engine import load
from .outputs import write_dashboard, write_deck, write_emails, write_excel


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--data", default="data")
    ap.add_argument("--out", default="output")
    ap.add_argument("--month", type=int, default=CLOSE_MONTH)
    ap.add_argument("--no-rd-capitalisation", action="store_true",
                    help="expense all R&D as incurred (US GAAP, ASC 730) instead of capitalising development")
    a = ap.parse_args()
    t = time.time()
    d = load(a.data, rd_capitalisation=not a.no_rd_capitalisation)
    out = Path(a.out)
    xl = write_excel(d, out / "excel", a.month)
    em = write_emails(d, out / "emails", a.month, workbooks=out / "excel" / "owners")
    db = write_dashboard(d, out, a.month)
    dk = write_deck(d, out, a.month)
    n = len(d.tx[d.tx["vendor"] != "Capitalisation (IAS 38)"]) + len(d.inv)
    print(f"{n:,} transaction lines reviewed in {time.time() - t:.1f}s")
    print(f"  {len(xl)} Excel files, {len(em)} email drafts\n  {db}\n  {dk}")


if __name__ == "__main__":
    main()
