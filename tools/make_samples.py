"""Create a folder of realistic, deterministic sample spreadsheets for trying ExcelWorks and for the end-to-end tests.

Usage:  python tools/make_samples.py [target_folder]       (default: ./sample_data)

Nothing here is used by the application itself; the files only exist so every screen can be tried on real input.
"""
from __future__ import annotations

import datetime as dt
import random
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import openpyxl  # noqa: E402
import polars as pl  # noqa: E402

from core import excel_writer as wr  # noqa: E402

REGIONS = ["North", "South", "East", "West"]
PRODUCTS = {"Widget": 12.5, "Gadget": 24.0, "Gizmo": 7.75, "Doohickey": 99.0}
REPS = ["Ayesha Khan", "Omar Haddad", "Priya Nair", "Lucas Meyer", "Mei Tan", "Sara Ali"]


def sales_frame(rows: int, seed: int, region: str | None = None) -> pl.DataFrame:
    rnd = random.Random(seed)
    data = {"Order ID": [], "Date": [], "Region": [], "Rep": [], "Product": [], "Units": [], "Unit price": [], "Total": []}
    start = dt.date(2026, 1, 1)
    for i in range(rows):
        product = rnd.choice(list(PRODUCTS))
        units = rnd.randint(1, 40)
        price = PRODUCTS[product]
        data["Order ID"].append(f"SO-{seed:02d}{i + 1:05d}")
        data["Date"].append(start + dt.timedelta(days=rnd.randint(0, 330)))
        data["Region"].append(region or rnd.choice(REGIONS))
        data["Rep"].append(rnd.choice(REPS))
        data["Product"].append(product)
        data["Units"].append(units)
        data["Unit price"].append(price)
        data["Total"].append(round(units * price, 2))
    return pl.DataFrame(data)


def customers_frame(seed: int) -> pl.DataFrame:
    rnd = random.Random(seed)
    first = ["Ayesha", "Omar", "Priya", "Lucas", "Mei", "Sara", "Noor", "Daniel", "Hana", "Ivan"]
    last = ["Khan", "Haddad", "Nair", "Meyer", "Tan", "Ali", "Rahman", "Cole", "Sato", "Petrov"]
    rows = []
    for i in range(1, 61):
        f, l = rnd.choice(first), rnd.choice(last)
        email = f"{f}.{l}@example.com".lower()
        if i % 11 == 0:
            email = email.replace("@", "")                      # an invalid address on purpose
        rows.append({"Customer ID": f"C{i:04d}", "Name": f"  {f} {l.upper()} " if i % 4 == 0 else f"{f} {l}",
                     "Email": email, "Country": rnd.choice(["UAE", "uae", "United Arab Emirates", "India", "Germany"]),
                     "Phone": f"+971 50 {rnd.randint(1000000, 9999999)}", "Balance": round(rnd.uniform(-200, 5000), 2)})
    rows += rows[:5]                                            # exact duplicates
    rows[10]["Email"] = None
    return pl.DataFrame(rows)


def make_samples(target: str | Path) -> dict[str, Path]:
    """Write the sample files into `target` (created if needed) and return them by short name."""
    out = Path(target)
    out.mkdir(parents=True, exist_ok=True)
    files: dict[str, Path] = {}

    def put(key: str, name: str, sheets: dict[str, pl.DataFrame] | pl.DataFrame) -> None:
        path = out / name
        if isinstance(sheets, pl.DataFrame):
            sheets = {"Data": sheets} if path.suffix.lower() == ".xlsx" else sheets
        if isinstance(sheets, dict):
            wr.write_workbook(sheets, path, policy="overwrite")
        else:
            wr.write_table(sheets, path, policy="overwrite")
        files[key] = path

    sales = sales_frame(400, 1)
    put("sales", "sales_2026.xlsx", {"Sales": sales,
                                     "Targets": pl.DataFrame({"Region": REGIONS, "Target": [90000, 80000, 85000, 70000]})})
    put("sales_csv", "sales_2026.csv", sales)
    cust = customers_frame(7)
    put("customers", "customers.csv", cust)
    updated = cust.unique(subset=["Customer ID"], keep="first", maintain_order=True).with_columns(
        pl.when(pl.col("Customer ID").str.ends_with("3")).then(pl.col("Balance") + 100).otherwise(pl.col("Balance")).alias("Balance"))
    put("customers_updated", "customers_updated.xlsx", updated.head(55))
    put("regions", "regions.xlsx", pl.DataFrame({"Region": REGIONS, "Manager": ["Hana Sato", "Ivan Petrov", "Noor Rahman", "Daniel Cole"],
                                                 "Country": ["UAE", "UAE", "India", "Germany"]}))
    branches = out / "branches"
    branches.mkdir(exist_ok=True)
    for i, region in enumerate(REGIONS, start=1):
        path = branches / f"branch_{region.lower()}.xlsx"
        wr.write_workbook({"Data": sales_frame(60, 10 + i, region)}, path, policy="overwrite")
        files[f"branch_{region.lower()}"] = path
    files["branches_dir"] = branches

    wb = openpyxl.Workbook()                                    # a messy, hand-made looking sheet
    ws = wb.active
    ws.title = "Report"
    ws["A1"] = "Quarterly report (draft)"
    ws.append([])
    ws.append(["Item", "Qty", "Price", "Note"])
    for item, qty, price, note in [("Pens", 10, 1.5, " ok "), ("Paper", "12", 4, None), ("Ink", 3, "7.25", "CHECK"),
                                   (None, None, None, None), ("Staples", 100, 0.1, "n/a")]:
        ws.append([item, qty, price, note])
    messy = out / "messy.xlsx"
    wb.save(messy)
    files["messy"] = messy
    return files


if __name__ == "__main__":
    target = sys.argv[1] if len(sys.argv) > 1 else "sample_data"
    made = make_samples(target)
    print(f"{len(made)} sample items written to {Path(target).resolve()}")
    for key, path in made.items():
        print(f"  {key:18s} {path.name}")
