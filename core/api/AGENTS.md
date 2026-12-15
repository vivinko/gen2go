# Repository Guidelines

## Project Structure & Module Organization
- `app/`: FastAPI service code (routers, middleware, util, models). Entrypoint: `app/main.py`.
- `app/static/`: static assets served at `/static`.
- `*.http`: HTTP request examples for local/manual testing.
- `venv/`: local virtualenv (not required if you manage your own).

## Build, Test, and Development Commands
- Install API deps: `python -m venv venv && source venv/bin/activate && pip install -r app/requirements.txt`.
- Run API (dev): `uvicorn app.main:app --reload --port 8080`.
- Run API (prod-like): `gunicorn app.main:app -k uvicorn.workers.UvicornWorker --workers 2 --bind 0.0.0.0:8080`.
- Run with the full stack: see `deploy/docker-compose/` at the repository root.

## Coding Style & Naming Conventions
- Python: PEP 8, 4‑space indent, type hints preferred.
- Names: `snake_case` for variables/functions, `PascalCase` for classes, modules under `app/routers`, `app/util`.
- FastAPI: add routes in `app/routers/*.py`, mount in `app/main.py` via `app.include_router(...)`.
- Config: read via `app/config.py` (`Settings`), avoid hardcoding secrets.

## Testing Guidelines
- Manual API checks: use the `*.http` files (VS Code REST Client) or `curl`.
  Example: `curl http://localhost:8080/` → `{ "status": "OK" }`.
- Python tests: `pytest tests/` (from `core/api/`).
- Add Python tests under `tests/` if introducing complex logic; keep fast and isolated.

## Commit & Pull Request Guidelines
- Commits: concise, present tense (English or Japanese OK). Group related changes. Reference issues when applicable (e.g., `Fix: dialogflow routing (#123)`).
- PRs: include summary, motivation, screenshots/logs for API changes, and testing notes (commands or `*.http` snippets). Link issues. Keep PRs focused and small.

## Security & Configuration Tips
- Environment: all settings come from environment variables (or `app/.env`); see `app/config.py` (`Settings`) and `deploy/docker-compose/docker-compose.yml`. There is no AWS SSM / Secrets Manager lookup.
- CORS: managed by `PromptCORSMiddleware`; update allow‑origins via config.
