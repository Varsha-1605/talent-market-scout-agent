# Talent Market Scout Agent: Build Steps

**Scope:** After each step, test only what that step added. After a step passes, ask before committing and before starting the next step.

---

## Fixed thresholds (copied as named constants into `talent_scout/brief_rules.py`)

### Confidence tags (on every insight)

| Constant | Value | Meaning |
|---|---|---|
| `HIGH_CONFIDENCE_MIN_POSTINGS` | 50 | High: 50 or more postings behind the insight |
| `MEDIUM_CONFIDENCE_MIN_POSTINGS` | 15 | Medium: 15–49 postings |
| (below 15) | | Low: fewer than 15 postings, directional only |

- Pay insights count only postings that disclosed real pay. Adzuna's estimated salaries (`salary_is_predicted = 1`) and excluded salaries don't count.
- Market-wide insights (the Adzuna histogram) use the number of jobs Adzuna reports behind that data.

**Consistency caps** (applied after the count rule):

| Constant | Value | Rule |
|---|---|---|
| `WIDE_PAY_SPREAD` | 0.50 (shared with the outlook) | a pay insight is capped at Medium when the pay spread is wide |
| `MIN_SKILL_SHARE_FOR_HIGH` | 0.20 | a skill insight is capped at Medium when under 20% of postings ask for that skill |

**Salary band confidence:** the band always comes from fetched postings that disclose real pay.
- 15 or more disclosing postings (`MIN_PAY_POSTINGS_FOR_SPREAD`): the normal count rule and caps apply.
- 3–14: the band is tagged Low, and the run notes say so.
- 1–2 (`MIN_PAY_POSTINGS_FOR_BAND` = 3): no percentile band; each posting's own advertised range is shown, tagged Low.
- None: there's no band, and the brief says "not enough disclosed pay".

### Hiring outlook (exactly one; decided in Python, the model writes only the one-line reason)

| Constant | Value | Signal |
|---|---|---|
| `HIGH_DEMAND_MARKET_SIZE` | 1000 | Adzuna's total matching jobs at or above this means high demand |
| `LOW_DEMAND_MARKET_SIZE` | 150 | below this means low demand |
| `WIDE_PAY_SPREAD` | 0.50 | (75th − 25th percentile) ÷ median at or above this means wide spread |
| `NARROW_PAY_SPREAD` | 0.25 | below this means narrow spread |
| `MIN_PAY_POSTINGS_FOR_SPREAD` | 15 | with fewer disclosed salaries, the spread is "unknown" and isn't used |

Rule, checked in this order:
1. **Hard to fill:** high demand and a wide pay spread.
2. **Favourable:** low demand and a pay spread that is not wide (narrow, normal or unknown).
3. **Competitive:** everything else.

**Tuning (after step 8's first live runs):** the demand and pay-spread thresholds are kept. Skill concentration was dropped as a signal: Adzuna's 500-character extracts make top-skill shares 2–8% (Texas top 5 average 5.6%, Bangalore 3.8%), so 0.40 could never be reached, and any lower threshold would measure the extracts and the extraction model, not the market. Live values: Texas 4,092 jobs (high) and a 43–45% spread (normal) → Competitive; Bangalore 197 jobs (medium) and an unknown spread (7 disclosed salaries) → Competitive. A hiring-pace signal (share posted in the last 7 days) was considered and left for later.

Adzuna shows demand (job postings), not talent supply, so the outlook is based on demand. The README says so.

---

## Step 1: Skeleton with the clarifying pause and one real Adzuna fetch

**Task:**
- **Project setup:**
  - `git init` and a uv project (Python 3.13) with `pyproject.toml`, `uv.lock` and `.python-version`.
  - Dependencies: langgraph, langchain, langchain-openai, httpx, pydantic, python-dotenv, and pytest for development.
  - `.env.example` with these keys: `OPENAI_API_KEY`, `ADZUNA_APP_ID`, `ADZUNA_APP_KEY`, `MAIN_MODEL_NAME`, `FAST_MODEL_NAME`, `DATABASE_URL`, `MAX_ADZUNA_CALLS_PER_RUN`, `USE_CACHE`, optional `MAX_RUNS_PER_IP_PER_DAY`, `MAX_RUNS_PER_DAY` and `LANGSMITH_*`.
  - `.gitignore` covering `.env`, `data/`, `output/` and `Joveo_Talent_Agent_Assessment*.md/.pdf`.
- **Core modules:**
  - `talent_scout/settings.py`
  - `state.py` with `AgentState`
  - `models.py`: `HiringRequest`, `RequestCheck` (clarifying questions limited to 1–3 with `min_length=1, max_length=3`), `ClarifiedRequest`, `SearchPlan`
  - `prompts.py`
  - `state.py` has the `assumptions` and `notes` reducers (`operator.add`) from this step, because vague answers write to `assumptions`
- **`llm.py`:** `get_structured_model(schema, use_fast_model=False)` returns only `model.with_structured_output(schema, method="json_schema", strict=True).with_retry(stop_after_attempt=3).with_fallbacks([other model built the same way])`. We don't record which model answered; LangSmith shows that.
- **`fetching/tools.py`:** `@tool search_jobs` makes one basic async Adzuna page call.
- **`planning/plan_request.py` and `fetching/fetch_postings.py`:**
  - `load_preferences` (empty for now)
  - `check_request`
  - `ask_clarifying_questions`: `interrupt()`; vague answers ("any", "not sure") become a sensible default and are recorded in `assumptions`
  - `plan_search`
  - `fetch_postings`: gpt-4o with `bind_tools([search_jobs])`; the model picks the arguments
  - `finish_with_error`: sets `error` to a clear message
- **Supported countries:** `ADZUNA_COUNTRIES` (Adzuna's country codes and names) in `settings.py`. `is_supported_country()` checks the resolved country.
- **`graph.py`:** `build_graph()`, compiled with `MemorySaver`, with two conditional edges:
  - `route_after_check`: clear → `plan_search`, unclear → `ask_clarifying_questions` (even if the guessed country is unsupported), clear but unsupported country → `finish_with_error`
  - `route_after_clarify`: supported → `plan_search`, unsupported → `finish_with_error`
  - The error message lists the supported countries.
- **`run_agent_cli.py`:** an async CLI. It takes `"role, location"` or `--role/--location`, prints the questions, reads the answers and resumes with `Command(resume=...)`.

**Expected:**
- [x] `uv sync` works, and `uv run pytest` passes this step's unit tests
- [x] `uv run run_agent_cli.py "Data Analyst, Bangalore"` skips the clarifying pause, prints the plan, and fetches at least 1 real posting
- [x] `uv run run_agent_cli.py "Engineer, Texas"` pauses with 1–3 questions, and resumes on the same `thread_id` with the answers in state
- [x] The model's tool call arguments (what, where, country) are printed and come from the model, not hard-coded
- [x] Unit test: `route_after_check` returns the right node for a clear request, an unclear one and an unsupported country
- [x] Unit test: `RequestCheck` rejects 0 questions and more than 3 questions
- [x] **Vague answer test:** "Engineer, Texas" answered with "any" or "not sure" resumes with a sensible default (for example software engineer, whole state). The default is recorded in `assumptions`, and the run continues to the plan.
- [x] **Unsupported country test:** `uv run run_agent_cli.py "Nurse, Dhaka"` ends with a clear message listing the supported countries, with no crash and no Adzuna call
- [x] Unit test: `is_supported_country()` accepts "in", "us" and "gb" and rejects "bd"
- [x] `.env` is never read by me and isn't tracked by git

**Summary:**
- **Wanted:** a runnable graph that decides whether to clarify, pauses and resumes correctly, and fetches real postings through a tool the model calls.
- **Got:** as wanted. Bangalore went straight through (128 postings, 5 model-chosen calls); Texas paused, resumed and fetched 215 postings; vague answers became recorded assumptions; Dhaka stopped cleanly. 8 unit tests pass.

---

## Step 2: The plan pause

**Task:**
- `review_plan` node: `interrupt({"kind": "plan", "plan": ...})`.
- The resume payload is a `PlanReview` (`approved`, `edits`). `apply_plan_edits()` in `planning/plan_edits.py` checks each edit on its own against `SearchPlan` (and the country against Adzuna's list). Edits that don't pass are rejected and noted; accepted ones are recorded in `plan_edits`.
- `approved=False` cancels the run: `route_after_review` sends it to `finish_with_error`, otherwise to `fetch_postings`.
- CLI: shows the plan; Enter approves; `key=value` edits, one per line (for example `days=60`, `titles=Data Analyst;BI Analyst`); `cancel` stops the run.

**Expected:**
- [x] Both requests pause at the plan and show title variants, location, country, date range and target postings
- [x] Approving without edits keeps the plan; `days=60` changes `max_days_old` to 60 and is recorded in `plan_edits`
- [x] An edit that doesn't pass (for example `days=abc`) is rejected with a message, and the run doesn't crash
- [x] Unit test: `apply_plan_edits()` handles valid, invalid and unknown keys

**Summary:**
- **Wanted:** the user can approve or edit the search plan before any postings are fetched.
- **Got:** as wanted. `days=60` was applied and used in every tool call; `days=abc` and `country=bd` were rejected and noted; Texas passed both pauses on one thread; `cancel` stopped cleanly. 17 unit tests pass.

---

## Step 3: A sturdy Adzuna client, the search tool and the histogram fetch

**Task:**
- **`fetching/adzuna_client.py`:**
  - async httpx with a 15-second timeout
  - `asyncio.Semaphore(5)` caps how many calls run at the same time; there's no per-minute limiter
  - up to 3 retries with exponential backoff on 429, 5xx and timeouts (this is how rate limits are handled), then a clear `AdzunaError`
  - a per-run call budget (`MAX_ADZUNA_CALLS_PER_RUN`)
  - a disk cache in `data/adzuna_cache/`, keyed by a hash of the request parameters, with 24-hour expiry and controlled by `USE_CACHE`
- **`fetching/tools.py`:**
  - `search_jobs` is the only `@tool` bound to the model. The model chooses the title, location, days and pages; the tool fetches its pages in parallel (`results_per_page=50`).
  - `use_cache` and the call budget (`max_calls`) are passed with `InjectedToolArg`, so the model can't change them.
  - `fetch_salary_histogram()` is a plain Python fetch, not a tool: once per run, for the main title and the final search area (called by `compute_market_stats`), through the same client, cache and budget. It's fixed market-wide context, never the recommended band. (In live runs the model never chose to call it as a tool, so we fetch it ourselves.)
- **`fetching/postings.py`:** `clean_posting()`, `dedupe_postings()` (by id, then by title + company + location) and `is_relevant()`.
- **`fetch_postings`:**
  - Keeps back 1 call for the histogram, binds `search_jobs`, shares the remaining calls out between the model's searches (`share_out_budget()`), and runs them in parallel.
  - Records `market_size` (Adzuna's `count`), `adzuna_calls_used`, `cache_hits` and `adzuna_retries`.
  - If the model makes no tool call, it falls back to a default search from the plan and notes it.
  - With more relevant postings than the target (at most 500), it keeps the most recent ones (`keep_most_recent()`) and says so in the run notes.

**Expected:**
- [x] Unit tests (fake HTTP transport): a 429 then 200 retries and succeeds; repeated 500s raise `AdzunaError` after 3 tries; a timeout retries
- [x] Unit test: the call budget stops extra page calls
- [x] Unit test: with 10 page calls started together, no more than 5 run at the same time
- [x] Unit test: a cache hit skips HTTP; a cache entry older than 24 hours is fetched again
- [x] Unit test: deduplication by id and by title + company + location; `is_relevant()` on matching and non-matching titles
- [x] A live run fetches up to 500 postings with no more than 25 calls, and records the market size and histogram
- [x] A second identical run with the cache on uses 0 new Adzuna calls, and the notes say so (checked with identical tool arguments; whole runs reuse the cache only as far as the model asks for the same pages)

- [x] Unit test: `keep_most_recent()` keeps the newest postings; a live run notes "Kept the 500 most recent of 762 relevant postings"

Retries don't count against the run budget; they're counted separately.

**Summary:**
- **Wanted:** fast, budget-safe, cached Adzuna access through a search tool the model drives, plus the histogram as fixed context, with clean, deduplicated postings.
- **Got:** as wanted. Texas with the cache off used exactly 25 calls, kept the 500 most recent of 712–762 relevant postings, and recorded a market size of 3,982 and the histogram; a live 429 or 5xx was retried; reruns came mostly from the cache. 29 unit tests pass.

---

## Step 4: The broaden loop and failing gracefully

**Task:**
- `route_after_fetch` returns one of four routes:
  - `enough`: at least `MIN_RELEVANT_POSTINGS` = 30, or the plan's target if that is smaller
  - `broaden`: too few, and fewer than 2 attempts used
  - `continue_with_few`: attempts used up; this is noted
  - `fail`: 0 postings, or an API error with no postings
- `broaden_search` node: the model revises the plan. Attempt 1 widens the date range and adds title variants; Python keeps its location unchanged. Attempt 2 widens the location by exactly one level (a city becomes its state or region, e.g. Shimla → Himachal Pradesh; a state or region becomes the whole country). Python keeps the country and target unchanged. Each change is noted.
- `data_area` (state) records which area the final data covers. When it is wider than the request, the run notes say so (e.g. "Data covers Himachal Pradesh, not only Shimla"), and the brief will too (step 8).
- The `fail` route reuses `finish_with_error` from step 1, which now explains an Adzuna failure or "no postings found".
- `fetch_postings` calls `route_after_fetch` on its own result to write the "continuing with only N postings" note, so the rule lives in one place.
- Until step 5, `enough` and `continue_with_few` go to END.

**Expected:**
- [x] Unit tests for `route_after_fetch` cover all four routes, including the limit of 2 attempts and a budget that has run out
- [x] A niche live request (for example "Underwater Welder, Shimla") broadens at most twice, then continues or fails with a clear message, and the notes list each broadening step
- [x] An Adzuna failure (wrong key in a test environment, or a fake transport) ends with `error` set and no crash

**Summary:**
- **Wanted:** too few postings lead to at most two broader searches, then the run continues honestly or fails cleanly.
- **Got:** as wanted. Underwater Welder, Shimla broadened twice and stopped with a clear message; Nurse, Shimla widened Shimla → Himachal Pradesh and continued with a coverage note and a few-postings note; a wrong key stopped at once with Adzuna's 401, without broadening. 36 unit tests pass.

---

## Step 5: Pay, exchange rates and market stats in Python

**Task:**
- **`analysis/exchange_rates.py`:** `get_rate(from, to)` uses the Frankfurter API (24-hour disk cache), falls back to the `FIXED_RATES` table, and returns the rate, source and date.
- **`analysis/salary.py`:** `normalise_salary()`
  - takes the midpoint of min and max
  - converts hourly (× 2080) and monthly (× 12) pay to annual, using cut-offs per currency
  - leaves out estimated salaries and values that make no sense, with a reason
  - converts to INR or USD
- **`analysis/market_stats.py`:**
  - `compute_salary_stats()`: median, 25th and 75th percentiles, pay-disclosure share, and counts converted or left out
  - `compute_recency()`: share posted in the last 7 and 30 days, and the median age
  - `top_employers()`
  - the same conversion for the histogram, kept in a separate market-wide section
- **`compute_market_stats` node.** Currency: the request's currency, else the country default (India → INR, others → USD); the saved preference is added in step 9. Local currency per Adzuna country is in `salary.LOCAL_CURRENCY`; the hourly/monthly/implausible cut-offs per currency are in `salary.PERIOD_CUTOFFS`.
- Frankfurter is called at `api.frankfurter.dev/v1` (where `api.frankfurter.app` now redirects). The fixed table holds Frankfurter's ECB rates from 2026-12-11.

**Expected:**
- [x] Unit tests: hourly, monthly and annual pay; a predicted salary is left out; a missing salary is left out; one INR→USD and one USD→INR conversion
- [x] Unit test: the median and percentiles on a known list match `statistics.quantiles`
- [x] Unit test: if Frankfurter fails, the fixed table is used and the source says "fixed table"
- [x] A live run's `market_stats` show fetched-postings numbers and market-wide numbers in separate sections

**Summary:**
- **Wanted:** every pay, demand and recency number is computed in Python from real postings, in one currency and an annual period.
- **Got:** as wanted. Bangalore: 6 of 102 postings disclose pay (median ₹15.25 lakh; $16,500 at the live Frankfurter rate). Texas: 88 of 500 disclose real pay (median $140,000, middle 50% $113k–$169k), with 412 Adzuna estimates left out and 4 hourly or monthly figures converted. 50 unit tests pass.

---

## Step 6: Parallel posting analysis with Send

**Task:**
- `send_batches()` conditional edge: returns one `Send("analyse_batch", {...})` per 50 postings.
- `analyse_batch` node: the main model (gpt-4o), with the fast model as fallback (`ANALYSIS_USES_FAST_MODEL = False`), via `get_structured_model(BatchAnalysis, ...)`. In the same call, it returns for each posting:
  - its skills
  - `work_mode`: remote, hybrid, on-site or unknown
  - `seniority`: entry, mid, senior or unknown
- **Skill names (no hand-written alias list, so it works for any role):**
  - Python first gives each name a matching key (`skill_key()`: lower case, no spaces or punctuation; `+` and `#` kept so C++ and C# differ). Names with the same key become one, shown in their most common spelling.
  - Then one call to the same model (`SkillGroups`) gets the unique names of this run and groups spelling variants and synonyms under one display name. For each member it states the relation to the display name: spelling, abbreviation, full_name, version, part_of or related.
  - `check_skill_groups()` in Python: a display name that isn't one of the input names is rejected; unknown members are ignored; members marked part_of or related are not merged; a name placed in two groups stays separate; names left out stay as their own skill. If the call fails, only the Python keys are used, and this is noted.
  - `count_skills()` then counts each skill once per posting. The run notes list every merge and every rejected one.
- **Pay written in the posting text:** the same batch call also returns `stated_pay` for each posting, only when pay is explicitly written. It has min, max, period (year/month/hour/unknown), currency, and `pay_quote`, the exact text it came from (e.g. "CTC 6-10 LPA"); otherwise null.
  - Python accepts it only if `pay_quote` appears word for word in that posting's title or description (case and extra spaces ignored), and only for postings without real (non-predicted) Adzuna pay.
  - Python then parses the quote itself with `parse_pay_quote()` in `analysis/salary.py`, handling LPA, lakh, crore, k and ranges, and normalises it with `normalise_salary()`. The numbers come from the quoted text, not from the model.
  - Pay stats count it as disclosed pay with source "posting text". The run notes show how many postings got pay this way and how many quotes were rejected.
- `batch_results` reducer (`operator.add`) and the `merge_batch_results` node. In Python, it works out:
  - `skill_counts`
  - `work_mode_shares` and `seniority_shares`: count and share of postings per value, including unknown
  - if the request named a seniority or work mode, how many postings match it (`requested_seniority_matches`, `requested_work_mode_matches`)
  - the pay stats (moved here from `compute_market_stats`), so pay from the posting text is included. The salary band in step 8 uses these stats.
- New graph order: `compute_market_stats` (currency, rate, recency, employers, market-wide data) → `send_batches` → `analyse_batch` × N → `merge_batch_results` (skills, shares, pay).

**Expected:**
- [x] Unit test: `send_batches` makes 5 `Send`s for 230 postings and 1 for 30
- [x] Unit test (fixed `SkillGroups` result): "Postgres", "postgresql" and "PostgreSQL" in one posting count once, as "PostgreSQL"
- [x] Unit test: an invented display name is rejected; an unmapped name stays separate; a part_of or related member is not merged; a name in two groups stays separate
- [x] **Live skill check:** Texas top 15 skills have no duplicates, and the run notes list the merges and the rejected ones
- [x] Unit test: `count_shares()` on a known list gives the right counts and shares for work mode and seniority, including unknown
- [x] Unit test: the requested-match count is right when a seniority or work mode was given, and empty when not
- [x] Unit test: a pay quote that appears in the posting is accepted; one that doesn't appear is rejected; text pay is ignored when the posting has real Adzuna pay
- [x] Unit test: `parse_pay_quote("6-10 LPA")` gives ₹6–10 lakh a year (600,000 to 1,000,000, period year, INR); plus "₹50,000 per month", "$80k-$100k" and "$45/hr"
- [x] A live run with more than 200 postings runs batches in parallel. `skill_counts` holds the top 15 with posting counts, and the work-mode and seniority shares are filled in.
- [x] A batch that fails is skipped and noted; the run continues
- [x] **Live pay check:** Bangalore's disclosed-pay count before (Adzuna only: 6 of 102) and after (with posting text), and the run notes show the accepted and rejected quotes

Added while building: `parse_pay_quote()` skips numbers followed by "years" or "yrs", so "3+ years, 8 LPA" reads as ₹8 lakh, not ₹3 lakh.

**Summary:**
- **Wanted:** skills, work mode, seniority and written pay pulled from every posting in parallel batches, merged and counted once per posting, with written pay accepted only when its quote is found in the posting.
- **Got:** as wanted. Texas: 500 postings in 10 parallel batches; 16 text pay quotes accepted and 1 rejected (disclosed pay 89 → 105); 17 postings match the requested mid seniority. Bangalore: disclosed pay 6 → 7 of 102. Skill shares are low because Adzuna's 500-character extracts rarely name skills (SQL is written in only 6 of 102 Bangalore extracts). Skill grouping: without the relation field, gpt-4o-mini merged C into C# and React into JavaScript; with it, Texas had 12 real merges (e.g. RESTful APIs → REST API, CSS3 → CSS), Python kept 6 wrong ones apart (e.g. Amazon S3 from Amazon ECS), and the top 15 have no duplicates. 68 unit tests pass.

---

## Step 7: Retry and fallback test (no new logic)

**Task:**
- Test the chain from `get_structured_model` by forcing a failure: set the main model name to one that doesn't exist, in a test-only override.
- `tests/test_fallback_live.py` (live, skipped unless `RUN_LIVE_TESTS=1`): `monkeypatch` replaces `llm.MAIN_MODEL_NAME` for the test only; LangChain's `collect_runs()` records each model call and whether it failed.

**Expected:**
- [x] With a wrong main model name, `check_request` still returns a valid `RequestCheck` (answered by the fallback model)
- [x] With correct names, `check_request` returns a valid `RequestCheck` as normal

**Summary:**
- **Wanted:** proof that LangChain's built-in retry and fallback keep the run alive when the main model fails.
- **Got:** as wanted. The wrong model name was tried 3 times, all failed, then the other model answered with a valid RequestCheck; with correct names, the main model answered first time with no fallback. Both live tests pass. Found on the way: the local `.env` had the two model names swapped; after the fix, gpt-4o answers normally and gpt-4o-mini is the fallback, and the 7 live clarity tests still pass.

---

## Step 8: Confidence, outlook and the brief

**Task:**
- **`brief_rules.py`:** the constants above, `confidence_for(posting_count)`, the consistency caps (`cap_pay_confidence()`, `cap_skill_confidence()`) and `decide_outlook(signals)`.
- **`BriefDraft.summary`:** the model writes exactly 2 sentences, on demand and pay only (a Pydantic validator counts sentences; a failure triggers the built-in retry). When a seniority was requested, Python appends its templated seniority sentence, so the brief's summary has 2–3 sentences.
- **Seniority is written by Python only** (`seniority_sentence()`), never by the model: requested → "Only 13 of the 212 postings that state a level (6%) are mid-level, the level you asked for."; not requested → "Of the 24 postings that state a level, 21 (88%) are senior." (with 15 or more stated). When most stated levels differ from the requested one, the salary band gets a caveat.
- **Structured recommendations** (`Recommendations` in `models.py`, built in Python): job title (the title variant most postings use, with the count and a note that the plan fetched more pages for the main title), salary band ("Recommended" at Medium/High, "Indicative" at Low), and 3–5 skills to lead the job description with (directional only when fewer than 15 postings name a skill). Then at most 2 action points for the job ad, written by the model, each tied to a fact; a recommendation never rests on fewer than 15 postings.
- **brief.md sections:** summary, outlook (signals with value, thresholds and source), recommendations, key insights, market-wide context (Adzuna), detail tables, data limits, exchange rate (only when a conversion happened), and a short client-facing "How this brief was made". The full technical log is in `brief.json` only.
- **Run time:** `load_preferences` stores `run_started_at` (a Unix timestamp) in state. `write_brief` puts the total run time (start to brief) in the run notes. The total includes time spent at the two pauses, so the timing check is done with prompt answers. LangSmith shows the time each node takes.
- **`decide_outlook` node.**
- **`write_brief` node, in this order:**
  1. **Build facts.** Python builds the numbered facts. Each has its statement, posting count and source (`fetched_postings` or `adzuna_market`). Every number is formatted exactly as the brief prints it:
     - INR in lakh, for example "₹12.5 lakh"
     - USD to the nearest thousand, for example "$95,000"
     - whole percentages, for example "42%"
     - counts with commas, for example "1,234"
  2. **Draft.** gpt-4o returns a `BriefDraft`. The prompt says to copy numbers only from the facts.
  3. **Number check.** `check_numbers_in_text()` allows numbers that appear in the facts, plus small counting numbers from 0 to 10 and ranges made of them ("top 5", "2–3").
  4. **If the check fails.** The model is asked once more, with the numbers that weren't allowed listed. If the check still fails, the insights with made-up numbers are dropped and this is noted.
  5. **Assemble.** Python attaches the confidence, posting counts, the salary band, the outlook label and the exchange-rate info, then builds the `MarketBrief`.
- **Facts cover:** demand, pay, skills, and the work-mode and seniority shares. If the request named a seniority or work mode, the facts include how many postings match it. Each becomes an insight with a confidence tag.
- **Salary band (`choose_salary_band()`):** always the 25th–75th percentile of fetched postings that disclose real pay, never the histogram.
  - 15 or more disclosing postings: the normal confidence rules apply.
  - 3–14: tagged Low, and the run notes say so. 1–2: each posting's own advertised range instead of a band.
  - None: no band; the brief says "not enough disclosed pay".
- **Adzuna's histogram** is shown in its own labelled "Market-wide context (Adzuna)" section, never as the recommendation.
- **`brief/markdown.py`:** `write_brief_markdown()`.
- CLI writes `output/<thread_id>/brief.json`, `brief.md` and `questions.md`.

**Expected:**
- [x] Unit tests: `confidence_for` at 14, 15, 49 and 50; pay insights use the disclosed count
- [x] Unit tests: `decide_outlook` returns each of the three labels for clear signal sets, and treats an unknown spread correctly
- [x] Unit tests for the consistency caps: a wide pay spread caps a 60-posting pay insight at Medium; a skill with a 15% share caps a 60-posting skill insight at Medium; a 25% share stays High
- [x] Unit tests for `choose_salary_band()`: 20 disclosing postings give a band from fetched postings with the normal rules; 8 give a Low band and a run note; 0 give "not enough disclosed pay" and no band; the histogram is never used
- [x] Unit test: `BriefDraft` accepts exactly 2 sentences from the model and rejects 1 or 3; Python's summary assembly adds the seniority sentence only when a seniority was requested
- [x] Unit tests: both seniority templates (requested and not requested, no "scarcity"); no seniority fact goes to the model
- [x] Unit tests: job title, salary band status and seniority caveat, lead skills (directional below 15), outlook reason must cite actual values
- [x] Unit test: a draft that uses only fact numbers, plus "top 5" and "2–3", passes the number check
- [x] Unit test: a draft with a made-up number (for example "₹18 lakh" when it isn't in the facts) fails the check
- [x] A live run writes a valid JSON brief and readable Markdown: summary, insights with confidence and counts, recommendations, exactly one outlook with its reason, run notes (full log in JSON, "How this brief was made" in Markdown), and the exchange rate with its source and date (in Markdown only when a conversion happened; checked with Bangalore in USD)
- [x] Fetched-postings numbers and market-wide numbers are labelled separately in both files
- [x] The brief states which area the data covers (`data_area`), and says so plainly when broadening widened it (unit test)
- [x] The brief has work-mode and seniority insights with confidence tags (work mode only with 15 or more stating one; otherwise a data limit)
- [x] **Run notes check:** run notes list the questions asked and answers given, plan edits, the number of postings analysed, assumptions made, broadening attempts, Adzuna retries, cache use, any dropped insights and the total run time
- [x] The outlook reason is a single line (a Pydantic check: one sentence, no line breaks)
- [x] The outlook section lists each signal with its value, thresholds and source: market size from `adzuna_market`, and pay spread from `fetched_postings`
- [x] **Timing check:** a full live run with the cache off has a total run time under 2 minutes, as recorded in the run notes (Texas 32 s, Bangalore 21 s)
- [x] **Tuning:** after the first live runs, the outlook thresholds are tuned once and the final values are recorded in the thresholds table at the top of this file

**Summary:**
- **Wanted:** a structured brief whose every number traces back to computed facts, with confidence tags and one outlook decided by a rule.
- **Got:** as wanted, after four review rounds of the Texas and Bangalore briefs. Both are Competitive (Texas: 4,092 jobs, 48% spread; Bangalore: 197 jobs, unknown spread). The number check passed on the first draft. Recommendations follow the assessment: job title, band (Texas recommended with a mid-level caveat; Bangalore indicative from 7 postings) and lead skills. Seniority is written by Python only. Cache-off runs take 21–32 s. Batch analysis and skill grouping moved to gpt-4o, missing postings are retried once, and skill merges are confirmed by Python. 119 unit tests pass.

---

## Step 9: Postgres checkpointer and store, with a memory fallback

**Task:**
- **`database.py`:** `open_storage()`
  - creates a psycopg `AsyncConnectionPool` from `DATABASE_URL` (autocommit, `prepare_threshold=None` for Neon)
  - `AsyncPostgresSaver` and `AsyncPostgresStore`, with `.setup()` on both
  - without `DATABASE_URL`: `MemorySaver` and `InMemoryStore`, and a clear warning
- **Preferences:** `get_preferences()` and `save_preferences()` in namespace `("preferences", user_id)`. `load_preferences` reads them, and the currency order is: request, then preference, then country default.
- **CLI:** `--thread-id` to resume a paused run, `--save-currency`, `--save-location`, `--save-seniority`, `--user-id`. The value `none` removes a saved preference. A saved seniority fills a request that has none (so it isn't asked); a saved location lets the CLI take a role alone. Stopping at a pause (Ctrl+C or end of input) prints the resume command.
- **Windows:** the CLI and server use `asyncio.SelectorEventLoop`.

**Expected:**
- [x] With `DATABASE_URL`: the tables are created, and the startup message says "Postgres mode"
- [x] Without it: a warning is printed, and a full run still works in memory mode (small Bangalore run, target 50)
- [x] **Restart test:** start "Engineer, Texas", stop the CLI at the clarifying pause, then run `uv run run_agent_cli.py --thread-id <id>`. It resumes at the same pause.
- [x] **Preference test:** `--save-currency USD`, then a new "Data Analyst, Bangalore" run. The brief is in USD, with the currency source "saved preference".
- [x] Unit tests (in-memory store): save, merge and remove preferences, per user; a saved seniority fills a missing one but never overrides the request; currency order is request, then saved preference, then country default

**Summary:**
- **Wanted:** paused runs and saved preferences survive a restart through Neon Postgres, and the app still runs without a database.
- **Got:** as wanted. On Neon, a paused Texas run resumed in a new process with `--thread-id`, and a saved USD preference was used by a new Bangalore run. Without a database the app warns and a full run works in memory. 125 unit tests pass.

---

## Fixes before step 10

**Task:**
- "Enough postings" is `min(MIN_RELEVANT_POSTINGS, target)`, so a small target doesn't force broadening.
- `few_postings_note` at the top of `brief.md` when the run continued with too few postings.
- The model's summary is exactly 2 sentences; Python adds the seniority sentence only when one was requested.
- The salary histogram is fetched in `compute_market_stats`, for the final data area.
- An unclear request is asked about before the country check.
- Resuming a run cut off mid-step shows a clear message.
- This file and `.env.example` name the model that batch analysis and skill grouping really use.
- The outlook has its own confidence tag from the number of postings analysed (High 50 or more, Medium 15–49, Low below 15). When it is Low, Python writes the reason and says it is directional only.
- Templated text agrees in number ("1 job", "1 posting").
- With 1–2 disclosing postings, their advertised pay ranges are shown instead of a percentile band.

**Expected:**
- [x] Unit tests for these fixes pass, with all earlier tests (now in `tests/`: `test_brief_facts.py`, `test_brief_rules.py`, `test_fetch.py`, `test_market_stats.py`, `test_request.py`, `test_run_agent.py`, `test_write_brief.py`)
- [x] Live: a niche request ("Nurse, Shimla") says in `brief.md` that there were too few postings
- [x] Live: "Accountant, Georgia" asks a question instead of stopping with an error

**Summary:**
- **Wanted:** the brief and routing do what the assessment asks in the edge cases found on review.
- **Got:** as wanted. Nurse, Shimla noted "Only 1 posting found after 2 broader searches" at the top of the brief, with the histogram for Himachal Pradesh; Physiotherapist, Shimla found 0 postings, so it stopped without a brief. Georgia asked which one and reached the plan (the model guessed "us" that time; the unsupported-guess path is covered by a unit test). A Low-confidence outlook on "Data Engineer, Indore" (6 postings) says it is directional only. 140 unit tests pass.

---

## Step 10: FastAPI backend

**Task:**
- **`talent_scout/web/app.py`:** the lifespan opens the storage and compiles the graph once, and closes the pool on shutdown.
- **Endpoints:**
  - `GET /`
  - `POST /api/runs`
  - `GET /api/runs/{thread_id}`
  - `POST /api/runs/{thread_id}/answers`
  - `POST /api/runs/{thread_id}/plan`
  - `GET /api/runs/{thread_id}/brief.json` and `/brief.md`
  - `GET` and `PUT /api/preferences`
  - `GET /api/health`
- **Background runs:** each run is an asyncio task using `astream(stream_mode="updates")`, which records the current step and the steps done.
- **Status:** worked out from the task and from `aget_state()`, so pauses are found after a restart.
- **Rate limits:** per IP per day and in total per day, counted in the Store. Only starting a run counts.
- **`run_server.py`.**

**Expected:**
- [x] API tests (memory mode, with a fake graph): start, then status, then answers, then plan, then done; the downloads return JSON and Markdown
- [x] API test: the 6th run from one IP on the same day gets HTTP 429 with a clear message
- [x] API test: preferences save and load
- [x] `GET /api/runs/{id}` for an unknown id returns 404, not a crash
- [x] After a server restart (Postgres mode), a paused run's status still shows its questions or plan

**Summary:**
- **Wanted:** an API that runs the graph in the background, reports progress and pauses, resumes the same thread and protects the budget.
- **Got:** as wanted. 8 API tests pass on a fake graph with both real pauses (152 unit tests in all). On Neon, a Bangalore run paused at the plan, the server was restarted, the pause was still shown, and the run finished with both downloads (target 50). Role, location and answers have length limits, because the page is public.

---

## Step 11: The web page

**Task:**
- `web/static/index.html`, `style.css` and `app.js` (plain JavaScript).
- **The form:** role, location, seniority, work mode, currency, and "Use cache".
- **Progress:** a step list updated every 1.5 seconds.
- **Pause 1:** the questions with answer boxes.
- **Pause 2:** the plan as editable fields, with "Approve" and "Approve with edits" buttons.
- **The brief:** summary, insights with confidence badges and posting counts, recommendations, outlook, run notes, and downloads.
- **Preferences panel:** load and save.
- **Refresh:** `thread_id` and `user_id` live in localStorage, so a refresh picks up the run again.

**Expected:**
- [x] "Engineer, Texas" in the browser: both pauses shown, answers and edits sent, and the brief shown
- [x] Refreshing at either pause shows the same pause again
- [x] Both downloads work
- [x] A saved currency preference shows up when the page reloads and applies to the next run
- [x] Rate-limit and failed runs show a readable message

**Summary:**
- **Wanted:** a simple page that handles both pauses, shows progress and the brief, and doesn't lose a paused run.
- **Got:** as wanted, checked in Chrome on a local server: Engineer, Texas went through both pauses (target 50), a refresh at each showed the same pause, days=abc was reported as not applied, both downloads answered, the saved USD preference survived a reload and was used by the run, and the unsupported-country and daily-limit messages were readable. The salary band's wording now comes from Python (salary_band.display). 153 unit tests pass.

---

## Fixes from testing the web page

**Task:**
- The job title is the plan's main title, or another name for the same job used by more postings; the plan prompt asks only for other names.
- The outlook is at most Medium when a signal is unknown, and says which.
- No fact about how the search was run; drafts claiming "comprehensive" are asked again.
- Recency is a finding only for an untrimmed set over more than 14 days.
- Processing time leaves out the two pauses; total time is only in `brief.json`.
- Adzuna's counts say what they cover: the open-job count is for the searched days; the histogram can't be filtered by date.
- The web page shows the salary histogram; plan edits are in plain words.

**Expected:**
- [x] Unit tests for these fixes pass, with all earlier tests (now in `tests/`: `test_brief_facts.py`, `test_brief_rules.py`, `test_market_stats.py`, `test_plan_edits.py`, `test_postings.py`, `test_write_brief.py`)
- [ ] Live: Software Engineer, Bangalore and Engineer, Texas (target 50, 30 days) reviewed by the user

**Summary:**
- **Wanted:** nothing in the brief misleads about the job title, confidence, recency, timing or Adzuna's numbers.
- **Got:** Reruns (target 50, 30 days): both recommend Software Engineer, Systems Engineer is no longer planned, the Bangalore outlook is capped at Medium, neither has a recency insight, and processing took 19 s and 17 s. 172 unit tests pass. Also found: one employer's repeated ad supplies 10 of Texas's 18 salaries (not yet fixed).

---

## More fixes: repeated ads, titles and the demand window

**Task:**
- Company names are compared without case, punctuation or legal suffixes, for de-duplication and the employers table.
- Pay statistics count one salary per employer and title; the run notes say how many repeats were collapsed.
- Any title variant in the approved plan can be recommended (the hand-written same-job list is removed).
- Data limits say when the date range is not the 30 days the demand thresholds are set for.

**Expected:**
- [x] Unit tests pass
- [x] Full-size run without cache (Engineer, Texas, 500 postings) takes under 2 minutes
- [ ] Brief reviewed by the user

**Summary:**
- **Wanted:** one employer's repeated ad can't set the salary band, and a full run stays under 2 minutes.
- **Got:** 181 tests pass. The full run processed 500 postings in 48 s with no cache; 6 repeated salaries were collapsed, leaving 93 for the band.

---

## More fixes: repeated ad text

**Task:**
- Ads with the same employer, title and description text count once, before trimming to the target; the run notes say how many were collapsed.
- Pay also counts one salary per employer and identical pay range.

**Expected:**
- [x] Unit tests pass
- [ ] Brief reviewed by the user

**Summary:**
- **Wanted:** one ad repeated across places or titles can't skew skills, work mode, seniority, employers or pay.
- **Got:** 182 tests pass. Engineer, Texas (target 50) collapsed 87 repeated ads. Comparing text alone also merged differently titled jobs (Adzuna gives only the first 500 characters), so the title must match too.

---

## Step 12: Samples and docs

**Task:**
- Generate `samples/data_analyst_bangalore/` and `samples/engineer_texas/` through the CLI, each with `brief.json`, `brief.md` and `questions.md`. The Texas answers are: software engineer, whole state of Texas, mid-level.
- **`README.md`:** what it does (including that the model drives `search_jobs`, while the histogram is fixed context), setup with uv, the `.env` keys, both storage modes, CLI and web usage, a Mermaid diagram, the state fields, the confidence and outlook thresholds, currency and rate source, the cache, rate limits, LangSmith, and known limitations.
- **`WRITEUP.md`** (one page): architecture, human-in-the-loop, failure modes, what's next. It also explains where we differ from the spec, and why:
  - Python computes every number; the LLM extracts skills, work mode and seniority and writes the text
  - we always batch, in groups of 50
  - one clarifying round, with vague answers recorded as assumptions
  - Python decides the outlook label
  - the salary band comes only from fetched postings that disclose pay, and Adzuna's histogram is labelled context, to meet the "no off-the-shelf salary product" rule
  - the model drives `search_jobs` (titles, location, days, pages), while the salary histogram is a fixed Python fetch for context, because in live runs the model never chose to call it as a tool
  - the clear sample doesn't go fully "straight through": it skips the clarifying pause but stops at the plan pause, which is the recommended extra (the user approves or edits the plan)
  - the outlook combines signals from two sources, so it lists each signal with its source (market size from Adzuna's market-wide data; pay spread from fetched postings) and never merges them into one statistic
  - failure mode: a tag can differ between related lines (the "open jobs" insight is Medium while the outlook is Low), because Adzuna's open-job count and the number of postings analysed are different evidence
  - skill concentration was dropped from the outlook (Adzuna's short extracts make skill shares too low to mean anything); a hiring-pace signal (share posted in the last 7 days) goes under what's next
- LangSmith keys as optional in `.env.example`.
- The README is short and product-first; the technical material it listed above is in `docs/architecture.md`.

**Expected:**
- [x] The Bangalore sample shows no clarifying questions (`questions.md` says so) and an approved plan
- [x] The Texas sample shows the questions asked and the answers given
- [x] Every number in both briefs appears in that run's facts
- [ ] Following the README from a fresh clone gets the CLI running
- [x] `WRITEUP.md` fits on one page and covers architecture, human-in-the-loop, failure modes and what's next, plus the differences listed above
- [x] **Secrets check before you push:** `git ls-files` doesn't list `.env` or the assessment file, and a search of the tracked files finds no API keys or `DATABASE_URL` value

**Summary:**
- **Wanted:** two real sample runs and docs that let a reviewer set up, run and understand the agent.
- **Got:** both samples ran at full size without cache (23 s and 36 s of processing). README.md and WRITEUP.md are written. A clean copy installs, passes 184 tests and starts the CLI; a live run from a fresh clone still needs your keys.

---

## Step 13: Deploy on AWS EC2

**Task:**
- `Dockerfile` (python:3.13-slim plus uv; `uv sync --frozen`; runs `run_server.py` on port 8000) and `.dockerignore` (`.env`, `data/`, `output/`).
- README section: launch an EC2 instance, install Docker, `docker run` with secrets from environment variables (`--env-file` stored on the server only), open the port, and update the app.
- **Deploy:** I guide you step by step while you run the app on your EC2 instance.

**Expected:**
- [ ] `docker build` works locally (if Docker is installed) and `/api/health` answers from the container
- [ ] No secrets are in the image or the repo
- [ ] The EC2 steps in the README are complete enough to follow
- [ ] The app runs on your EC2 instance
- [ ] The public link opens, and a run completes through it (both pauses, then the brief)

**Summary:**
- **Wanted:** the app running on your EC2 instance, with a public link that completes a run and secrets coming from the server's environment.
- **Got:**

---

## Known limitations

- Skills come from Adzuna's short descriptions (cut at exactly 500 characters, often mostly company introduction). The full ads aren't scraped. So skill shares are low: in Bangalore, "SQL" is written in only 6 of 102 Data Analyst extracts. Skill insights therefore show which skills appear, with Low or Medium confidence, not how common they really are.
- Insight wording can include mild filler phrases (e.g. "showing a variety of work arrangements"). Every number is checked, but the model's wording around it is not.
- Skill grouping by the model (gpt-4o) is checked by Python but not perfect: a borderline merge can still pass when the model calls it a version (e.g. VB.NET → .NET in Texas). Every merge is listed in the run notes, so it can be seen.
- The outlook is based on demand only. There's no free, legal source of talent supply.
- Relevance is a title-word match, so it can let through odd titles or miss unusual ones.
- Hourly and monthly pay are detected by cut-offs per currency (`salary.PERIOD_CUTOFFS`), so edge values can be misread (e.g. a part-time annual salary of $9,000 would be read as monthly).
- In India few postings disclose pay through Adzuna (about 6%). Pay written in the posting text adds some, but Adzuna's descriptions are cut at about 500 characters, so pay written further down an ad is missed.
- Only paused runs survive a restart. A run cut off in the middle of a step is lost.
- The web status's list of finished steps is kept in memory, so after a restart it starts empty.
- There are no logins. Preferences are tied to a browser id in localStorage, or `--user-id` in the CLI.
- The per-IP limit uses the connecting IP. Behind a proxy or a shared network, users share one limit.
- LLM and Adzuna calls are checked by live runs, not by mocked tests (except the Adzuna client's retry and cache tests).
- The Adzuna API Access plan allows 500 calls a day, so about 20 full runs a day.
- Work mode and seniority are read from short descriptions, so many postings may come out as "unknown".
- Only countries Adzuna covers are supported. Others end with a clear message.
- With few postings that disclose pay, the salary band is tagged Low or left out. We don't fill it from Adzuna's estimates.
- Pay trends over time aren't covered.
- Market size is Adzuna's count for the main title only; other title variants overlap with it, so they aren't added.
- The cache reuses only identical requests. A rerun reuses it fully only if the model plans the same titles and pages.
- Adzuna's histogram buckets are coarse (for India, 10-lakh steps), so it is rough market context only.

---

## Done when

- [ ] Graph: typed state, two `interrupt()` pauses resumed with `Command(resume=...)`, and five conditional edges: `route_after_check` and `route_after_clarify` (the clarify decision), `route_after_review` (approved or cancelled at the plan pause), `route_after_fetch` (the enough-postings decision), and `send_batches` (the fan-out)
- [ ] One Adzuna `@tool` (`search_jobs`) bound with `bind_tools`, with the model choosing the title, location, days and pages; the salary histogram is a plain Python fetch (fixed context)
- [ ] Unsupported countries and vague answers are handled without crashing
- [ ] Parallel-call cap (`Semaphore(5)`), retry and backoff, call budget and 24-hour cache all work
- [ ] At most 2 broadening attempts, then continue or fail with a clear message
- [ ] Every number is computed in Python and traces back to postings; fetched and market-wide data are kept apart
- [ ] Skills, work mode and seniority are analysed in parallel batches with `Send` and merged by a reducer
- [ ] Structured output with retry and fallback is tested
- [ ] The salary band comes only from fetched postings that disclose pay; the histogram is labelled context
- [ ] Confidence tags on every insight, with the consistency caps; exactly one outlook with a reason; a 2–3-sentence summary; run notes complete, with the total run time
- [ ] A full run with the cache off has a total run time under 2 minutes
- [ ] Postgres checkpointer and store survive a restart; the memory fallback works
- [ ] The CLI handles both pauses and preferences
- [ ] The web page handles both pauses, progress, refresh, downloads and preferences; rate limits work
- [ ] Samples, README and WRITEUP are written
- [ ] Dockerfile done; the app runs on EC2, and the public link completes a run
- [ ] Manual tests passed by the user
