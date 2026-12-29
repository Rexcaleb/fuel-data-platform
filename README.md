# Fuel distribution data platform

Branches and departments keep their data in separate systems, each with its own names, ids and formats. Reports
disagree, and nobody can say which number is right. This project builds the layer that joins them: a central
PostgreSQL warehouse, automatic reconciliation between systems, data quality checks that are scored against a known
answer key, and one trusted Power BI dashboard.

**Result:** 4 disconnected systems joined into 15 warehouse tables. 32 of 32 planted defects found, 0 false alarms,
20 automated tests passing.

## Dashboard

**Overview.** 129.59M litres, 145.06bn naira revenue, and 38 quality findings across 12 branches. Litres by month and
branch, and the company pump price against the NBS national petrol price and Brent crude.

![Overview](docs/overview.png)

**Reconciliation.** Every branch and month is checked: POS litres against stock records, POS revenue against the finance
ledger. 144 branch-months checked, and the table lists every one that disagrees.

![Reconciliation](docs/reconciliation.png)

**Data quality.** What was found, by type and system, and the score: of the defects planted, how many the checks caught.

![Data quality](docs/data_quality.png)

## How it fits together

```mermaid
flowchart LR
    A[POS sales<br/>12 CSV files] --> S[Staging]
    B[Inventory<br/>Excel, sheet per depot] --> S
    C[Finance ledger<br/>CSV] --> S
    D[CRM customers<br/>CSV] --> S
    R[Real reference data<br/>NBS prices, Brent, NUPRC] --> M
    S --> T[Clean and match<br/>one branch master]
    T --> M[(PostgreSQL warehouse<br/>15 tables)]
    T --> Q[Reconciliation and<br/>quality findings]
    Q --> M
    M --> P[Power BI dashboard]
    K[Answer key<br/>planted defects] -.scores.-> Q
```

## The company and its systems

Kestrel Fuel Distribution is **fictional**. It has 12 branches in 11 Nigerian states and four disconnected systems:

| System | Format | Why it is hard to join |
|---|---|---|
| POS sales | 12 CSV files, 3 layouts | different column names, date formats, product names and branch spellings |
| Inventory | Excel, one sheet per depot | depot codes instead of branch ids; a month is sometimes missing |
| Finance ledger | CSV | free-text cost centres; one branch reports in thousands of naira |
| CRM | CSV | the same customer appears twice with different names and phone formats |

**Real data used:** the pump price each branch charges follows the Nigeria National Bureau of Statistics (NBS) state
petrol price for that month (2025). The dashboard also compares it with Brent (EIA) and national production (NUPRC).
Litres sold, stock, finance and customers are synthetic, because a real company's internal data is private.
NUPRC publishes national figures, not branch data, so it is context rather than the company's own records.

Every mistake planted is written to `data/_truth/defects_injected.csv` (an answer key). The pipeline never reads it.
It is only used at the end to score the quality checks.

## What the warehouse does

- **One branch master** (`data/reference/branch_master.csv`). Names from POS, depot codes, cost centres and the CRM are all
  matched to one branch id.
- **Cleaning with a record of every decision.** Duplicates are removed, impossible sales are left out, a mistyped price is
  replaced by the branch's monthly median. Each action is a row in `dq_findings`.
- **Customer matching.** CRM records that share a cleaned name or phone number become one customer.
- **Reconciliation.** `recon_branch_month` compares POS litres with stock records (1.5% tolerance) and POS revenue with the
  finance ledger (3% tolerance), per branch and month, and gives each a status.
- **Scoring.** The checks are scored against the answer key: how many planted defects were found, and how many false alarms.

## Testing the checks honestly

Scoring checks against defects the author planted proves little, because the same person wrote both. So
`inject_unseen_defect.py` plants a defect the checks were not written for: for five days, rows in one branch's sales
file carry another branch's label.

- **Before the fix:** 31 of 32 planted defects found (96.9%), and one false alarm, because the missing days in the branch
  that lost the rows looked like an outage. Only cross-system symptoms (litres 17% low in one branch, 11% high in
  another) hinted that something was wrong.
- **After the fix:** each row's label is compared with the branch the file belongs to. All 32 found, no false alarms,
  and the rows are moved back to the right branch.

Lesson: a check that passes its own test is not proof. Plant something new and see.

## Limits

- The company data is synthetic, so the results show that the method works, not how a real company performs.
- A few defects raise more than one finding (for example a thousands-scale error), so findings (38) exceed planted
  defects (32).
- Tolerances are set by judgment and would need tuning on a real company's data.

## Setup (Windows, PowerShell)

    py -m venv .venv
    .venv\Scripts\python -m pip install -r requirements.txt

Copy `pms_state_monthly.csv` (required), and optionally `eia_prices_daily.csv` and `nuprc_national_monthly.csv`, into
`data\reference`. Then:

    .venv\Scripts\python src\generate_sources.py
    .venv\Scripts\python src\build_warehouse.py
    .venv\Scripts\python -m pytest -q tests

`build_warehouse.py --no-postgres` runs everything except the PostgreSQL load. Create a database named `fuel_platform`
and copy `.env.example` to `.env` with your `POSTGRES_PASSWORD` for the full run. To open the dashboard, open
`powerbi/fuel_platform_dashboard.pbix` in Power BI Desktop and point it at your own database.

## Tools

Python (pandas), PostgreSQL, Power BI, pytest.

## Credit

Petrol prices: Nigeria National Bureau of Statistics. Brent: US Energy Information Administration. Production:
NUPRC. All company, branch and customer names are fictional.
