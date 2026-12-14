# Architecture and technical details

How the agent works inside. For what it does and how to run it, see the [README](../README.md).

## The graph

```mermaid
flowchart TD
    START([START]) --> load_preferences --> check_request
    check_request -- unclear --> ask_clarifying_questions[ask_clarifying_questions<br/>pause 1]
    check_request -- clear --> plan_search
    check_request -- unsupported country --> finish_with_error
    ask_clarifying_questions -- resolved --> plan_search
    ask_clarifying_questions -- unsupported country --> finish_with_error
    plan_search --> review_plan[review_plan<br/>pause 2]
    review_plan -- approved --> fetch_postings
    review_plan -- cancelled --> finish_with_error
    fetch_postings -- "enough, or nothing left to try" --> compute_market_stats
    fetch_postings -- "too few, under 2 retries" --> broaden_search --> fetch_postings
    fetch_postings -- "no postings at all" --> finish_with_error
    compute_market_stats -- "Send: one per 50 postings" --> analyse_batch
    analyse_batch --> merge_batch_results --> decide_outlook --> write_brief --> END([END])
    finish_with_error --> END
```

| Node | What it does | Uses a model |
|---|---|---|
| `load_preferences` | reads saved currency, location and seniority | no |
| `check_request` | decides whether the request is specific enough | yes |
| `ask_clarifying_questions` | pause 1, then reads the answers | yes |
| `plan_search` | title variants, location, date range, target | yes |
| `review_plan` | pause 2: approve, edit or cancel the plan | no |
| `fetch_postings` | the model calls the `search_jobs` tool; Python runs the calls, removes repeats and off-title ads | yes |
| `broaden_search` | widens dates and titles, then location | yes |
| `compute_market_stats` | currency, recency, employers, Adzuna's salary histogram | no |
| `analyse_batch` | reads skills, work mode, seniority and written pay from 50 postings | yes |
| `merge_batch_results` | merges batches, groups skill names, computes pay statistics | yes (skill grouping) |
| `decide_outlook` | picks the outlook by fixed rules | no |
| `write_brief` | writes the text from a list of facts; Python checks its numbers | yes |
| `finish_with_error` | ends with a readable reason | no |

The model chooses the title and the number of pages for each `search_jobs` call. Location, country and date range always come from the plan in use (the approved plan, or the widened one after broadening); a different value from the model is replaced, and the run notes say so. The salary histogram is a fixed Python fetch, used as context only.

## Code layout

| Path in `talent_scout/` | What is there |
|---|---|
| `graph.py` | wires the steps together and ends a failed run |
| `planning/` | the request, the clarifying questions, the plan and the user's edits |
| `fetching/` | the Adzuna client, the search tool, repeated and off-title ads, broadening |
| `analysis/` | batch reading, skills, pay, market figures, exchange rates |
| `brief/` | facts, the model's text and its checks, Markdown |
| `web/` | the web app, background runs, run limits and the page |
| `brief_rules.py` | confidence tags, salary band and outlook rules |
| `database.py` | Postgres or memory storage and saved preferences |

The two commands are in the project root: `run_agent_cli.py` (command line) and `run_server.py` (web server).

## State

The graph state is `AgentState` in [`talent_scout/state.py`](../talent_scout/state.py). Values are plain dicts and lists so the checkpointer can save them. `batch_results`, `assumptions` and `notes` use a reducer (`operator.add`), so each node adds to them; every other field is replaced.

| Field | Meaning |
|---|---|
| `request` | what the user asked, as a `HiringRequest` dict: role, location, seniority, work mode, currency, cache on or off |
| `user_id` | whose saved preferences to load |
| `preferences` | saved currency, default location and seniority |
| `request_is_clear` | result of `check_request`; drives the first routing decision (`route_after_check`) |
| `clarifying_questions` | questions shown at pause 1 |
| `clarifying_answers` | the user's answers |
| `role`, `location`, `country_code`, `seniority` | the request once resolved; `country_code` is the two-letter code Adzuna uses, such as `in` or `us` |
| `search_plan` | the plan in use (title variants, location, country, days, target) |
| `approved_plan` | the plan as the user approved it (broadening may change `search_plan` later) |
| `plan_edits` | the user's edits, raw, such as `max_days_old: 30 -> 60` |
| `plan_changes` | the same edits in plain words, such as `Date range: 30 → 60 days` |
| `broaden_attempts` | 0 to 2; drives `route_after_fetch` |
| `adzuna_calls_used` | real Adzuna calls so far, checked against the per-run budget |
| `cache_hits` | responses served from the disk cache |
| `adzuna_retries` | retries after rate limits, server errors or timeouts |
| `fetch_errors` | Adzuna errors from the latest fetch |
| `postings` | relevant, de-duplicated postings across all fetches |
| `repeated_ad_ids` | ids of ads left out as repeats |
| `postings_trimmed` | true when only the newest postings were kept |
| `data_area` | the area the data covers (wider than asked after broadening) |
| `market_size` | Adzuna's count of matching jobs for the main title; empty (demand unknown) if that search gave none |
| `salary_histogram` | Adzuna's salary histogram, in local currency |
| `currency`, `currency_source` | the brief's currency (`INR` or `USD`, annual pay) and why it was chosen: request, saved preference or country default |
| `market_stats` | two separate sections: our postings, and Adzuna's market-wide data; pay is filled in by `merge_batch_results` |
| `batch_results` | one entry per analysis batch |
| `skill_counts` | top skills with posting counts and shares |
| `work_mode_shares`, `seniority_shares` | counts per category, including unknown |
| `requested_seniority_matches`, `requested_work_mode_matches` | postings matching what was asked for; empty if it was not given |
| `postings_analysed` | postings the model returned an analysis for |
| `postings_with_skills` | postings that name at least one concrete skill |
| `paused_at`, `paused_seconds` | used to leave waiting time out of the processing time |
| `run_started_at` | start time of the run (Unix time), set by `load_preferences` |
| `outlook` | label (decided in Python), confidence, and signals with value, level and source |
| `brief` | the finished brief |
| `assumptions` | defaults chosen for vague or missing answers |
| `notes` | technical log, one entry per thing that happened |
| `error` | why a run could not finish |

## The two pauses and how they resume

Both pauses call LangGraph's `interrupt()`. The state is saved by the checkpointer under a thread id, and the run continues with `Command(resume=...)` on the same thread. The paused node runs again from its first line and `interrupt()` returns what the user sent, so nothing with a side effect happens before it.

1. **Clarifying questions** (only for unclear requests): 1 to 3 questions, asked once. Resume value: a list of answers. A vague or empty answer does not trigger another round; a default is chosen and written down as an assumption.
2. **Plan review** (every run): resume value `{"approved": true, "edits": {"days": 60}}`. Editable fields: `titles`, `location`, `country`, `days` (1 to 90), `target` (10 to 500). An invalid edit is rejected on its own and the rest are applied. `"approved": false` cancels the run.

## Configuration

Settings come from `.env` (copied from `.env.example`) or from real environment variables on a server.

| Key | Needed | Meaning |
|---|---|---|
| `OPENAI_API_KEY` | required | OpenAI key |
| `ADZUNA_APP_ID`, `ADZUNA_APP_KEY` | required | Adzuna credentials |
| `MAIN_MODEL_NAME` | optional | default `gpt-4o` |
| `FAST_MODEL_NAME` | optional | fallback model, default `gpt-4o-mini` |
| `DATABASE_URL` | optional | Postgres connection string; empty means memory mode |
| `MAX_ADZUNA_CALLS_PER_RUN` | optional | default 25 |
| `USE_CACHE` | optional | default `true` |
| `MAX_RUNS_PER_IP_PER_DAY`, `MAX_RUNS_PER_DAY` | optional | web page limits, default 5 and 40 |
| `LANGSMITH_TRACING`, `LANGSMITH_API_KEY`, `LANGSMITH_PROJECT` | optional | tracing, off by default |

### Storage modes

| Mode | When | Paused runs and preferences |
|---|---|---|
| Postgres | `DATABASE_URL` is set (tested with Neon) | survive a restart; tables are created on first use |
| Memory | `DATABASE_URL` is empty | lost when the program stops; a warning is printed |

A run that is cut off in the middle of a step, not at a pause, cannot be continued in either mode.

## Command line

```bash
uv run run_agent_cli.py "Data Analyst, Bangalore"
uv run run_agent_cli.py "Engineer, Texas"
```

At the plan pause, press Enter to approve, or type edits such as `target=100` one per line and then an empty line. The brief is written to `output/<thread id>/` as `brief.json`, `brief.md` and `questions.md`.

| Option | Meaning |
|---|---|
| `--seniority`, `--work-mode`, `--currency` | optional details of the request |
| `--no-cache` | fetch fresh Adzuna data |
| `--thread-id <id>` | resume a paused run (Postgres mode) |
| `--user-id <name>` | whose preferences to use (default `cli`) |
| `--save-currency`, `--save-location`, `--save-seniority` | save a preference; the value `none` removes it |

## Web page

```bash
uv run run_server.py                  # http://127.0.0.1:8000
uv run run_server.py --host 0.0.0.0   # reachable from other machines
```

The page starts a run, shows progress, handles both pauses, shows the brief with downloads, and saves preferences. A refresh keeps your place. There are no logins: preferences are tied to an id kept in the browser.

| Endpoint | Purpose |
|---|---|
| `POST /api/runs?user_id=` | start a run |
| `GET /api/runs/{id}` | status and, at a pause, its contents |
| `POST /api/runs/{id}/answers` | resume pause 1 |
| `POST /api/runs/{id}/plan` | resume pause 2 |
| `GET /api/runs/{id}/brief.md`, `brief.json` | downloads |
| `GET` / `PUT /api/preferences?user_id=` | preferences |
| `GET /api/health` | status and storage mode |

A finished or failed run is dropped from the server's memory after 24 hours, when the next run starts or resumes. In memory mode its brief goes with it; in Postgres mode the saved state stays in the database.

### Run limits

Runs started from the web page are limited per IP address (5 a day) and in total (40 a day), counted by UTC day, to protect the API budget. The owner of a deployment can raise them with `MAX_RUNS_PER_IP_PER_DAY` and `MAX_RUNS_PER_DAY` and restart the server. The command line is not limited.

## Data handling

### Fetching, retries and cache

- At most 5 Adzuna requests at once, and at most 25 per run (one is kept for the histogram).
- Rate limits (429), server errors, timeouts and replies that are not JSON are retried twice, waiting 1 s then 2 s.
- Responses are cached in `data/adzuna_cache/` for 24 hours, keyed by the request without the credentials. Turn it off with `--no-cache`, the checkbox on the page, or `USE_CACHE=false`. A damaged cache file is ignored and the request is made again.
- If there are fewer than 30 relevant postings (or fewer than the target, when that is lower), the search is broadened at most twice: first dates and titles, then location. After that the run continues with what it has and says so, or ends with a clear message if there is nothing.

### Which postings count

- A posting is **relevant** if its title contains every word of at least one planned title ("Senior Data Analyst - SQL" matches "Data Analyst").
- Employer names are compared without case, punctuation or suffixes such as Inc., Ltd, LLC, Corporation or Pvt.

### Repeated ads

A posting is left out if it has the same Adzuna id, or the same employer and title together with either the same location or the same description text. When copies differ, one that shows pay is kept. The number collapsed is in the brief.

For pay statistics there is a second safeguard: one salary per employer and title, then one per employer and identical pay range, so one employer's repeated ad cannot set the band.

### Pay, currency and exchange rates

- All pay is annual. Hourly pay is multiplied by 2,080 and monthly pay by 12; cut-offs per currency decide which is which.
- Adzuna's own salary estimates are never used in pay statistics.
- Pay written in an ad's text is used only if the model's quote is found word for word in the ad and Python can read the figure.
- In a quote, a currency counts only as a whole word or a symbol, and a unit such as `k` or `LPA` belongs to its own number; a short number shares the other end's unit (`6-10 LPA`). Years, hours, percentages and `401k` are not read as pay.
- Currency: the one in the request, else the saved preference, else INR for India and USD elsewhere.
- Rates come from the [Frankfurter API](https://frankfurter.dev/) (European Central Bank reference rates), cached for 24 hours. If it cannot be reached, a fixed table saved in `analysis/exchange_rates.py` is used, and the brief names the source and date.

### Numbers in the text

The model writes the summary and insights from a numbered list of facts. Python checks every number in that text against the facts (counting numbers up to 10 are allowed), asks once for a rewrite if one fails, and drops or replaces what still fails.

## Output schema

`brief.json` is a `MarketBrief` Pydantic model, defined in [`talent_scout/models.py`](../talent_scout/models.py). The model writes only a smaller draft (summary, insights, action points, outlook reason); Python attaches every number, tag and recommendation.

| Field | Contents |
|---|---|
| `role`, `requested_location`, `data_area`, `data_area_note` | what was asked, and the area the data covers |
| `few_postings_note` | set when the run went on with too few postings |
| `generated_at`, `currency`, `currency_source` | when, and in which currency |
| `summary` | 2 sentences from the model, plus a seniority sentence from Python when a level was asked for |
| `outlook` | label, confidence, missing-signal note, postings, reason, signals (value, level, thresholds, source), rule |
| `recommendations` | `job_title`, `salary_band`, `lead_skills`, `action_points` |
| `insights` | text, confidence, count behind it and what the count is, sources, fact ids |
| `fetched_postings` | pay, recency, employers, skills, work mode and seniority from the postings |
| `market_wide` | Adzuna's job count and salary histogram, with what each covers |
| `exchange_rate` | rate, source and date |
| `data_limits` | what the data cannot say |
| `method` | how the brief was made: questions, plan edits (readable and raw), titles, area, counts, pay sources |
| `facts` | the numbered facts the model was allowed to use |
| `run_notes` | the full technical log |
| `run_time_seconds`, `processing_time_seconds` | with and without the time waiting for the user |

A summary that is not 2 sentences, or an outlook reason that is not 1, fails validation and is asked again. A failed structured call is tried 3 times, then on the other model.

## Confidence tags

| Tag | Postings behind the insight | Reason |
|---|---|---|
| High | 50 or more | one or two unusual ads barely move a share or a median |
| Medium | 15 to 49 | usable with a caveat |
| Low | under 15 | a quarter of the data is three ads or fewer: directional only |

- A pay insight is at most Medium when the pay spread is 50% or more: the typical figure is less reliable.
- A skill insight is at most Medium when under 20% of postings ask for the skill: the short extracts may hide the true share.
- Pay insights count disclosed salaries only. Market-wide insights count the jobs behind Adzuna's figure.

The salary band is the middle 50% of disclosed salaries. With 15 or more it is "recommended"; with 3 to 14 it is "indicative" and Low; with 1 or 2 each advertised range is shown; with none there is no band. The lead skills and the job title each need 15 postings behind them.

## Hiring outlook

Decided in Python from two signals. The model only writes the one-line reason, and Python writes it when confidence is Low or a signal is unknown.

| Signal | Levels | Source |
|---|---|---|
| Demand: open jobs for the main title | high at 1,000 or more; low below 150; otherwise medium | Adzuna market-wide count |
| Pay spread: middle 50% divided by median | wide at 50% or more; narrow below 25%; unknown under 15 salaries | postings analysed |

| Label | Rule | Why |
|---|---|---|
| Hard to fill | high demand and a wide spread | many openings and no settled price: employers may be paying premiums |
| Favourable | low demand and a spread that is not wide | few competing employers and ordinary pay |
| Competitive | everything else | |

The outlook's confidence follows the number of postings analysed, and is at most Medium when a signal is unknown. The thresholds are judgement calls chosen for this project; they have not been calibrated against real hiring outcomes. The demand thresholds assume a 30-day window, and the brief says so when a run used another.

## LangSmith

Set `LANGSMITH_TRACING=true` and `LANGSMITH_API_KEY` to see per-node timings, model calls and which model answered. Tracing sends your requests and the posting text to LangSmith, so leave it off if that is not acceptable.

## Tests

```bash
uv run pytest
```

The unit tests need no keys. A few tests that call the real model or API are skipped by default.

Code checks (configured in `pyproject.toml`):

```bash
uv run ruff check
uv run ruff format --check
uv run mypy
uv run bandit -r talent_scout run_agent_cli.py run_server.py
```

## Known limitations

- Garbled pay text in an ad can be misread (for example `$55on w2 $5/HR` is read as $2 to $5 an hour). It affects single salaries only.
- Adzuna returns only about the first 500 characters of each ad, so skills, work mode and seniority are under-counted and often unknown.
- Few Indian postings disclose pay, so bands there are often Low or missing.
- The outlook measures demand only. There is no talent-supply data.
- Relevance is a title-word match: it can let through odd titles and miss unusual ones.
- Repeated ads are judged by employer, title, location and text. The same job posted under a different title counts twice.
- Skill grouping by the model is checked by Python but can still merge wrongly (VB.NET into .NET). Every merge is listed in the run notes.
- Numbers in the model's text are checked; its wording around them is not, and can overreach.
- Hourly and monthly pay are detected by cut-offs, so edge values can be misread.
- Adzuna's salary histogram includes its estimates, cannot be filtered by date, and has coarse buckets. It is context only.
- Market size is the count for the main title only.
- Only countries Adzuna covers are supported.
- The model call that chooses the searches has no fallback model.
- The web page's list of finished steps is kept in memory and starts empty after a restart.
- The per-IP limit uses the connecting address, so people behind one proxy share it.
- Pay trends over time are not covered.
