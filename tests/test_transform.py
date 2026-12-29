import sys
from pathlib import Path

import pandas as pd

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))
import generate_sources as g
import transform as t
from test_generate_sources import fake_reference

ROOT = Path(__file__).resolve().parents[1]


def build(tmp_path, seed=1):
    ref = tmp_path / "ref"
    ref.mkdir(exist_ok=True)
    fake_reference(tmp_path).replace(ref / "pms_state_monthly.csv")
    (ref / "branch_master.csv").write_text((ROOT / "data" / "reference" / "branch_master.csv").read_text())
    g.generate(tmp_path / "data", ref / "pms_state_monthly.csv", seed)
    return t.build(tmp_path / "data" / "raw", ref, tmp_path / "data" / "_truth")


def test_branch_master_file_matches_the_generator():
    master = pd.read_csv(ROOT / "data" / "reference" / "branch_master.csv")
    assert list(master.branch_id) == [b[0] for b in g.BRANCHES]
    assert list(master.depot_code) == [g.depot_code(b) for b in g.BRANCHES]


def test_every_label_style_maps_to_its_branch():
    master = pd.read_csv(ROOT / "data" / "reference" / "branch_master.csv")
    m = t.BranchMatcher(master)
    for i, b in enumerate(g.BRANCHES):
        for label in g.pos_labels(b) + [g.cost_centre(i, b), g.crm_branch(b)]:
            assert m.match(label) == b[0], label
    assert m.match("Somewhere Else") is None


def test_phone_and_name_normalisation():
    assert t.norm_phone("+2348012345678") == t.norm_phone("0801 234 5678") == t.norm_phone("801-234-5678") == "8012345678"
    assert t.norm_phone("12345678") == ""
    assert t.norm_name("HARBOUR LOGISTICS LIMITED") == t.norm_name("Harbour Logistics Ltd.")


import pytest


@pytest.mark.parametrize("seed", [1, 2, 3, 42])
def test_every_planted_defect_is_found_with_no_false_alarms(tmp_path, seed):
    tables = build(tmp_path, seed)
    score = tables["dq_score"].set_index("defect_type")
    assert score.loc["ALL", "planted"] == 31
    assert score.loc["ALL", "caught"] == 31, score
    assert score.loc["ALL", "false_alarms"] == 0, score


def test_warehouse_tables_are_clean(tmp_path):
    tables = build(tmp_path)
    sales = tables["fact_sales_daily"]
    assert not sales.duplicated(["branch_id", "date", "product"]).any()
    assert (sales.litres > 0).all()
    assert sales.unit_price.max() < 2 * sales.unit_price.median()
    assert len(tables["dim_customer"]) == 60
    assert tables["customer_map"].crm_id.is_unique and len(tables["customer_map"]) == 68
    recon = tables["recon_branch_month"]
    assert len(recon) == 12 * 12
    assert "finance_in_thousands" in " ".join(recon.status)
    assert (recon.status == "ok").sum() > 100
    assert tables["market_context_monthly"].shape[0] == 12


def test_findings_say_what_was_done(tmp_path):
    findings = build(tmp_path)["dq_findings"]
    assert findings.finding_id.is_unique and findings.action.ne("").all()
    row = findings[findings.defect_type == "price_outlier"].iloc[0]
    assert "median" in row.action


def test_score_is_skipped_without_the_answer_key(tmp_path):
    assert t.score(pd.DataFrame(columns=["system", "defect_type", "branch_id", "period"]), tmp_path / "missing") is None


def test_rows_with_another_branchs_label_are_found_and_moved_back(tmp_path):
    import inject_unseen_defect as inj
    ref = tmp_path / "ref"
    ref.mkdir()
    fake_reference(tmp_path).replace(ref / "pms_state_monthly.csv")
    (ref / "branch_master.csv").write_text((ROOT / "data" / "reference" / "branch_master.csv").read_text())
    g.generate(tmp_path / "data", ref / "pms_state_monthly.csv", 42)
    planted = inj.inject(tmp_path / "data" / "raw", tmp_path / "data" / "_truth")
    assert planted["branch_id"] == "B08" and planted["period"] == "2025-04-14..2025-04-18"
    tables = t.build(tmp_path / "data" / "raw", ref, tmp_path / "data" / "_truth")
    score = tables["dq_score"].set_index("defect_type")
    assert score.loc["mislabelled_branch", "caught"] == 1
    assert score.loc["ALL", "planted"] == 32 and score.loc["ALL", "caught"] == 32 and score.loc["ALL", "false_alarms"] == 0
    sales = tables["fact_sales_daily"]
    april = sales[(sales.branch_id == "B08") & (sales.date.between("2025-04-14", "2025-04-18"))]
    assert april.date.nunique() == 5  # the days are back in Enugu's books
    try:
        inj.inject(tmp_path / "data" / "raw", tmp_path / "data" / "_truth")
    except ValueError as error:
        assert "already planted" in str(error)
    else:
        raise AssertionError("a second injection should be refused")
