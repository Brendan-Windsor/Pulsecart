# PulseCart

PulseCart is a self-contained full-stack Data, ML, and AI portfolio platform that takes retail-style customer activity from warehouse tables to interactive reporting, churn modeling, and a guardrailed analyst experience.

## What it demonstrates

- **PostgreSQL** as the system of record for transactional and analytical data
- **FastAPI + Streamlit reporting** for APIs and recruiter-friendly dashboards
- **XGBoost + SHAP churn ML** for predictive modeling with explainability
- **Guardrailed “Ask Your Data” AI Analyst** for safe natural-language questions over the warehouse
- **GitHub Pages interactive HTML showcase** for a public, shareable demo surface

## Repository layout

| Path | Purpose |
| --- | --- |
| `db/` | Schema, migrations, and SQL assets |
| `backend/` | FastAPI services and business logic |
| `ml/` | Churn training, evaluation, and SHAP explainability |
| `frontend/` | Streamlit apps and GitHub Pages showcase |
| `tests/` | Automated tests across data, API, ML, and UI seams |
| `docs/reports/` | Written analyses and portfolio write-ups |
| `docs/media/` | Screenshots and demo media |

## Getting started

1. Copy `.env.example` to `.env` and adjust local values if needed.
2. Create a virtualenv (`.venv`) and run `pip install -r requirements.txt`.
3. Run `docker compose up -d` (a fresh volume loads `db/schema.sql` and `db/views.sql` through `docker-entrypoint-initdb.d` as `01_schema.sql` and `02_views.sql`).
4. Seed synthetic data with `python db/seed.py`. Running it again without `--reset` skips when customers already exist. `python db/seed.py --reset` truncates the warehouse tables and reseeds.
5. Run `pytest -v`.

## Safety notes

- Never commit real `.env` files or production secrets.
- Use `.env.example` as the only checked-in environment template.
- Treat the AI analyst as read-only over approved datasets with explicit guardrails.

## License

MIT — see `LICENSE`.
