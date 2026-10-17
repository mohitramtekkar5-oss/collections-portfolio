# Collections Analytics - Synthetic Portfolio Project

Work in progress. All data in this project is fully synthetic.
Parameters are illustrative, chosen to reproduce industry-typical patterns;
they are not calibrated to any real portfolio. All lenders, people and
accounts are fictional.

## Quick start (Windows, PowerShell)

```powershell
py -m pip install -r requirements.txt

# 1. Generate the synthetic data (about 30 seconds)
py -m generator.params               # validate parameters
py -m generator.generate_accounts    # agents + opening book
py -m generator.simulate_months      # April-September 2026
py -m generator.make_lender_files    # 30 messy lender Excel files

# 2. Build the database and load the agency working copy
py -m pipeline.setup_db

# 3. Run the pipeline - dry run first, then commit
py -m pipeline.run --month 2026-04
py -m pipeline.run --all --commit

# 4. Build the metric views and export them for Power BI
py -m metrics.build                  # -> output/metrics/v_*.csv

# 5. Test the pipeline and metrics against the generator's answer key
py -m pytest -q
```

## Project layout

| Folder | What it does |
|---|---|
| `generator/` | Seeded synthetic data: accounts, payments, promises, calls, visits, and messy lender files |
| `pipeline/` | Reads each lender file, cleans it, runs data-quality checks, and loads it in one guarded transaction |
| `metrics/` | SQL views for resolution, roll rates, PTP, contact rate, agent scorecards and early warning - see `metrics/definitions.md` |
| `tests/` | Grades the pipeline and metrics against the generator's answer key and hidden ground truth |
| `output/` | Generated data (not committed - recreate it with the commands above) |
| `data/`, `backups/`, `logs/` | Database, pre-load backups and run logs (not committed) |
