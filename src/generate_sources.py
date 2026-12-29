r"""Day 1: build the fragmented source systems of a fictional fuel distribution company.

Run:  .venv\Scripts\python src\generate_sources.py

The company (Kestrel Fuel Distribution, fictional) has 12 branches. Each department keeps its own data in its
own system, with its own names, ids, date formats and mistakes:

  POS sales   one CSV per branch, three different layouts      data/raw/pos/
  Inventory   one Excel workbook, one sheet per depot code      data/raw/inventory/
  Finance     one monthly ledger CSV with free-text cost centres data/raw/finance/
  CRM         one customer list with duplicates and bad phones   data/raw/crm/

Real data is used where it exists: the petrol price each branch charges follows the NBS state average for that month
(data/reference/pms_state_monthly.csv). Diesel and kerosene prices are modelled from petrol, because the NBS file
covers petrol only. Litres sold are synthetic.

Every mistake planted is written to data/_truth/defects_injected.csv. The pipeline never reads the _truth folder;
it is only used to score how many defects the quality checks find.
"""
import argparse
import re
import sys
from pathlib import Path

import numpy as np
import pandas as pd

ROOT = Path(__file__).resolve().parents[1]
REFERENCE = ROOT / "data" / "reference" / "pms_state_monthly.csv"
OUT = ROOT / "data"
YEAR = 2025

BRANCHES = [  # id, name, state (as spelt in the NBS file), average daily petrol litres
    ("B01", "Ikeja", "Lagos", 24000), ("B02", "Apapa", "Lagos", 30000), ("B03", "Garki", "Abuja", 20000),
    ("B04", "Port Harcourt", "Rivers", 28000), ("B05", "Kano City", "Kano", 19000),
    ("B06", "Kaduna South", "Kaduna", 15000), ("B07", "Ibadan", "Oyo", 17000), ("B08", "Enugu", "Enugu", 14000),
    ("B09", "Warri", "Delta", 22000), ("B10", "Benin City", "Edo", 16000), ("B11", "Abeokuta", "Ogun", 12000),
    ("B12", "Onitsha", "Anambra", 13000),
]
PRODUCTS = {"PMS": 1.0, "AGO": 0.45, "DPK": 0.12}  # share of petrol volume
PRICE_FACTOR = {"PMS": 1.0, "AGO": 1.12, "DPK": 1.04}  # modelled from petrol
DOW = [1.0, 1.0, 1.0, 1.02, 1.08, 0.95, 0.85]  # Monday to Sunday


def slug(text):
    return re.sub(r"[^a-z0-9]+", "_", text.lower()).strip("_")


def pos_labels(branch):
    _, name, state, _ = branch
    return [name, f"{name.upper()} STATION", f"{state}-{name}"]


def depot_code(branch):
    return "DEP-" + re.sub(r"[^A-Z]", "", branch[1].upper())[:3] + "1"


def cost_centre(index, branch):
    _, name, state, _ = branch
    return f"{name.upper()} BRANCH" if index % 2 == 0 else f"{state} - {name}"


def crm_branch(branch):
    return f"{branch[1]} ({branch[2]})"


def reference_prices(path):
    ref = pd.read_csv(path)
    ref["month"] = pd.to_datetime(ref["month"]).dt.strftime("%Y-%m")
    ref = ref[ref["month"].str.startswith(str(YEAR))]
    by_state = ref.groupby(["state", "month"])["price_ngn_litre"].mean()
    by_month = ref.groupby("month")["price_ngn_litre"].mean()
    return by_state, by_month, float(ref["price_ngn_litre"].mean())


def make_truth_sales(rng, by_state, by_month, overall):
    days = pd.date_range(f"{YEAR}-01-01", f"{YEAR}-12-31")
    frames = []
    for bid, name, state, size in BRANCHES:
        for product, share in PRODUCTS.items():
            season = 1 + 0.05 * np.sin(2 * np.pi * days.day_of_year / 365)
            noise = rng.normal(1, 0.06, len(days))
            litres = np.round(size * share * np.array([DOW[d] for d in days.day_of_week]) * season * noise)
            months = days.strftime("%Y-%m")
            base = np.array([by_state.get((state, m), by_month.get(m, overall)) for m in months])
            price = np.round(base * PRICE_FACTOR[product] * (1 + rng.normal(0, 0.004, len(days))), 2)
            frames.append(pd.DataFrame({"branch_id": bid, "date": days, "product": product, "litres": litres,
                                        "unit_price": price, "revenue": np.round(litres * price, 2)}))
    return pd.concat(frames, ignore_index=True)


class Log:
    def __init__(self):
        self.rows = []

    def add(self, system, kind, branch_id, period, detail):
        self.rows.append({"defect_id": f"D{len(self.rows) + 1:03d}", "system": system, "defect_type": kind,
                          "branch_id": branch_id, "period": period, "detail": detail})

    def frame(self):
        return pd.DataFrame(self.rows, columns=["defect_id", "system", "defect_type", "branch_id", "period", "detail"])


def pick_branches(rng, n, exclude=()):
    ids = [b[0] for b in BRANCHES if b[0] not in exclude]
    return list(rng.choice(ids, size=n, replace=False))


def make_pos(truth, rng, log):
    df = truth.copy()
    df["label_idx"] = rng.choice([0, 1, 2], size=len(df), p=[0.92, 0.04, 0.04])
    # outages: a whole week of sales missing
    for bid in pick_branches(rng, 2):
        start = pd.Timestamp(f"{YEAR}-{int(rng.integers(2, 11)):02d}-{int(rng.integers(1, 20)):02d}")
        end = start + pd.Timedelta(days=6)
        mask = (df.branch_id == bid) & df.date.between(start, end)
        df = df[~mask]
        log.add("pos", "missing_days", bid, f"{start:%Y-%m-%d}..{end:%Y-%m-%d}", "7 days of sales not exported")
    # wrong sign on two rows
    for idx in rng.choice(df.index, size=2, replace=False):
        df.loc[idx, ["litres", "revenue"]] = -df.loc[idx, ["litres", "revenue"]]
        row = df.loc[idx]
        log.add("pos", "negative_litres", row.branch_id, f"{row.date:%Y-%m-%d}", f"{row['product']} keyed as a negative sale")
    # a price keyed ten times too high
    for idx in rng.choice(df[df["product"] == "PMS"].index, size=3, replace=False):
        df.loc[idx, "unit_price"] = round(df.loc[idx, "unit_price"] * 10, 2)
        df.loc[idx, "revenue"] = round(df.loc[idx, "litres"] * df.loc[idx, "unit_price"], 2)
        row = df.loc[idx]
        log.add("pos", "price_outlier", row.branch_id, f"{row.date:%Y-%m-%d}", f"petrol price {row.unit_price} a litre")
    # a day exported twice
    extra = []
    for bid in pick_branches(rng, 3):
        day = rng.choice(df[df.branch_id == bid].date.unique())
        rows = df[(df.branch_id == bid) & (df.date == day)]
        extra.append(rows)
        log.add("pos", "duplicate_rows", bid, f"{pd.Timestamp(day):%Y-%m-%d}", f"{len(rows)} rows exported twice")
    return pd.concat([df] + extra).sort_values(["branch_id", "date", "product"], kind="stable").reset_index(drop=True)


def write_pos(pos, folder):
    folder.mkdir(parents=True, exist_ok=True)
    for i, branch in enumerate(BRANCHES):
        labels = pos_labels(branch)
        part = pos[pos.branch_id == branch[0]]
        label = part.label_idx.map(lambda k: labels[k])
        layout = i % 3
        if layout == 0:
            out = pd.DataFrame({"date": part.date.dt.strftime("%Y-%m-%d"), "branch": label, "product": part["product"],
                                "litres": part.litres, "unit_price": part.unit_price, "amount": part.revenue})
        elif layout == 1:
            names = {"PMS": "Petrol", "AGO": "Diesel", "DPK": "Kerosene"}
            out = pd.DataFrame({"Date": part.date.dt.strftime("%d/%m/%Y"), "Outlet": label,
                                "Fuel": part["product"].map(names), "Qty (L)": part.litres, "Rate": part.unit_price,
                                "Total (NGN)": part.revenue})
        else:
            out = pd.DataFrame({"trans_date": part.date.map(lambda d: f"{d:%b} {d.day}, {d.year}"), "station": label,
                                "product_code": part["product"], "volume_litres": part.litres,
                                "price_per_litre": part.unit_price,
                                "sales_value": part.revenue.map(lambda v: f"{v:,.2f}")})
        out.to_csv(folder / f"pos_{slug(branch[1])}.csv", index=False)


def make_inventory(truth, rng, log):
    monthly = truth.assign(month=truth.date.dt.strftime("%Y-%m")).groupby(["branch_id", "product", "month"]).litres.sum().reset_index()
    rows = []
    for (bid, product), g in monthly.groupby(["branch_id", "product"]):
        opening = round(g.litres.iloc[0] * 0.5)
        for _, r in g.iterrows():
            issued = int(r.litres)
            loss = round(issued * 0.002)
            closing = round(issued * 0.5)
            receipts = issued + loss + closing - opening
            rows.append({"branch_id": bid, "month": r.month, "product": product, "opening_l": opening,
                         "receipts_l": receipts, "issued_l": issued, "loss_l": loss, "closing_l": closing})
            opening = closing
    inv = pd.DataFrame(rows)
    truth_inv = inv.copy()
    for idx in rng.choice(inv[inv.month.between("2025-02", "2025-11")].index, size=3, replace=False):
        shift = int(round(inv.loc[idx, "issued_l"] * float(rng.choice([-0.05, -0.04, 0.05, 0.06]))))
        inv.loc[idx, "closing_l"] += shift
        row = inv.loc[idx]
        log.add("inventory", "unreconciled_stock", row.branch_id, row.month, f"{row['product']} closing stock off by {shift} litres")
    for bid in pick_branches(rng, 2):
        month = f"{YEAR}-{int(rng.integers(3, 10)):02d}"
        inv = inv[~((inv.branch_id == bid) & (inv.month == month))]
        log.add("inventory", "missing_month", bid, month, "no stock record for the month")
    return inv, truth_inv


def write_inventory(inv, folder):
    folder.mkdir(parents=True, exist_ok=True)
    with pd.ExcelWriter(folder / "depot_inventory.xlsx") as writer:
        for branch in BRANCHES:
            part = inv[inv.branch_id == branch[0]].drop(columns="branch_id")
            part.to_excel(writer, sheet_name=depot_code(branch), index=False)


def make_finance(truth, rng, log):
    monthly = truth.assign(month=truth.date.dt.strftime("%Y-%m")).groupby(["branch_id", "month"]).revenue.sum().reset_index()
    monthly["cost"] = (monthly.revenue * rng.normal(0.88, 0.012, len(monthly))).round(2)
    truth_month = monthly.copy()
    centres = {b[0]: cost_centre(i, b) for i, b in enumerate(BRANCHES)}
    rows = []
    for _, r in monthly.iterrows():
        period = pd.Timestamp(r.month + "-01").strftime("%b-%y")
        rows.append({"period": period, "cost_centre": centres[r.branch_id], "account": "Sales revenue", "amount_ngn": round(r.revenue, 2), "_b": r.branch_id, "_m": r.month})
        rows.append({"period": period, "cost_centre": centres[r.branch_id], "account": "Cost of sales", "amount_ngn": r.cost, "_b": r.branch_id, "_m": r.month})
    fin = pd.DataFrame(rows)
    bid = pick_branches(rng, 1)[0]
    mask = (fin._b == bid) & fin._m.between("2025-07", "2025-09")
    fin.loc[mask, "amount_ngn"] = (fin.loc[mask, "amount_ngn"] / 1000).round(2)
    log.add("finance", "thousands_scale", bid, "2025-07..2025-09", "amounts reported in thousands of naira")
    other = pick_branches(rng, 3, exclude=(bid,))
    month = f"{YEAR}-{int(rng.integers(2, 12)):02d}"
    dup = fin[(fin._b == other[0]) & (fin._m == month) & (fin.account == "Sales revenue")]
    fin = pd.concat([fin, dup])
    log.add("finance", "double_counted", other[0], month, "sales revenue posted twice")
    for b in other[1:]:
        month = f"{YEAR}-{int(rng.integers(2, 12)):02d}"
        fin = fin[~((fin._b == b) & (fin._m == month) & (fin.account == "Sales revenue"))]
        log.add("finance", "missing_posting", b, month, "sales revenue not posted")
    fin = fin.sort_values(["_m", "cost_centre", "account"], kind="stable")
    return fin.drop(columns=["_b", "_m"]).reset_index(drop=True), truth_month


CUSTOMER_FIRST = ["Harbour", "Lagoon", "Sahel", "Savanna", "Atlantic", "Crown", "Meridian", "Bluewater", "Trident", "Palmgrove",
                  "Rivercrest", "Highland"]
CUSTOMER_LAST = ["Logistics", "Haulage", "Transport", "Freight", "Construction", "Farms"]


def phone_format(digits, style):
    local = "0" + digits[3:]
    return [f"+{digits}", f"{local[:4]} {local[4:7]} {local[7:]}", f"+234 {digits[3:6]} {digits[6:9]} {digits[9:]}", f"{digits[3:6]}-{digits[6:9]}-{digits[9:]}"][style]


def name_variant(name):
    if name.endswith(" Ltd"):
        return name[:-4].upper() + " LIMITED"
    return name.replace(" Limited", " Ltd.").lower().title()


def make_crm(rng, log):
    masters = []
    for i in range(60):
        masters.append({"master_id": f"C{i + 1:03d}",
                        "name": f"{CUSTOMER_FIRST[i % 12]} {CUSTOMER_LAST[i // 12]} " + ("Ltd" if i % 2 == 0 else "Limited"),
                        "branch_id": BRANCHES[i % 12][0], "phone": "23480" + str(int(rng.integers(10000000, 99999999))),
                        "credit_limit_ngn": int(rng.choice([500000, 1000000, 2500000, 5000000]))})
    master = pd.DataFrame(masters)
    records, crm_map = [], []
    for i, m in master.iterrows():
        records.append({"crm_id": f"CRM-{len(records) + 1:04d}", "customer_name": m["name"], "branch": crm_branch(BRANCHES[i % 12]),
                        "phone": phone_format(m.phone, 0), "email": f"accounts@{slug(m['name'])}.example" if i % 5 else "",
                        "credit_limit_ngn": m.credit_limit_ngn})
        crm_map.append({"crm_id": records[-1]["crm_id"], "master_id": m.master_id})
    for i in rng.choice(len(master), size=8, replace=False):
        m = master.loc[i]
        other = BRANCHES[(int(i) + 1) % 12] if i % 2 else BRANCHES[int(i) % 12]
        records.append({"crm_id": f"CRM-{len(records) + 1:04d}", "customer_name": name_variant(m["name"]), "branch": crm_branch(other),
                        "phone": phone_format(m.phone, int(rng.integers(1, 4))), "email": "", "credit_limit_ngn": m.credit_limit_ngn})
        crm_map.append({"crm_id": records[-1]["crm_id"], "master_id": m.master_id})
        log.add("crm", "duplicate_customer", m.branch_id, records[-1]["crm_id"], f"same customer as {crm_map[int(i)]['crm_id']}, name and phone spelt differently")
    crm = pd.DataFrame(records)
    for i in rng.choice(len(crm), size=4, replace=False):
        crm.loc[i, "phone"] = re.sub(r"\D", "", crm.loc[i, "phone"])[-8:]
        log.add("crm", "bad_phone", "", crm.loc[i, "crm_id"], "phone number too short")
    return crm, master, pd.DataFrame(crm_map)


def generate(out=OUT, reference=REFERENCE, seed=42):
    if not Path(reference).exists():
        raise FileNotFoundError(f"{reference} not found. Copy pms_state_monthly.csv from the first project's data\\clean folder.")
    rng = np.random.default_rng(seed)
    log = Log()
    by_state, by_month, overall = reference_prices(reference)
    truth = make_truth_sales(rng, by_state, by_month, overall)
    pos = make_pos(truth, rng, log)
    inv, truth_inv = make_inventory(truth, rng, log)
    fin, truth_month = make_finance(truth, rng, log)
    crm, customer_master, crm_map = make_crm(rng, log)
    out = Path(out)
    write_pos(pos, out / "raw" / "pos")
    write_inventory(inv, out / "raw" / "inventory")
    (out / "raw" / "finance").mkdir(parents=True, exist_ok=True)
    fin.to_csv(out / "raw" / "finance" / "finance_ledger_2025.csv", index=False)
    (out / "raw" / "crm").mkdir(parents=True, exist_ok=True)
    crm.to_csv(out / "raw" / "crm" / "crm_customers.csv", index=False)
    t = out / "_truth"
    t.mkdir(parents=True, exist_ok=True)
    pd.DataFrame(BRANCHES, columns=["branch_id", "branch_name", "state", "avg_daily_petrol_litres"]).assign(
        depot_code=[depot_code(b) for b in BRANCHES]).to_csv(t / "branch_master.csv", index=False)
    customer_master.to_csv(t / "customer_master.csv", index=False)
    crm_map.to_csv(t / "crm_customer_map.csv", index=False)
    truth_month.to_csv(t / "branch_month_truth.csv", index=False)
    truth_inv.to_csv(t / "inventory_truth.csv", index=False)
    log.frame().to_csv(t / "defects_injected.csv", index=False)
    return {"pos_rows": len(pos), "inventory_rows": len(inv), "finance_rows": len(fin), "crm_rows": len(crm), "defects": log.frame()}


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--seed", type=int, default=42)
    args = parser.parse_args()
    try:
        result = generate(seed=args.seed)
    except FileNotFoundError as error:
        print(error)
        return 1
    print(f"POS rows: {result['pos_rows']} in 12 files (3 layouts)")
    print(f"Inventory rows: {result['inventory_rows']} in 12 depot sheets")
    print(f"Finance rows: {result['finance_rows']}")
    print(f"CRM rows: {result['crm_rows']}")
    print("\nDefects planted (listed in data/_truth/defects_injected.csv):")
    print(result["defects"].groupby(["system", "defect_type"]).size().to_string())
    return 0


if __name__ == "__main__":
    sys.exit(main())
