# Talent Market Scout

A human-in-the-loop LangGraph agent that turns a hiring request into an evidence-backed
talent market brief: how many jobs are open, what they pay, which skills employers want,
and how hard the role will be to hire.

![Talent Market Scout](docs/home.png)

Every number in the brief is computed in Python from real postings, and every finding
links to the ads it was counted from. The model reads, plans, chooses tools and writes;
it never produces a figure.

**Write-up:** [WRITEUP.md](WRITEUP.md) · **Samples:** [samples/](samples/)

## Stack

| Layer | Used |
|---|---|
| Agent | LangGraph `StateGraph`, `interrupt` / `Command(resume=...)`, `Send`, `MemorySaver`, `SqliteStore` |
| LLM | LangChain + Gemini (`gemini-3.5-flash-lite` → `gemini-3.1-flash-lite` → `gemini-3.8-flash`) |
| Structured output | Pydantic v2 via `with_structured_output` |
| Job data | [Adzuna](https://developer.adzuna.com) `/search` and [JSearch](https://www.openwebninja.com/api/jsearch) (Google for Jobs), both as `@tool`s |
| App | FastAPI, streaming NDJSON, plain HTML/CSS/JS UI |
| Quality | pytest (37 offline tests), ruff, Docker |
## Architecture

![Agent graph](docs/graph.png)

## Requirements coverage

| Requirement | Where |
|---|---|
| **Must have** | |
| `StateGraph` with a typed state schema | [`scout/graph.py`](scout/graph.py), [`scout/state.py`](scout/state.py) (every field commented) |
| Clarifying pause with `interrupt()`, resumed by `Command(resume=...)` | `clarify` in [`scout/nodes.py`](scout/nodes.py), resume in [`scout/session.py`](scout/session.py) |
| Checkpointer, same-thread resume | `MemorySaver` in `build_graph` |
| Conditional edges: clarify or skip; enough postings or fetch again | `route_after_assess`, `route_after_tally` |
| Jobs API as a LangChain `@tool` bound to the model | [`scout/tools.py`](scout/tools.py), bound in `fetch` |
| Brief built from Pydantic models, not free text | [`scout/schemas.py`](scout/schemas.py) |
| **Good to have** | |
| Web UI that handles the pause | [`scout/web/`](scout/web), [`scout/server.py`](scout/server.py) |
| Deployable app | [`Dockerfile`](Dockerfile) |
| Second pause: approve or edit the search plan | `review_plan` |
| Parallel batch analysis with `Send` | `route_after_collect` → `analyse_batch` |
| Retries and a fallback model on malformed output | [`scout/llm.py`](scout/llm.py) |
| **Stretch** | |
| Long-term memory with a LangGraph Store | `intake` reads and `finish` writes per-user currency, pay period and country | 






| Node | Job |
|---|---|
| `intake` | Load the user's saved preferences from the Store |
| `assess` | Parse role, location and country; decide if the request is clear |
| `clarify` | **Pause 1.** Ask 1–3 questions; after two vague rounds, proceed on stated assumptions |
| `plan` | Title variants, location, date window, target count, words to exclude |
| `review_plan` | **Pause 2.** Approve or edit the plan before any API call |
| `fetch` → `search` | The model picks which job tools to call; a `ToolNode` runs them in parallel |
| `collect` | Merge and dedupe by title, employer and city; keep title matches |
| `analyse_batch` ×N | Parallel `Send` branches of 25: relevance, seniority, skills, pay stated in the text |
| `tally` | **Decision 2.** Fewer than 30 relevant postings → `broaden` and fetch again, at most twice |
| `measure` | Pure Python: every number in the brief, as numbered facts with their posting IDs |
| `write_brief` → `check_brief` | The model writes findings citing fact IDs; any number not in its facts forces one rewrite |
| `finish` | Assemble the `MarketBrief`, render Markdown, save preferences |

### Key design decisions

- **Numbers in code, words from the model.** `stats.py` computes demand, recency,
  employers, pay (median and middle 50%), disclosure, skills and the outlook. The model
  cites fact IDs, `check_brief` rejects invented numbers, and confidence is attached in
  code from the cited facts.
- **Reducers make retries safe.** `postings` dedupes across retries and both APIs,
  `tags` merges parallel batches, and `notes` / `clarifications` / `searches` append, so
  the run notes come straight from state.
- **"Enough postings" counts relevant postings, not hits.** The decision runs after
  tagging, so 100 ads of the wrong job still trigger a broader search.
- **Two tools, model's choice.** Adzuna reports market size; JSearch returns full ad text
  for skills and pay. Postings travel as the tool artifact, never through the model. If
  one API fails, the other carries the run.
- **Pay read from text must exist in the text.** `pay.stated_in` keeps a figure such as
  "$120K" or "12 LPA" only if it is written in that ad.

### Why two job APIs

Neither source alone gives a full picture, so the agent uses both and lets the model
decide how.

| Need | Adzuna | JSearch (Google for Jobs) |
|---|---|---|
| Market size | Reports the total number of matching ads | No total count |
| Skills | Ad text cut to about 500 characters | Full ad text, including requirements |
| Pay | Salary fields, plus its own estimates (excluded) | Salary fields, and pay written in the ad text |
| Coverage | Adzuna's own listings | LinkedIn, Indeed, Glassdoor and company career sites |

In testing, Adzuna alone found skills in 2 of 31 postings. With both sources, SQL showed
in 29% of 82 Bangalore postings. Postings from both are merged and deduplicated, and if
one API fails, the other carries the run.

### Confidence and outlook

| Tag | Rule | Reason |
|---|---|---|
| High | 30+ postings | A share's worst-case 95% margin is about ±18 points |
| Medium | 10–29 | Up to about ±31 points; share with a caveat |
| Low | under 10 | Directional only |

Salary drops one level when the middle 50% is wider than 60% of the median, and no band is
recommended from fewer than 5 postings. The outlook is a 0–5 score (ad volume 0–2,
freshness, employer count, senior share): 0–1 **Favourable**, 2–3 **Competitive**,
4–5 **Hard to fill**. The model only writes the one-line reason.

### Edge cases

| Case | Handling |
|---|---|
| More than 200 postings | Parallel batches of 25; capped at the newest 400 |
| Niche role or small location | Broadens twice, then continues and says so; confidence tags drop |
| Vague request or vague answer | Asks again once, then proceeds on recorded assumptions |
| Hourly / monthly / annual / missing pay | One period and currency; Adzuna's predicted salaries excluded; ECB rate for conversion |
| Rate limits, timeouts, errors | Backoff honouring `Retry-After`, 12-hour cache, no retry on bad keys, the other API takes over |
| Malformed model output | Pydantic validation, one retry, then the next model and API key |

## The brief

| Live graph while it runs | Brief, where every number opens its source ads |
|---|---|
| ![Running](docs/running.png) | ![Brief](docs/brief.png) |

Each brief is JSON and Markdown: **summary**, **insights** with confidence and posting
counts, **recommendations** (title, salary band, lead skills), **hiring outlook** with
its reason, and **run notes** (questions asked, searches, postings analysed, assumptions).

## Setup

Python 3.11+.

```bash
python -m venv .venv && source .venv/bin/activate
pip install -e ".[dev]"
cp .env.example .env
```

| Key | Get it from (all free, no card) |
|---|---|
| `GEMINI_API_KEY_1` (optional `_2`, …) | [Google AI Studio](https://aistudio.google.com/apikey) |
| `ADZUNA_APP_ID`, `ADZUNA_APP_KEY` | [developer.adzuna.com](https://developer.adzuna.com/signup) |
| `JSEARCH_API_KEY` | [OpenWeb Ninja](https://app.openwebninja.com/api/jsearch) |

Either job API alone is enough. Gemini keys from different projects add their quotas.

## Run

```bash
uvicorn scout.server:app --port 8000                    # web UI → http://127.0.0.1:8000
scout "Engineer, Texas" --out samples/engineer-texas    # terminal
docker build -t talent-scout . && docker run --env-file .env -p 8000:8000 talent-scout
pytest                                                  # offline, no keys needed
```

## Samples

| Run | Shows |
|---|---|
| [`data-analyst-bangalore`](samples/data-analyst-bangalore) | Clear request, straight through: 82 relevant postings, Competitive |
| [`engineer-texas`](samples/engineer-texas) | Ambiguous request, two clarifying questions: Software Engineer in Austin, Hard to fill, USD 165K–176K band |

Each has `brief.json`, `brief.md` and `questions.md`.

## Project layout

```
scout/
  graph.py     graph wiring and checkpointer
  state.py     typed state, reducers, run context
  nodes.py     every node and routing function, in run order
  tools.py     the two job APIs as @tools
  adzuna.py  jsearch.py  http.py   API clients, retries, cache
  stats.py  pay.py  skills.py      all computed numbers
  schemas.py   Pydantic models for LLM output and the brief
  prompts.py  llm.py               prompts, model chain
  session.py  server.py  cli.py    run, resume, stream
  web/         UI
tests/         graph paths and analysis helpers, offline
samples/       two recorded runs
```

## Known limitations

- Indian postings rarely state pay (4% in Bangalore), so those briefs carry no band.
- Postings show demand, not supply; the outlook measures employer competition only.
- Skill depth relies on JSearch's full text; Adzuna snippets are about 500 characters.
- Dedupe needs the same title, employer and city; reworded reposts count twice.
- Paused runs live in memory and do not survive a restart; preferences do.
- Free quotas are small: Adzuna's trial key allows 25 calls, JSearch 200 requests a month.
