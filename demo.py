"""demo: the whole flow in one command.

1. world.py       invents both companies' data (generator only)
2. publisher.py   publisher pseudonymizes its accounts and measured exposure
3. advertiser.py  advertiser pseudonymizes its CRM
4. report.py      the clean room answers aggregate questions; report + charts in docs/
"""

from __future__ import annotations

import argparse
import time

import advertiser
import publisher
import report
import world


def main(argv: list[str] | None = None) -> None:
    ap = argparse.ArgumentParser(description="Run the full clean room demo on invented data.")
    ap.add_argument("--rows", type=int, default=5_000_000)
    ap.add_argument("--seed", type=int, default=42)
    ap.add_argument("--data", default="data")
    ap.add_argument("--out", default="docs")
    ap.add_argument("--k", type=int, default=50)
    a = ap.parse_args(argv)
    t0 = time.perf_counter()
    world.build(a.data, a.rows, a.seed, verbose=True)
    publisher.run(a.data)
    advertiser.run(a.data)
    res = report.write(a.data, a.out, a.k)
    print(f"naive lift {res['naive']['diff_pp']:.2f} pp, "
          f"with viewing groups {res['stratified_full']['diff_pp']:.2f} pp "
          f"-> {a.out}/report.md ({time.perf_counter() - t0:.0f} s)")


if __name__ == "__main__":
    main()
