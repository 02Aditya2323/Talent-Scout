# Talent Market Scout

A LangGraph agent that takes a hiring request like "Data Analyst, Bangalore", asks
follow-up questions when the request is ambiguous, pulls live job postings from Adzuna,
and writes a short market brief: how many jobs are open, what they pay, which skills
employers ask for, and how hard the role will be to hire.

Every number in the brief is computed in Python from the postings, and every insight
points to the facts (and through them, the postings) it rests on. The model plans,
calls the tools, tags postings and writes the prose; it never produces a figure.

## How it works

```mermaid
graph TD
    START([start]) --> intake
    intake --> assess
    assess -. unclear .-> clarify[["clarify (pause)"]]
    clarify --> assess
    assess -. clear .-> plan
    plan --> review_plan[["review_plan (pause)"]]
    review_plan --> fetch
    fetch --> search["search (ToolNode: search_jobs)"]
    search --> collect
    collect -. too few, retries left .-> broaden
    broaden --> fetch
    collect -. enough, or retries used .-> analyse_batch["analyse_batch x N (Send)"]
    collect -. nothing to analyse .-> measure
    analyse_batch --> measure
    measure --> write_brief
    write_brief --> check_brief
    check_brief -. ungrounded number .-> write_brief
    check_brief -. grounded .-> finish
    finish --> END([end])
```

| Node | What it does |
|---|---|
| `intake` | Loads the user's saved preferences (currency, pay period, country) from the LangGraph Store. |
| `assess` | Structured LLM call: parses role, location and country and decides whether the request is clear. |
| `clarify` | `interrupt()` with 1-3 questions. Resumes with `Command(resume=answers)` and goes back to `assess`. After two rounds it stops asking and records its assumptions. |
| `plan` | Structured LLM call: title variants, location, date window, target count, words to exclude. |
| `review_plan` | Second `interrupt()`: approve the plan or edit any field. Can be turned off per run. |
| `fetch` | The model, bound to the `search_jobs` tool, decides which searches to run and how many pages. |
| `search` | A `ToolNode` that runs those calls in parallel against Adzuna. |
| `collect` | Merges results into state (deduplicated by a reducer), applies a title filter, counts what looks relevant. |
| `broaden` | Structured LLM call that widens the plan (more titles, wider area, longer window). At most twice. |
| `analyse_batch` | One parallel branch per 50 postings via `Send`: tags relevance, seniority, skills and the pay period stated in the text. |
| `measure` | Pure Python: demand, recency, employers, pay (median and middle 50%), disclosure, skills, outlook score. Each result is a `Fact`. |
| `write_brief` | Structured LLM call that turns the facts into a summary, insights, a title and lead skills. |
| `check_brief` | Grounding check: any number in the draft that is not in the facts it cites sends it back for one rewrite. |
| `finish` | Assembles the final `MarketBrief`, renders Markdown, saves preferences. |

The state schema is in `scout/state.py`, with a comment on every field.

### Decisions worth knowing

- **Numbers come from code, words from the model.** The LLM gets a numbered list of facts
  and must cite them. Confidence and posting counts are attached in Python from the cited
  facts, so the model cannot inflate them. `check_brief` catches invented numbers.
- **Two routing decisions live in the graph**, as conditional edges:
  `route_after_assess` (clarify or skip) and `route_after_collect` (broaden, analyse, or
  skip analysis when nothing was found). A third, `route_after_check`, drives the rewrite.
- **"Enough postings" is 30**, the same bar as High confidence, so a run only stops
  searching once its findings can be stated firmly.
- **Batches of 50, always.** The spec asks for batching above 200; batching smaller also
  keeps each structured response short, which is where long JSON outputs break.
- **Dedupe is a state reducer.** `postings` is keyed by a title-company-location
  fingerprint, so a retry that finds the same job again (or the same job on two boards)
  adds nothing.
- **Adzuna's own aggregates are not used.** Only `/search` is called; the histogram and
  top-company endpoints would make this an off-the-shelf salary product.

### Confidence and outlook

| Tag | Rule | Why |
|---|---|---|
| High | 30+ postings behind the finding | At n=30 a share's worst-case 95% margin is about ±18 points: safe to share. |
| Medium | 10-29 postings | Margin up to about ±31 points: share with a caveat. |
| Low | under 10 | Directional only. |

Salary drops one level when the middle 50% is wider than 60% of the median (mixed
evidence). An insight takes the lowest confidence of the facts it cites.

The hiring outlook is scored from 0 to 5 in `stats.outlook()`: live ad volume (0-2),
share of postings under a week old, number of distinct employers, and share of senior
roles. 0-1 is Favourable, 2-3 Competitive, 4-5 Hard to fill. The model only writes the
one-line reason.

### Messy data and failures

| Case | Handling |
|---|---|
| More than 200 postings | Parallel batches with `Send`; capped at the newest 400. |
| Few postings | Broadens twice, then continues and says so in the run notes; confidence tags follow. |
| Vague request or answer | Asks again once; then proceeds on stated assumptions. |
| Location outside Adzuna's 19 countries | Asks which country to use. |
| Hourly, daily, monthly or annual pay | Period taken from the text when stated, else from the size of the figure; all converted to one period. Adzuna's predicted salaries are excluded. |
| Pay in another currency | Converted at the ECB reference rate (Frankfurter API), noted in the brief. |
| Rate limits, timeouts, 5xx | Exponential backoff honouring `Retry-After`; a 12-hour disk cache avoids repeat calls. |
| Bad API key | No pointless retries; the brief says the API refused the searches. |
| Malformed model output | Pydantic validation, one retry, then the fallback model. If both fail, the writer falls back to listing the facts. |

## Setup

Requires Python 3.11+.

```bash
python -m venv .venv && source .venv/bin/activate
pip install -e ".[dev]"
cp .env.example .env   # add GOOGLE_API_KEY, ADZUNA_APP_ID, ADZUNA_APP_KEY
```

Keys: Gemini from [Google AI Studio](https://aistudio.google.com/apikey), Adzuna from
[developer.adzuna.com](https://developer.adzuna.com/signup). Both have free tiers. The
default model is `gemini-4-hydrogen` with `gemini-3.8-flash` as fallback; override with
`SCOUT_MODEL` and `SCOUT_FALLBACK_MODEL`.

## Run

Web UI:

```bash
uvicorn scout.server:app --reload
# open http://127.0.0.1:8000
```

Terminal:

```bash
scout "Data Analyst, Bangalore"
scout "Engineer, Texas" --out samples/engineer-texas
scout "Product Manager, London" --user aditya --yes   # --yes approves the plan
```

Docker:

```bash
docker build -t talent-scout .
docker run --env-file .env -p 8000:8000 -v scout-data:/data talent-scout
```

Tests run offline with a scripted model and a mocked Adzuna:

```bash
pytest
```

## Samples

- `samples/data-analyst-bangalore/`: a clear request that goes straight through.
- `samples/engineer-texas/`: an ambiguous request that triggers the clarifying pause.

Each folder has `brief.json`, `brief.md` and `questions.md`.

## Known limitations

- Adzuna returns only a snippet of each description (around 500 characters), so skill
  counts undercount skills mentioned further down a posting.
- Postings show demand, not supply. The outlook measures how hard employers compete for a
  profile; it cannot see how many candidates exist.
- Pay-period detection from the size of a figure can misread edge cases (a high monthly
  salary in INR can look like a low annual one) when the text does not state the period.
- Run state lives in memory (`MemorySaver`), so a paused run does not survive a server
  restart. Preferences do (SQLite store).
- The title filter is a heuristic; the model's relevance tag is the real filter, and it
  runs after the "enough postings" decision.
