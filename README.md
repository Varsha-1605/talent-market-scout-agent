# Talent Market Scout Agent

**Turn a role and a location into an evidence-backed talent market brief you can hand to a client.**

[Overview](#overview) · [Links](#links) · [Features](#features) · [Architecture](#architecture) · [Sample output](#sample-output) · [Getting started](#getting-started) · [How to run](#how-to-run) · [Deployment](#deployment) · [Requirements checklist](#requirements-checklist) · [Known limitations](#known-limitations) · [What's next](#whats-next)

## Overview

Clients ask a customer success manager (CSM) the same questions before every hiring campaign: how competitive is this role in this location, what should we pay, and which skills should the job ad lead with? Answering by hand takes hours per role, and the answer is rarely backed by evidence anyone can check.

This agent is built for that CSM. Give it a role and a location. It asks for what is missing, shows you its search plan, reads real job postings and writes a short brief with:

- a summary of the market
- a hiring outlook: **Favourable**, **Competitive** or **Hard to fill**
- a suggested job title, salary band and lead skills
- key insights, each tagged **High**, **Medium** or **Low** confidence with the count behind it
- a plain list of what the data cannot tell you

## Links

| | |
|---|---|
| Live app | <http://16.4.130.82> |
| Demo walkthrough (2–3 minutes) | [Watch on Google Drive](https://drive.google.com/file/d/1JZhkkF0jZac-s7OVA3VLl9WYHw7ahdrH/view?usp=drive_link) |
| Live agent demo | [Watch on Google Drive](https://drive.google.com/file/d/1RzlL1vJv2C_qHWFKqBCL8mdyoUIr2Is3/view?usp=drive_link) |
| Write-up | [WRITEUP.md](WRITEUP.md) |

## Features

- **Asks before guessing:** a vague request such as "Engineer, Texas" gets up to three short questions.
- **You approve the plan:** edit job titles, location, date range or size before anything is fetched. The searches stay within it.
- **Real postings:** data comes from the Adzuna jobs API, with repeated ads counted once.
- **Parallel analysis:** up to 500 postings, read in batches of 50 at the same time.
- **A structured brief:** Markdown and JSON, with a confidence tag on every insight.
- **Remembers preferences:** currency, default location and seniority.
- **Web page and command line:** both handle the two pauses.
- **Survives restarts:** with Postgres, a paused run can be picked up later.
- **Deploys itself:** every push to `main` is checked, built into a Docker image and released to AWS EC2.

## Architecture

```mermaid
flowchart TD
    A[Hiring request] --> B{Clear enough?}
    B -- no --> C[Pause: clarifying questions]
    B -- yes --> D[Plan the search]
    C --> D
    D --> E[Pause: approve the plan]
    E --> F[Fetch postings]
    F --> G{Enough?}
    G -- "no, up to twice" --> H[Broaden the search]
    H --> F
    G -- "yes, or no retries left" --> I[Analyse postings in parallel]
    I --> J[Decide the outlook]
    J --> K[Write the brief]
```

The agent is a LangGraph `StateGraph`. It has two `interrupt()` pauses, resumed with `Command(resume=...)`, and saves its state with a Postgres checkpointer, while preferences live in a Postgres store. Postings are analysed with a `Send` fan-out. The model reads postings and writes the text; **Python computes every number** and decides the outlook.

The full graph and every state field are in [docs/architecture.md](docs/architecture.md).

## Tech stack

| Area | Used |
|---|---|
| Language and packaging | Python 3.13, [uv](https://docs.astral.sh/uv/) |
| Agent | LangGraph, LangChain |
| Models | OpenAI `gpt-4o`, with `gpt-4o-mini` as fallback |
| Job data | [Adzuna API](https://developer.adzuna.com/) |
| Structured output | Pydantic |
| Web | FastAPI, plain HTML and JavaScript |
| Storage | Postgres on [Neon](https://neon.tech/), or memory |
| HTTP | httpx |
| Exchange rates | [Frankfurter](https://frankfurter.dev/) |
| Tracing (optional) | LangSmith |
| Packaging | Docker (two-stage build with uv), Docker Hub |
| CI/CD | GitHub Actions |
| Hosting | AWS EC2 with an Elastic IP, Docker Compose |
| Tests and checks | pytest, ruff, mypy, bandit |

## Sample output

Both samples were run with the defaults (up to 500 postings, last 30 days, cache off) and the plan approved without edits. From [the Engineer, Texas sample](samples/engineer_texas/brief.md), shortened:

> **Software Engineer, Texas** · 500 postings analysed · USD, annual
>
> **Summary.** In Texas, there are 4,034 open jobs for Software Engineers, indicating high demand. Of 500 postings, 117 (23%) disclose pay, with a median salary of $135,000 and a pay spread of 41%. Only 18 of the 232 postings that state a level (8%) are mid-level, the level you asked for.
>
> **Hiring outlook: Competitive** (High confidence). 4,034 open jobs is high demand, but the pay spread of 41% is below the 50% that counts as wide.
>
> **Recommendations**
> - **Job title:** Software Engineer, used by 373 of 500 postings (High)
> - **Salary band:** $114,000 – $169,000 a year, median $135,000, from 102 disclosed salaries (High). Most stated levels are senior, so this likely sits above mid-level pay.
> - **Lead skills:** Java, C++, .NET, C#, Python (Medium)
> - **Job ad:** show pay; only 23% of competing postings do (High)

| Sample | What it shows |
|---|---|
| [Data Analyst, Bangalore](samples/data_analyst_bangalore/brief.md) | a clear request with no questions, and how thin pay data is reported |
| [Engineer, Texas](samples/engineer_texas/brief.md) | a vague request with [three questions](samples/engineer_texas/questions.md), at full size |

## Getting started

You need:

- [uv](https://docs.astral.sh/uv/), which installs Python 3.13 if needed
- an [OpenAI API key](https://platform.openai.com/api-keys)
- a free [Adzuna app id and key](https://developer.adzuna.com/)

```bash
git clone https://github.com/Varsha-1605/talent-market-scout-agent
cd talent-market-scout-agent
uv sync
cp .env.example .env      # Windows PowerShell: Copy-Item .env.example .env
```

Fill in these keys in `.env`:

| Key | Value |
|---|---|
| `OPENAI_API_KEY` | your OpenAI key |
| `ADZUNA_APP_ID` | your Adzuna app id |
| `ADZUNA_APP_KEY` | your Adzuna app key |

> [!IMPORTANT]
> Keep your keys in `.env` only. Git ignores that file.

> [!NOTE]
> Without a `DATABASE_URL` (a Postgres connection string), the agent runs in memory: paused runs and preferences are lost when it stops. All settings are listed in [docs/architecture.md](docs/architecture.md#configuration).

## How to run

**Command line**

```bash
uv run run_agent_cli.py "Data Analyst, Bangalore"
```

Press Enter to approve the plan. The brief is saved in a new folder under `output/`.

**Web page**

```bash
uv run run_server.py
```

Open <http://127.0.0.1:8000>.

**Tests:** `uv run pytest` (no keys needed; live tests are skipped by default).

## Deployment

The live app runs on AWS EC2. Every push to `main` starts [the workflow](.github/workflows/deploy.yml):

1. **`checks`:** `ruff`, `ruff format --check`, `mypy`, `bandit` and `pytest`, using dummy keys. If any step fails, nothing is deployed.
2. **`deploy`:** builds the Docker image and pushes it to Docker Hub with two tags, `latest` and the commit hash. It then copies [`docker-compose.prod.yml`](docker-compose.prod.yml) to the server over SSH, writes `.env` there, and runs `docker compose pull` and `up -d --wait`.

| File | Purpose |
|---|---|
| `Dockerfile` | two-stage build from `uv.lock`, runs as a non-root user, health check on `/api/health` |
| `.dockerignore` | keeps `.env`, tests, docs and samples out of the image |
| `docker-compose.prod.yml` | one service, port 80 to 8000, a volume for the Adzuna and exchange-rate caches; no database container because Postgres is on Neon |

**GitHub secrets:** `DOCKER_USERNAME`, `DOCKER_PASSWORD`, `EC2_HOST`, `EC2_USER`, `EC2_SSH_KEY`, and `ENV_FILE` (the whole production `.env`).

**Server needs:** Docker with the Compose plugin, ports 22 and 80 open in the security group, and an Elastic IP so the address doesn't change.

**Roll back:** every deploy is tagged with its commit hash, so you can run `APP_IMAGE=<user>/talent-market-scout-agent:<hash> docker compose -f docker-compose.prod.yml up -d` on the server.

## Requirements checklist

| Level | Requirement | Status |
|---|---|:---:|
| Must have | LangGraph `StateGraph` with a typed state | ✓ |
| Must have | Clarifying pause with `interrupt()` and `Command(resume=...)` | ✓ |
| Must have | Checkpointer, so a paused run resumes on the same thread | ✓ |
| Must have | Conditional edges: clarify or skip, enough postings or fetch again | ✓ |
| Must have | Jobs API as a LangChain `@tool` bound to the model | ✓ |
| Must have | Structured output through Pydantic models | ✓ |
| Good to have | Web page that handles the pause | ✓ |
| Good to have | Deployed app with a link | ✓ |
| Good to have | Second pause to approve or edit the plan | ✓ |
| Good to have | Parallel batch analysis with `Send` | ✓ |
| Good to have | Retries and a fallback model for bad output | ✓ |
| Stretch | Long-term memory of preferences with a `Store` | ✓ |

## Why you can trust the numbers

- Python computes every figure from the postings or from Adzuna's market data.
- Numbers in the model's text are checked against those figures (small counts up to 10 are allowed).
- Every insight says how many postings or jobs stand behind it, and is tagged to match.
- Salary figures use only pay that employers disclosed, never Adzuna's estimates.
- One employer's repeated ad cannot set the salary band.
- Market-wide data is labelled and kept apart from the postings analysed.

## Known limitations

- Adzuna gives only the first 500 characters or so of each ad, so skills, work mode and seniority are under-counted.
- Few Indian postings disclose pay, so salary bands there are often weak or missing.
- The outlook measures demand. There is no data on how many candidates exist.
- Matching by job title can let in odd ads or miss unusual titles.
- The same job reposted under a new title counts twice.
- The model's wording can overstate what a correct number shows.
- The live app is served over plain HTTP on port 80, without HTTPS.

The full list is in [docs/architecture.md](docs/architecture.md#known-limitations).

## What's next

- A jobs source with full ad text, so skills, work mode and seniority are no longer under-counted.
- A hiring-pace signal: the share of jobs posted in the last 7 days, from an untrimmed sample.
- Talent-supply data, so "Hard to fill" can mean scarce people and not only high demand.
- Cheaper models for reading postings, once an evaluation set shows they are good enough.
- Labelled postings to measure extraction and relevance, and to calibrate the thresholds.

More in [WRITEUP.md](WRITEUP.md).

## Technical details

[docs/architecture.md](docs/architecture.md) covers the graph and state, the pauses, configuration and storage, web endpoints and run limits, data handling, the output schema, confidence and outlook rules, tracing and tests.
