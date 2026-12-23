"""Quick speed check of reading and writing large files.  Usage:  python tools/benchmark.py [rows]   (default 200000)

Writes temporary files into the system temp folder and deletes them afterwards. Nothing else is touched.
"""
import random
import sys
import tempfile
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import polars as pl  # noqa: E402

from core import excel_reader as rd  # noqa: E402
from core import excel_writer as wr  # noqa: E402


def main(n: int) -> None:
    random.seed(1)
    df = pl.DataFrame({"id": list(range(n)), "name": [f"Customer {i % 5000}" for i in range(n)],
                       "amount": [round(random.random() * 1000, 2) for _ in range(n)],
                       "date": [f"2026-{1 + i % 12:02d}-{1 + i % 28:02d}" for i in range(n)],
                       "note": [" x " if i % 7 else "" for i in range(n)]})
    with tempfile.TemporaryDirectory() as tmp:
        x, c = Path(tmp) / "big.xlsx", Path(tmp) / "big.csv"

        def timed(label, fn):
            s = time.perf_counter()
            fn()
            print(f"{label:<22}{time.perf_counter() - s:8.2f} s")

        print(f"{n:,} rows x {df.width} columns")
        timed("write .xlsx", lambda: wr.write_table(df, x, policy="overwrite"))
        timed("write .csv", lambda: wr.write_table(df, c, policy="overwrite"))
        timed("read .xlsx", lambda: rd.read_table(x))
        timed("read .csv", lambda: rd.read_table(c))
        rd.FAST_XLSX = False
        timed("read .xlsx (openpyxl)", lambda: rd.read_table(x))


if __name__ == "__main__":
    main(int(sys.argv[1]) if len(sys.argv) > 1 else 200_000)
