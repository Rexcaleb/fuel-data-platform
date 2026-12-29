r"""Day 3: plant one defect that the quality checks were not written for.

Run:  .venv\Scripts\python src\inject_unseen_defect.py

For five days, some rows in one branch's POS file carry the label of a different branch (a typical copy-and-paste or
export-template mistake). The defect is added to the answer key in data\_truth\defects_injected.csv, so the score shows
whether the checks notice it. To undo it, run generate_sources.py again.
"""
import sys
from pathlib import Path

import pandas as pd

import generate_sources as g

ROOT = Path(__file__).resolve().parents[1]
LAYOUTS = {"date": ("branch", "%Y-%m-%d"), "Date": ("Outlet", "%d/%m/%Y"), "trans_date": ("station", "%b %d, %Y")}


def inject(raw=ROOT / "data" / "raw", truth=ROOT / "data" / "_truth", victim="pos_enugu.csv", wrong="Warri",
           start="2025-04-14", days=5):
    key = truth / "defects_injected.csv"
    log = pd.read_csv(key, dtype=str).fillna("")
    if (log.defect_type == "mislabelled_branch").any():
        raise ValueError("The defect is already planted. Run generate_sources.py to start again.")
    path = Path(raw) / "pos" / victim
    df = pd.read_csv(path, dtype=str)
    first = df.columns[0]
    label_col, fmt = LAYOUTS[first]
    when = pd.to_datetime(df[first], format=fmt)
    end = pd.Timestamp(start) + pd.Timedelta(days=days - 1)
    mask = when.between(pd.Timestamp(start), end)
    wrong_branch = next(b for b in g.BRANCHES if b[1] == wrong)
    owner = next(b for b in g.BRANCHES if g.slug(b[1]) == victim[len("pos_"):-len(".csv")])
    df.loc[mask, label_col] = g.pos_labels(wrong_branch)[0]
    df.to_csv(path, index=False)
    new = {"defect_id": f"D{len(log) + 1:03d}", "system": "pos", "defect_type": "mislabelled_branch", "branch_id": owner[0],
           "period": f"{when[mask].min():%Y-%m-%d}..{when[mask].max():%Y-%m-%d}",
           "detail": f"{int(mask.sum())} rows in the {owner[1]} file are labelled {wrong}"}
    pd.concat([log, pd.DataFrame([new])]).to_csv(key, index=False)
    return new


def main():
    try:
        new = inject()
    except (FileNotFoundError, ValueError) as error:
        print(error)
        return 1
    print(f"Planted {new['defect_id']}: {new['detail']} ({new['period']}).")
    print("Now run build_warehouse.py --no-postgres and look at the score.")
    return 0


if __name__ == "__main__":
    sys.exit(main())
