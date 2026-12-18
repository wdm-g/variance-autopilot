"""One command for the whole review.

    python -m varpilot.run            # uses data/, writes output/
    python -m varpilot.run --month 10 # review an earlier month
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
    a = ap.parse_args()
    t = time.time()
    d = load(a.data)
    out = Path(a.out)
    xl = write_excel(d, out / "excel", a.month)
    em = write_emails(d, out / "emails", a.month, workbooks=out / "excel" / "owners")
    db = write_dashboard(d, out, a.month)
    dk = write_deck(d, out, a.month)
    print(f"{len(d.tx) + len(d.inv):,} transaction lines reviewed in {time.time() - t:.1f}s")
    print(f"  {len(xl)} Excel files, {len(em)} email drafts\n  {db}\n  {dk}")


if __name__ == "__main__":
    main()
