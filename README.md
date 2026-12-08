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

1. Copy `.env.example` to `.env` and adjust local values as needed.
2. Bring up PostgreSQL and load the project schema from `db/`.
3. Run the FastAPI backend and Streamlit reporting surface.
4. Train or load the churn model from `ml/`, then explore SHAP explanations.
5. Use the guardrailed AI analyst against approved warehouse views only.

## Safety notes

- Never commit real `.env` files or production secrets.
- Use `.env.example` as the only checked-in environment template.
- Treat the AI analyst as read-only over approved datasets with explicit guardrails.

## License

MIT — see `LICENSE`.
