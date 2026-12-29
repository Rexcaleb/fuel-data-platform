import hashlib
import sys
from pathlib import Path

import pandas as pd

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))
import generate_sources as g


def fake_reference(tmp_path):
    rows = [{"state": s[2], "month": f"2025-{m:02d}-01", "price_ngn_litre": 800 + 10 * m + i}
            for i, s in enumerate(g.BRANCHES) for m in range(1, 13)]
    path = tmp_path / "pms_state_monthly.csv"
    pd.DataFrame(rows).to_csv(path, index=False)
    return path


def run(tmp_path, name="out", seed=1):
    ref = fake_reference(tmp_path)
    result = g.generate(tmp_path / name, ref, seed)
    return tmp_path / name, result


def digest(folder):
    h = hashlib.md5()
    for p in sorted(Path(folder).rglob("*.csv")):
        h.update(p.read_bytes())
    return h.hexdigest()


def test_files_are_created(tmp_path):
    out, result = run(tmp_path)
    assert len(list((out / "raw" / "pos").glob("*.csv"))) == 12
    assert (out / "raw" / "inventory" / "depot_inventory.xlsx").exists()
    assert (out / "raw" / "finance" / "finance_ledger_2025.csv").exists()
    assert (out / "raw" / "crm" / "crm_customers.csv").exists()
    assert len(pd.read_excel(out / "raw" / "inventory" / "depot_inventory.xlsx", sheet_name=None)) == 12


def test_same_seed_gives_same_files(tmp_path):
    a, _ = run(tmp_path, "a", 5)
    b, _ = run(tmp_path, "b", 5)
    assert digest(a) == digest(b)


def test_pos_layouts_differ_and_duplicates_match_the_log(tmp_path):
    out, result = run(tmp_path)
    first = pd.read_csv(out / "raw" / "pos" / "pos_ikeja.csv")
    second = pd.read_csv(out / "raw" / "pos" / "pos_apapa.csv")
    third = pd.read_csv(out / "raw" / "pos" / "pos_garki.csv")
    assert list(first.columns) != list(second.columns) != list(third.columns)
    log = result["defects"]
    logged = int((log.defect_type == "duplicate_rows").sum())
    found = 0
    for path in (out / "raw" / "pos").glob("*.csv"):
        found += int(pd.read_csv(path).duplicated().sum()) // 3
    assert found == logged == 3


def test_inventory_balances_except_where_logged(tmp_path):
    out, result = run(tmp_path)
    sheets = pd.concat(pd.read_excel(out / "raw" / "inventory" / "depot_inventory.xlsx", sheet_name=None).values())
    gap = sheets.opening_l + sheets.receipts_l - sheets.issued_l - sheets.loss_l - sheets.closing_l
    assert int((gap != 0).sum()) == int((result["defects"].defect_type == "unreconciled_stock").sum()) == 3


def test_finance_matches_truth_outside_the_logged_defects(tmp_path):
    out, result = run(tmp_path)
    fin = pd.read_csv(out / "raw" / "finance" / "finance_ledger_2025.csv")
    assert set(fin.account) == {"Sales revenue", "Cost of sales"}
    kinds = set(result["defects"][result["defects"].system == "finance"].defect_type)
    assert kinds == {"thousands_scale", "double_counted", "missing_posting"}
    truth = pd.read_csv(out / "_truth" / "branch_month_truth.csv")
    assert len(truth) == 12 * 12
    assert abs(fin[fin.account == "Sales revenue"].amount_ngn.sum() - truth.revenue.sum()) > 1  # defects change the total


def test_crm_has_the_logged_duplicates_and_bad_phones(tmp_path):
    out, result = run(tmp_path)
    crm = pd.read_csv(out / "raw" / "crm" / "crm_customers.csv", dtype=str)
    mapping = pd.read_csv(out / "_truth" / "crm_customer_map.csv")
    assert len(crm) == 68 and mapping.master_id.nunique() == 60
    assert int((result["defects"].defect_type == "bad_phone").sum()) == 4
    assert result["defects"].defect_id.is_unique


def test_missing_reference_is_a_clear_error(tmp_path):
    try:
        g.generate(tmp_path, tmp_path / "nope.csv")
    except FileNotFoundError as error:
        assert "pms_state_monthly.csv" in str(error)
    else:
        raise AssertionError("should have raised")
