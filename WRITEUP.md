# Talent Market Scout Agent: write-up

## Architecture

One LangGraph `StateGraph` ([diagram and state fields](docs/architecture.md)):

`load → check → [ask] → plan → [review] → fetch ⇄ broaden → market stats → analyse ×N → merge → outlook → brief`

- **Routing decisions are conditional edges**, so they are visible in the graph: clarify, cancel, broaden.
- **Python owns every number** and the outlook, so each figure is traceable and testable.
- **`Send` fan-out, 50 postings per batch**, so 500 fit the context window and run in parallel.
- **Postgres checkpointer and store**, so pauses and preferences survive restarts.
- **Typed `AgentState` of plain dicts**, saved as JSON by the checkpointer. Reducers collect entries from parallel batches and several nodes; our postings and Adzuna's market data sit in separate sections.

## Prompting and structured output

- Structured answers are **Pydantic models** requested with a strict JSON schema.
- **Validators** enforce 1–3 clarifying questions, a 2-sentence summary and a one-line outlook reason.
- A failed structured call is tried 3 times, then on a **fallback model**.
- The brief is written **only from numbered facts**, and Python checks every number in the text (counting numbers up to 10 are allowed).
- The **seniority sentence is written by Python**.
- To search, the model reads the **`search_jobs` tool's description** and picks titles and pages.

## Keeping the brief honest

- **Pay from ad text** is accepted only when the model's quote is found word for word in the ad and Python can read the figure.
- **Adzuna's salary estimates** are never used in pay statistics. Its market histogram includes them, so it is labelled as context.
- **Repeated ads and salaries** are counted once, so one employer's repeats cannot set the band.
- **Skill merges** need Python to confirm them from the names.
- **Confidence is capped** at Medium for pay with a wide spread, skills under 20% of postings, and an outlook with a missing signal.
- **Our postings and Adzuna's market data** are never merged into one statistic.

## Human-in-the-loop

- **Pause 1**, only for unclear requests: up to 3 questions, one round. Vague answers become recorded assumptions.
- **Pause 2**, every run: approve, edit or cancel the plan before postings are fetched.

Both use `interrupt()`, and the checkpointer saves the state under a `thread_id`. `Command(resume=...)` on the same thread re-runs the paused node from the top, and `interrupt()` returns the user's reply, so nothing with a side effect comes before it. With Postgres this survives a restart.

## Failure modes (from real runs)

- **500-character extracts.** Only 12 of 96 Bangalore postings named a skill, and 5 a work mode.
- **Thin India pay.** 6 of 96 (6%) disclosed pay, so that band is Low. In Texas, 383 of 500 showed only Adzuna's estimate.
- **Demand-only outlook.** There is no supply data.
- **Model judgement.** Skill grouping once merged VB.NET into .NET. Numbers are checked, wording is not: Texas reads a 50% on-site share of 111 postings as "a preference".
- **Tags rest on different evidence.** Bangalore's open-jobs insight is High (202 jobs); its outlook is Medium (no pay spread).

Earlier test runs also showed:

- Demand depends on the window: Software Engineer, Bangalore had 724 open jobs over 7 days and 2,447 over 30.
- Title matching let an "AI Trainer" ad count as Software Engineer.
- Matching repeats on text alone collapsed 131 of 500 ads, 87 with a different title, so titles must match too.

## Where this differs from the specification

- We always batch, not only above 200 postings: one code path.
- One clarifying round, to avoid an interrogation.
- The salary histogram is a fixed fetch: in live runs the model never chose to call it.
- The salary band uses only postings that disclose pay, so no off-the-shelf salary product is the core.
- Skill concentration was dropped from the outlook: shares from short extracts mean little.

## What's next

1. A jobs source with full ad text.
2. A hiring-pace signal from an untrimmed sample.
3. Talent-supply data, so "Hard to fill" can mean scarce people.
4. Cheaper models, after an evaluation set: `gpt-4o-mini` missed postings.
5. Labelled postings to calibrate the thresholds.
