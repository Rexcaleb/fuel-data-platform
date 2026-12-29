r"""Day 2: read the four systems, join them, check them, and explain every problem found.

Nothing is silently fixed. Each correction or exclusion is written to the findings table with the action taken.
The _truth folder (the answer key) is read only by score(), never by the cleaning or the checks.
"""
import re
from pathlib import Path

import numpy as np
import pandas as pd

ROOT = Path(__file__).resolve().parents[1]
RAW, REF, TRUTH = ROOT / "data" / "raw", ROOT / "data" / "reference", ROOT / "data" / "_truth"

LITRES_TOLERANCE_PCT = 1.5    # POS litres against stock records
REVENUE_TOLERANCE_PCT = 3.0   # POS revenue against the finance ledger
PRICE_OUTLIER_RATIO = 1.5     # a price this many times above or below the branch's monthly median
NBS_TOLERANCE_PCT = 8.0       # branch petrol price against the NBS state average
MIN_GAP_DAYS = 2              # days without any sales that count as an outage
STOCK_TOLERANCE = 0.001       # stock balance may be off by this share of litres issued
THOUSANDS_RATIO = 0.01        # finance revenue below this share of POS revenue means a scale error
PRODUCT_CODES = {"Petrol": "PMS", "Diesel": "AGO", "Kerosene": "DPK"}


# ---------- names and branches ----------
def norm_text(text):
    t = re.sub(r"[^a-z0-9 ]", " ", str(text).lower())
    t = re.sub(r"\b(station|branch|stn|br)\b", " ", t)
    return re.sub(r"\s+", " ", t).strip()


class BranchMatcher:
    """Maps a free-text label from any system to one branch id, or None when it is unclear."""

    def __init__(self, master):
        self.names = {norm_text(n): b for b, n in zip(master.branch_id, master.branch_name)}
        self.cache = {}

    def match(self, label):
        if label not in self.cache:
            t = norm_text(label)
            hits = {b for n, b in self.names.items() if re.search(rf"\b{re.escape(n)}\b", t)}
            self.cache[label] = next(iter(hits)) if len(hits) == 1 else None
        return self.cache[label]


class Findings:
    def __init__(self):
        self.rows = []

    def add(self, system, kind, branch_id, period, detail, action):
        self.rows.append({"system": system, "defect_type": kind, "branch_id": branch_id or "", "period": str(period),
                          "detail": detail, "action": action})

    def frame(self):
        cols = ["finding_id", "system", "defect_type", "branch_id", "period", "detail", "action"]
        if not self.rows:
            return pd.DataFrame(columns=cols)
        df = pd.DataFrame(self.rows).sort_values(["system", "defect_type", "branch_id", "period"], kind="stable").reset_index(drop=True)
        df.insert(0, "finding_id", [f"F{i + 1:03d}" for i in range(len(df))])
        return df


# ---------- staging: read each system as it is ----------
def num(series):
    return pd.to_numeric(series.astype(str).str.replace(",", "", regex=False), errors="coerce")


def read_pos_file(path):
    raw = pd.read_csv(path, dtype=str)
    first = raw.columns[0]
    if first == "date":
        f = pd.DataFrame({"date": pd.to_datetime(raw["date"], format="%Y-%m-%d"), "label": raw["branch"],
                          "product": raw["product"], "litres": num(raw["litres"]),
                          "unit_price": num(raw["unit_price"]), "amount": num(raw["amount"])})
    elif first == "Date":
        f = pd.DataFrame({"date": pd.to_datetime(raw["Date"], format="%d/%m/%Y"), "label": raw["Outlet"],
                          "product": raw["Fuel"].map(PRODUCT_CODES), "litres": num(raw["Qty (L)"]),
                          "unit_price": num(raw["Rate"]), "amount": num(raw["Total (NGN)"])})
    elif first == "trans_date":
        f = pd.DataFrame({"date": pd.to_datetime(raw["trans_date"], format="%b %d, %Y"), "label": raw["station"],
                          "product": raw["product_code"], "litres": num(raw["volume_litres"]),
                          "unit_price": num(raw["price_per_litre"]), "amount": num(raw["sales_value"])})
    else:
        raise ValueError(f"{Path(path).name}: unknown POS layout {list(raw.columns)}")
    f.insert(0, "source_file", Path(path).name)
    return f


def read_pos(folder):
    return pd.concat([read_pos_file(p) for p in sorted(Path(folder).glob("*.csv"))], ignore_index=True)


def read_inventory(path):
    sheets = pd.read_excel(path, sheet_name=None)
    frames = [s.assign(depot_code=name) for name, s in sheets.items()]
    return pd.concat(frames, ignore_index=True)[["depot_code", "month", "product", "opening_l", "receipts_l", "issued_l", "loss_l", "closing_l"]]


def read_finance(path):
    fin = pd.read_csv(path)
    fin.insert(1, "month", pd.to_datetime(fin["period"], format="%b-%y").dt.strftime("%Y-%m"))
    return fin


def read_crm(path):
    return pd.read_csv(path, dtype=str).fillna("")


# ---------- cleaning, one system at a time ----------
def runs_of_days(days):
    days = sorted(days)
    runs, start, prev = [], None, None
    for d in days:
        if start is None:
            start = prev = d
        elif (d - prev).days == 1:
            prev = d
        else:
            runs.append((start, prev))
            start = prev = d
    if start is not None:
        runs.append((start, prev))
    return runs


def clean_pos(stg, matcher, findings):
    df = stg.copy()
    df["branch_id"] = df["label"].map(matcher.match)
    for label in df.loc[df.branch_id.isna(), "label"].unique():
        findings.add("pos", "unmapped_branch", "", "", f"label '{label}' matches no branch", "rows left out")
    df = df.dropna(subset=["branch_id"])
    df = df.assign(file_branch=df["source_file"].map(lambda f: matcher.match(Path(f).stem)))
    wrong = df.file_branch.notna() & (df.branch_id != df.file_branch)
    for (owner, label_branch), part in df[wrong].groupby(["file_branch", "branch_id"]):
        for start, end in runs_of_days(set(part.date)):
            n = int(part.date.between(start, end).sum())
            findings.add("pos", "mislabelled_branch", owner, f"{start:%Y-%m-%d}..{end:%Y-%m-%d}",
                         f"{n} rows in the {owner} file are labelled as {label_branch}", "rows moved back to the branch of the file")
    df.loc[wrong, "branch_id"] = df.loc[wrong, "file_branch"]
    key = ["branch_id", "date", "product", "litres", "unit_price", "amount"]
    dup = df.duplicated(key, keep="first")
    for (bid, day), n in df[dup].groupby(["branch_id", "date"]).size().items():
        findings.add("pos", "duplicate_rows", bid, f"{day:%Y-%m-%d}", f"{n} rows exported twice", "extra copies removed")
    df = df[~dup]
    neg = df.litres <= 0
    for r in df[neg].itertuples():
        findings.add("pos", "negative_litres", r.branch_id, f"{r.date:%Y-%m-%d}", f"{r.product} sale of {r.litres:g} litres", "row left out")
    df = df[~neg].copy()
    df["month"] = df.date.dt.strftime("%Y-%m")
    median = df.groupby(["branch_id", "product", "month"]).unit_price.transform("median")
    outlier = (df.unit_price > PRICE_OUTLIER_RATIO * median) | (df.unit_price < median / PRICE_OUTLIER_RATIO)
    for idx in df.index[outlier]:
        r = df.loc[idx]
        findings.add("pos", "price_outlier", r.branch_id, f"{r.date:%Y-%m-%d}",
                     f"{r['product']} price {r.unit_price:g} against a median of {median[idx]:.2f}",
                     "price replaced by the branch-month median, revenue recalculated")
    df.loc[outlier, "unit_price"] = median[outlier]
    df.loc[outlier, "amount"] = (df.loc[outlier, "litres"] * median[outlier]).round(2)
    every_day = pd.date_range(df.date.min(), df.date.max())
    for bid, part in df.groupby("branch_id"):
        for start, end in runs_of_days(set(every_day) - set(part.date)):
            days = (end - start).days + 1
            if days >= MIN_GAP_DAYS:
                findings.add("pos", "missing_days", bid, f"{start:%Y-%m-%d}..{end:%Y-%m-%d}", f"{days} days with no sales at all",
                             "gap kept, not estimated")
    out = df.rename(columns={"amount": "revenue"})[["branch_id", "date", "month", "product", "litres", "unit_price", "revenue"]]
    return out.sort_values(["branch_id", "date", "product"]).reset_index(drop=True)


def clean_inventory(stg, master, months, findings):
    depots = dict(zip(master.depot_code, master.branch_id))
    inv = stg.copy()
    inv.insert(0, "branch_id", inv.depot_code.map(depots))
    for code in inv.loc[inv.branch_id.isna(), "depot_code"].unique():
        findings.add("inventory", "unmapped_branch", "", "", f"depot code '{code}' is not in the branch master", "rows left out")
    inv = inv.dropna(subset=["branch_id"]).copy()
    inv["balance_gap_l"] = inv.opening_l + inv.receipts_l - inv.issued_l - inv.loss_l - inv.closing_l
    inv["stock_ok"] = inv.balance_gap_l.abs() <= np.maximum(1, STOCK_TOLERANCE * inv.issued_l)
    for r in inv[~inv.stock_ok].itertuples():
        findings.add("inventory", "unreconciled_stock", r.branch_id, r.month, f"{r.product} closing stock is off by {-r.balance_gap_l:g} litres",
                     "kept, marked as not balanced")
    have = set(zip(inv.branch_id, inv.month))
    for bid in master.branch_id:
        for month in months:
            if (bid, month) not in have:
                findings.add("inventory", "missing_month", bid, month, "no stock record for the month", "reported as a gap")
    return inv.drop(columns="depot_code")


def clean_finance(stg, matcher, master, months, findings):
    fin = stg.copy()
    fin.insert(1, "branch_id", fin.cost_centre.map(matcher.match))
    for label in fin.loc[fin.branch_id.isna(), "cost_centre"].unique():
        findings.add("finance", "unmapped_branch", "", "", f"cost centre '{label}' matches no branch", "rows left out")
    fin = fin.dropna(subset=["branch_id"])
    dup = fin.duplicated(["month", "branch_id", "account", "amount_ngn"], keep="first")
    for r in fin[dup].itertuples():
        findings.add("finance", "double_counted", r.branch_id, r.month, f"{r.account} posted twice ({r.amount_ngn:,.2f})", "second posting removed")
    fin = fin[~dup]
    have = set(zip(fin.branch_id, fin.month, fin.account))
    for bid in master.branch_id:
        for month in months:
            for account in ("Sales revenue", "Cost of sales"):
                if (bid, month, account) not in have:
                    findings.add("finance", "missing_posting", bid, month, f"{account} not posted", "reported as a gap")
    wide = fin.pivot_table(index=["branch_id", "month"], columns="account", values="amount_ngn", aggfunc="sum").reset_index()
    wide.columns.name = None
    return wide.rename(columns={"Sales revenue": "finance_revenue", "Cost of sales": "finance_cost"})


def norm_name(text):
    t = re.sub(r"[^a-z0-9 ]", " ", str(text).lower())
    t = re.sub(r"\blimited\b", "ltd", t)
    return re.sub(r"\s+", " ", t).strip()


def norm_phone(text):
    digits = re.sub(r"\D", "", str(text))
    if digits.startswith("234"):
        digits = digits[3:]
    digits = digits.lstrip("0")
    return digits if len(digits) == 10 else ""


def match_customers(crm, matcher, findings):
    """Group CRM records that are the same customer (same cleaned name or same valid phone)."""
    parent = list(range(len(crm)))

    def find(i):
        while parent[i] != i:
            parent[i] = parent[parent[i]]
            i = parent[i]
        return i

    seen = {}
    names, phones = crm.customer_name.map(norm_name), crm.phone.map(norm_phone)
    for i in range(len(crm)):
        for key in (("n", names.iloc[i]), ("p", phones.iloc[i])):
            if key[1] == "":
                continue
            if key in seen:
                parent[find(i)] = find(seen[key])
            else:
                seen[key] = i
    crm = crm.assign(cluster=[find(i) for i in range(len(crm))], phone_clean=phones.values, branch_id=crm.branch.map(matcher.match))
    for r in crm[crm.phone_clean == ""].itertuples():
        findings.add("crm", "bad_phone", r.branch_id, r.crm_id, f"phone '{r.phone}' is not a valid 10-digit number", "kept, phone left blank")
    keys, members = {}, {}
    for cluster, part in crm.groupby("cluster", sort=False):
        first = part.sort_values("crm_id").iloc[0]
        keys[cluster] = f"CUST-{len(keys) + 1:03d}"
        members[cluster] = first
        for r in part.sort_values("crm_id").iloc[1:].itertuples():
            findings.add("crm", "duplicate_customer", r.branch_id, r.crm_id, f"same customer as {first.crm_id}", "merged into one customer")
    crm["customer_key"] = crm.cluster.map(keys)
    dim = pd.DataFrame([{"customer_key": keys[c], "customer_name": m.customer_name, "branch_id": m.branch_id,
                         "phone": crm.loc[crm.cluster == c, "phone_clean"].replace("", np.nan).dropna().head(1).squeeze() if (crm.cluster == c).any() and crm.loc[crm.cluster == c, "phone_clean"].ne("").any() else "",
                         "credit_limit_ngn": m.credit_limit_ngn, "crm_records": int((crm.cluster == c).sum())}
                        for c, m in members.items()])
    dim["credit_limit_ngn"] = pd.to_numeric(dim.credit_limit_ngn)
    return dim, crm[["crm_id", "customer_key"]]


# ---------- reconciliation across systems ----------
def reconcile(pos, inv, fin, master, months, findings):
    grid = pd.MultiIndex.from_product([master.branch_id, months], names=["branch_id", "month"]).to_frame(index=False)
    p = pos.groupby(["branch_id", "month"]).agg(pos_litres=("litres", "sum"), pos_revenue=("revenue", "sum")).reset_index()
    i = inv.groupby(["branch_id", "month"]).issued_l.sum().rename("inventory_issued_litres").reset_index()
    r = grid.merge(p, how="left").merge(i, how="left").merge(fin, how="left")
    r["litres_gap_pct"] = ((r.pos_litres - r.inventory_issued_litres) / r.inventory_issued_litres * 100).round(2)
    r["revenue_gap_pct"] = ((r.finance_revenue - r.pos_revenue) / r.pos_revenue * 100).round(2)
    statuses = []
    for row in r.itertuples():
        s = []
        if pd.isna(row.inventory_issued_litres):
            s.append("no_inventory_record")
        elif abs(row.litres_gap_pct) > LITRES_TOLERANCE_PCT:
            s.append("litres_mismatch")
            findings.add("cross_system", "litres_mismatch", row.branch_id, row.month,
                         f"POS litres are {row.litres_gap_pct:+.1f}% against stock records", "flagged, not adjusted")
        if pd.isna(row.finance_revenue):
            s.append("no_finance_posting")
        elif row.finance_revenue < THOUSANDS_RATIO * row.pos_revenue:
            s.append("finance_in_thousands")
            findings.add("finance", "thousands_scale", row.branch_id, row.month,
                         f"ledger revenue is {row.finance_revenue / row.pos_revenue * 100:.2f}% of POS revenue", "flagged, amount not rescaled")
        elif abs(row.revenue_gap_pct) > REVENUE_TOLERANCE_PCT:
            s.append("revenue_mismatch")
            findings.add("cross_system", "revenue_mismatch", row.branch_id, row.month,
                         f"ledger revenue is {row.revenue_gap_pct:+.1f}% against POS revenue", "flagged, not adjusted")
        statuses.append(", ".join(s) if s else "ok")
    r["status"] = statuses
    return r


def check_prices_against_nbs(pos, ref_path, master, findings):
    ref = pd.read_csv(ref_path)
    ref["month"] = pd.to_datetime(ref["month"]).dt.strftime("%Y-%m")
    nbs = ref.groupby(["state", "month"]).price_ngn_litre.mean().rename("nbs_state_price").reset_index()
    pms = pos[pos["product"] == "PMS"].copy()
    pms["revenue_l"] = pms.litres * pms.unit_price
    m = pms.groupby(["branch_id", "month"]).agg(l=("litres", "sum"), v=("revenue_l", "sum")).reset_index()
    m["branch_pms_price"] = m.v / m.l
    m = m.merge(master[["branch_id", "state"]]).merge(nbs, on=["state", "month"], how="left")
    m["gap_pct"] = ((m.branch_pms_price - m.nbs_state_price) / m.nbs_state_price * 100).round(2)
    for r in m[m.gap_pct.abs() > NBS_TOLERANCE_PCT].itertuples():
        findings.add("pos", "price_vs_nbs", r.branch_id, r.month, f"branch petrol price is {r.gap_pct:+.1f}% against the NBS state average", "flagged")
    return m[["branch_id", "month", "branch_pms_price", "nbs_state_price", "gap_pct"]].round(2)


def market_context(pos, ref_dir):
    """Company volume and price next to Brent, national production and NBS prices, where those files exist."""
    ref_dir = Path(ref_dir)
    p = pos.assign(value=pos.litres * pos.unit_price)
    out = p.groupby("month").agg(company_litres=("litres", "sum"), v=("value", "sum")).reset_index()
    out["company_avg_price_ngn"] = (out.v / out.company_litres).round(2)
    out = out.drop(columns="v")
    nbs = ref_dir / "pms_state_monthly.csv"
    if nbs.exists():
        n = pd.read_csv(nbs)
        n["month"] = pd.to_datetime(n["month"]).dt.strftime("%Y-%m")
        out = out.merge(n.groupby("month").price_ngn_litre.mean().round(2).rename("nbs_national_pms_price_ngn").reset_index(), how="left")
    eia = ref_dir / "eia_prices_daily.csv"
    if eia.exists():
        e = pd.read_csv(eia)
        e = e[e["name"] == "brent"].assign(month=lambda d: pd.to_datetime(d["date"]).dt.strftime("%Y-%m"))
        out = out.merge(e.groupby("month").value.mean().round(2).rename("brent_avg_usd").reset_index(), how="left")
    nuprc = ref_dir / "nuprc_national_monthly.csv"
    if nuprc.exists():
        u = pd.read_csv(nuprc)
        u["month"] = pd.to_datetime(u["month"]).dt.strftime("%Y-%m")
        out = out.merge(u[["month", "oil_condensate_bpd", "deferred_bpd"]].rename(
            columns={"oil_condensate_bpd": "nuprc_oil_condensate_bpd", "deferred_bpd": "nuprc_deferred_bpd"}), how="left")
    return out


# ---------- scoring against the answer key ----------
def span(period):
    p = str(period)
    try:
        if ".." in p:
            a, b = p.split("..")
            end = pd.Timestamp(b) + (pd.offsets.MonthEnd(0) if len(b) == 7 else pd.Timedelta(0))
            return pd.Timestamp(a), end
        start = pd.Timestamp(p)
        return start, start + (pd.offsets.MonthEnd(0) if len(p) == 7 else pd.Timedelta(0))
    except (ValueError, TypeError):
        return None


def same_event(finding, defect):
    if finding.system != defect.system or finding.defect_type != defect.defect_type:
        return False
    if defect.system != "crm" and str(defect.branch_id) not in ("", "nan") and finding.branch_id != defect.branch_id:
        return False
    a, b = span(finding.period), span(defect.period)
    if a is None or b is None:
        return str(finding.period) == str(defect.period)
    return a[0] <= b[1] and b[0] <= a[1]


def score(findings, truth_dir=TRUTH):
    path = Path(truth_dir) / "defects_injected.csv"
    if not path.exists():
        return None
    defects = pd.read_csv(path, dtype=str).fillna("")
    scored = findings[findings.defect_type.isin(set(defects.defect_type))]
    caught = [any(same_event(f, d) for f in scored.itertuples()) for d in defects.itertuples()]
    real = [any(same_event(f, d) for d in defects.itertuples()) for f in scored.itertuples()]
    defects = defects.assign(caught=caught)
    scored = scored.assign(real=real)
    rows = []
    for kind, part in defects.groupby("defect_type"):
        f = scored[scored.defect_type == kind]
        rows.append({"defect_type": kind, "planted": len(part), "caught": int(part.caught.sum()),
                     "recall_pct": round(part.caught.mean() * 100, 1), "findings": len(f), "false_alarms": int((~f.real).sum())})
    total = {"defect_type": "ALL", "planted": len(defects), "caught": int(defects.caught.sum()),
             "recall_pct": round(defects.caught.mean() * 100, 1), "findings": len(scored), "false_alarms": int((~scored.real).sum())}
    return pd.DataFrame(rows + [total])


# ---------- everything together ----------
def build(raw=RAW, ref=REF, truth=TRUTH):
    raw, ref = Path(raw), Path(ref)
    master = pd.read_csv(ref / "branch_master.csv")
    matcher, findings = BranchMatcher(master), Findings()
    stg_pos = read_pos(raw / "pos")
    stg_inv = read_inventory(raw / "inventory" / "depot_inventory.xlsx")
    stg_fin = read_finance(raw / "finance" / "finance_ledger_2025.csv")
    stg_crm = read_crm(raw / "crm" / "crm_customers.csv")
    pos = clean_pos(stg_pos, matcher, findings)
    months = sorted(pos.month.unique())
    inv = clean_inventory(stg_inv, master, months, findings)
    fin = clean_finance(stg_fin, matcher, master, months, findings)
    dim_customer, customer_map = match_customers(stg_crm, matcher, findings)
    recon = reconcile(pos, inv, fin, master, months, findings)
    price_check = check_prices_against_nbs(pos, ref / "pms_state_monthly.csv", master, findings)
    tables = {
        "stg_pos": stg_pos, "stg_inventory": stg_inv, "stg_finance": stg_fin, "stg_crm": stg_crm,
        "dim_branch": master, "dim_customer": dim_customer, "customer_map": customer_map,
        "fact_sales_daily": pos, "fact_inventory_monthly": inv, "fact_finance_monthly": fin,
        "recon_branch_month": recon, "price_vs_nbs": price_check, "market_context_monthly": market_context(pos, ref),
    }
    found = findings.frame()
    tables["dq_findings"] = found
    result = score(found, truth)
    if result is not None:
        tables["dq_score"] = result
    return tables
