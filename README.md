# Hokie Rec

Hokie Rec is a web application for managing intramural sports leagues. Players can find leagues, form teams, manage rosters, and follow their games. Officials can manage assignments and report results, while administrators can organize leagues, schedules, and users.

The project was created for a database course and uses fictional data for its local demonstration.

## Features

- **Accounts:** Sign up, sign in, sign out, edit a profile, and change a password. Administrators can create player, official, and administrator accounts.
- **Leagues and teams:** Browse leagues and registration status, register a team, invite players, manage a roster, and follow team membership and games.
- **Scheduling:** View games and scores. Administrators can create individual games, generate regular-season schedules, manage games, and assign officials.
- **Officials and results:** Accept or decline assignments, submit game results or forfeits, and view result history. Corrections preserve earlier reports.
- **Playoffs and incidents:** Generate and manage eligible playoff brackets, advance winners, file incident reports, and review incidents.
- **Reports:** View league standings and participation summaries based on current application data.
- **Ask Hokie Rec:** Signed-in users ask a question in plain English; an LLM (VT ARC) writes a read-only SQL query, and the app shows the query and its results.

## Screenshots

<!-- Add screenshots to docs/screenshots/ and replace these placeholders with Markdown image links. -->

### Home

![Home page](docs/screenshots/home-screen.png)

### Leagues

![League screen with sport and term filters](docs/screenshots/leagues-page.png)

### Teams

![Teams Page](docs/screenshots/teams-page.png)

### Schedule Page

![Schedule Page](docs/screenshots/schedule-page.png)

### Admin Page

![Admin Page showing creation of employee accounts](docs/screenshots/admin-page.png)

### Ask Hokie Rec

![Ask page showing a question, the generated SQL and its results](docs/screenshots/ask-results.jpg)

### Reports

![Reports screen showing standings](docs/screenshots/reports.png)

## Technology

| Layer          | Technologies                                                      |
| -------------- | ----------------------------------------------------------------- |
| Frontend       | React, TypeScript, Vite                                           |
| Backend        | Python, FastAPI, psycopg                                          |
| Database       | PostgreSQL 17, Docker Compose                                     |
| Authentication | Server-side sessions and Argon2 password hashing through `pwdlib` |

## Local setup

### Prerequisites

- Python and `pip`
- Node.js and npm
- Docker with Docker Compose

The following commands use PowerShell and start in the project root. On macOS or Linux, use the equivalent commands for copying `.env.example` and activating the virtual environment.

### 1. Configure the environment

```powershell
Copy-Item .env.example .env
```

The example configuration is for local development. The database password in `DATABASE_URL` must match `POSTGRES_PASSWORD`. The default frontend origin is `http://localhost:5173`.

For Ask Hokie Rec, set `LLM_DB_PASSWORD` to any long random string (`python migrate.py` creates the read-only roles `hokierec_llm_public` and `hokierec_llm_full` with it) and put your own ARC LLM key in `ARC_LLM_API_KEY` (generate it at https://llm.arc.vt.edu under Settings > Account > API keys; ARC prohibits sharing keys). ARC only answers from the VT network or VPN.

### 2. Create the database and add sample data

Start Docker, then run:

```powershell
docker compose up -d
npm run seed
```

On a new Docker volume, PostgreSQL initializes the schema from the scripts in `db/`. Run the seed command **once on a fresh database**; it adds fictional sample data and is not intended to be rerun on the same data.

### 3. Set up and start the backend

In a terminal at the project root:

```powershell
cd backend
python -m venv .venv
.\.venv\Scripts\Activate.ps1
pip install -r requirements.txt
python migrate.py
python -m seeds.seed_demo_accounts --development
uvicorn main:app --reload
```

The backend runs at `http://localhost:8000`; interactive API documentation is available at `http://localhost:8000/docs`. The migration command updates an existing compatible database and can be rerun. On a newly initialized database, it ensures the same migrations are in place.

### 4. Set up and start the frontend

In a second terminal at the project root:

```powershell
cd frontend
npm install
npm run dev
```

Open `http://localhost:5173`. Keep both the frontend and backend terminals running while using the application.

## Demo accounts and data

The account-seeding command creates credentials for the fictional users in the sample data. The default demo password is **`hokie`**. These shared credentials are intended only for local development and demonstrations.

| Role          | Example PID | Starting point                         |
| ------------- | ----------- | -------------------------------------- |
| Player        | `simvt0001` | Teams and personal games               |
| Official      | `simvt0121` | Assignments and score entry            |
| Administrator | `simvt0133` | Administration and schedule management |

Account seeding preserves existing credentials by default, so an account whose password has already been changed may not use the default. To choose a different shared demo password when provisioning accounts, use `python -m seeds.seed_demo_accounts --development --custom-password`. Adding `--reset` replaces seeded users' passwords and revokes their sessions; it does not reset accounts created through signup.

Sample league registration windows and games have specific dates, so availability changes over time. To set up a game for trying score entry and an upcoming game for the demo player and official, run this from `backend/` with the virtual environment active:

```powershell
python -m seeds.seed_score_demo --development --upcoming
```

The command preserves existing games and results and prints the demo game information. The upcoming game must fit within the demo league's season and an available time slot.

## Grading natural-language-to-SQL prompts

The standalone evaluator, input format, setup instructions, and tests are in
[sql_grading/](./sql_grading/). Its instructions are in
[sql_grading/README.md](./sql_grading/README.md).

`sql_grading/run_prompts.py` records the Ask feature's answers to all 40 bank questions under prompts A, B and C, in the grader's input format. The design is in [docs/superpowers/specs/2026-11-30-ask-hokie-rec-design.md](docs/superpowers/specs/2026-11-30-ask-hokie-rec-design.md).
