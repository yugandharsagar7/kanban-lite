# Kanban Lite

A replenishment Kanban app for a small (fictional) bakery. Each card signals
that an ingredient or supply needs restocking, and moves across the board
until it's back on the shelf.

> **Status:** v1 in progress, week [2] of a 13-week build.
> I'm building this to get hands-on with the full stack and Azure, from
> requirements to running cloud code.

## What it does (v1)

- Board with columns for each replenishment stage, e.g. [Needs reorder ->
  Ordered -> Received -> Stocked]
- Cards for each item: [name, quantity, supplier, due date]
- WIP limits per column, with a warning when a column is over its limit
- A required reason when a card is blocked
- Card history: who moved it, when, from where to where
- Filters

## Tech stack

| Layer | Now | Planned |
| --- | --- | --- |
| Back end | Python, FastAPI, SQLModel | Azure Container Apps |
| Front end | React, TypeScript, Vite, dnd-kit | Azure Static Web Apps |
| Database | SQLite (local) | Azure SQL |
| Infrastructure | - | Bicep |
| CI/CD | - | GitHub Actions with OIDC |
| Sign-in and secrets | - | Entra ID, managed identity, Key Vault |
| Monitoring | - | Application Insights |
| AI | - | Shift summary using Azure OpenAI |

## Roadmap

- [ ] v1 running locally with tests
- [ ] Containerized with Docker
- [ ] Azure infrastructure defined in Bicep
- [ ] CI/CD pipeline
- [ ] Entra ID sign-in, no passwords anywhere
- [ ] Monitoring and alerts
- [ ] AI-generated restocking summary

## Run it locally (macOS)

You need three Terminal windows: two run the servers and stay busy, and the
third is free for commands.

| Window | Folder | Command | Keep it running? |
| --- | --- | --- | --- |
| 1. API | `backend` (with `.venv` active) | `uvicorn main:app --reload` | Yes |
| 2. Front end | `frontend` | `npm run dev` | Yes |
| 3. Commands | anywhere | `pytest`, `python seed.py`, `git ...` | Free window |

Stop a server with **Ctrl + C** in its window.

**First-time setup**

```bash
# Back end
cd backend
python3.12 -m venv .venv
source .venv/bin/activate
pip install -r requirements.txt
python seed.py            # creates kanban.db with made-up demo data

# Front end
cd ../frontend
npm install
cp .env.example .env      # points the page at the API
```

**Every session**

```bash
# Window 1: the API (http://127.0.0.1:8000/docs)
cd backend
source .venv/bin/activate
uvicorn main:app --reload

# Window 2: the board (open http://localhost:5173, not 127.0.0.1)
cd frontend
npm run dev

# Window 3: tests and fresh demo data
cd backend
source .venv/bin/activate
pytest                    # back-end tests
python seed.py            # rebuilds kanban.db; dates are relative to today
cd ../frontend
npx vitest run            # front-end tests
```

New data only needs a browser refresh, not a server restart.

## Docs

- [Requirements](docs/requirements.md)
- [Learning log](docs/learning-log.md): what I built each session and what I learned