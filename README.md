# Talent Market Scout

A LangGraph agent that takes a hiring request like "Data Analyst, Bangalore", asks
follow-up questions when the request is ambiguous, pulls live job postings from two job
APIs, and writes a short market brief: how many jobs are open, what they pay, which skills
employers ask for, and how hard the role will be to hire.

Every number in the brief is computed in Python from the postings, and every insight
points to the facts (and through them, the postings) it rests on. The model plans,
chooses the tool calls, tags postings and writes the prose; it never produces a figure.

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
    fetch --> search["search (ToolNode: search_adzuna, search_google_jobs)"]
    search --> collect
    collect -. new postings .-> analyse_batch["analyse_batch x N (Send)"]
    collect -. nothing new .-> tally
    analyse_batch --> tally
    tally -. too few relevant, retries left .-> broaden
    broaden --> fetch
    tally -. enough, or retries used .-> measure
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
| `fetch` | The model, bound to both job tools, decides which to call, for which titles and how many ads. |
| `search` | A `ToolNode` that runs those calls in parallel. |
| `collect` | Merges results into state (deduplicated by a reducer across retries and sources) and keeps postings whose title matches the plan. |
| `analyse_batch` | One parallel branch per 25 postings via `Send`: tags relevance, seniority, skills, and any salary written in the ad text. Postings tagged on an earlier attempt are not sent again. |
| `tally` | Join point after the batches. Counts the postings the model confirmed as the requested role. |
| `broaden` | Structured LLM call that widens the plan (more titles, wider area, longer window). At most twice. |
| `measure` | Pure Python: demand, recency, employers, pay (median and middle 50%), disclosure, skills, outlook score. Each result is a `Fact`. |
| `write_brief` | Structured LLM call that turns the facts into a summary, insights, a title and lead skills. |
| `check_brief` | Grounding check: any number in the draft that is not in the facts it cites sends it back for one rewrite. |
| `finish` | Assembles the final `MarketBrief`, renders Markdown, saves preferences. |

The state schema is in `scout/state.py`, with a comment on every field.

### Job sources

| Tool | Source | Strength | Limit |
|---|---|---|---|
| `search_adzuna` | [Adzuna](https://developer.adzuna.com) `/search`, title match | Total match count (market size); 50 ads per request | Descriptions cut to about 500 characters |
| `search_google_jobs` | [JSearch](https://www.openwebninja.com/api/jsearch) `/search-v2` (Google for Jobs: LinkedIn, Indeed, Glassdoor, career sites) | Full descriptions, so far better skill and pay evidence | No total count; 10 ads per request |

Both return the same `Posting` model. The tool descriptions tell the model what each is
good for, and it picks per run; if one fails (bad key, quota used up), the run continues
on the other and the run notes say so. Neither source's salary or top-employer aggregates
are used: those would make this an off-the-shelf salary product.

### Decisions worth knowing

- **Numbers come from code, words from the model.** The LLM gets a numbered list of facts
  and must cite them. Confidence and posting counts are attached in Python from the cited
  facts, so the model cannot inflate them. `check_brief` catches invented numbers.
- **Routing decisions live in the graph**, as conditional edges: `route_after_assess`
  (clarify or skip) and `route_after_tally` (broaden or continue). `route_after_collect`
  fans out the batches, and `route_after_check` drives the rewrite.
- **"Enough postings" counts relevant postings, not hits.** The decision runs after the
  model has tagged relevance, so a search that returns 100 ads of the wrong job still
  broadens. The bar is 30, the same as High confidence.
- **Pay the model reads must be in the ad.** When a source has no salary field, the tagger
  reads the range from the text ("$120K-$150K", "12-18 LPA"). `pay.stated_in` only keeps a
  figure that is actually written in that posting.
- **Dedupe is a state reducer.** `postings` is keyed by title, employer and city (with
  aliases such as Bengaluru/Bangalore), so the same job from both APIs, or found again on a
  retry, counts once.
- **Batches of 25.** The spec asks for batching above 200; full descriptions are long, and
  smaller batches keep each structured response short and inside the timeout.

### Confidence and outlook

| Tag | Rule | Why |
|---|---|---|
| High | 30+ postings behind the finding | At n=30 a share's worst-case 95% margin is about ±18 points: safe to share. |
| Medium | 10-29 postings | Margin up to about ±31 points: share with a caveat. |
| Low | under 10 | Directional only. |

Salary drops one level when the middle 50% is wider than 60% of the median (mixed
evidence), and no salary band is recommended from fewer than 5 postings. An insight takes
the lowest confidence of the facts it cites.

The hiring outlook is scored from 0 to 5 in `stats.outlook()`: live ad volume on Adzuna
(0-2), share of postings under a week old, number of distinct employers, and share of
senior roles. 0-1 is Favourable, 2-3 Competitive, 4-5 Hard to fill. The model only writes
the one-line reason.

### Messy data and failures

| Case | Handling |
|---|---|
| More than 200 postings | Parallel batches with `Send`; capped at the newest 400. |
| Few postings | Broadens twice, then continues and says so in the run notes; confidence tags follow. |
| Vague request or answer | Asks again once; then proceeds on stated assumptions. |
| Location outside the 19 supported countries | Asks which country to use. |
| Hourly, weekly, monthly or annual pay | Period from the source field, then the text, else the size of the figure; all converted to one period. Adzuna's predicted salaries are excluded. |
| Pay in another currency | Converted at the ECB reference rate (Frankfurter API), noted in the brief. |
| Rate limits, timeouts, 5xx | Exponential backoff honouring `Retry-After`; a 12-hour disk cache avoids repeat calls. |
| One job API down or out of quota | The other carries the run; the failed search is listed in the run notes. |
| Bad API keys everywhere | No pointless retries; the brief says the APIs refused the searches. |
| Malformed or failed model output | Pydantic validation and one retry, then the next model in the chain. If all fail, the writer falls back to listing the facts, and a failed batch is noted. |

## Setup

Requires Python 3.11+.

```bash
python -m venv .venv && source .venv/bin/activate
pip install -e ".[dev]"
cp .env.example .env   # add GEMINI_API_KEY_1, ADZUNA_APP_ID, ADZUNA_APP_KEY, JSEARCH_API_KEY
```

Keys, all free and none needs a card: Gemini from
[Google AI Studio](https://aistudio.google.com/apikey), Adzuna from
[developer.adzuna.com](https://developer.adzuna.com/signup), JSearch from
[OpenWeb Ninja](https://app.openwebninja.com/api/jsearch). Either job source alone is
enough; the agent uses whichever answers.

Models are tried in order: `gemini-3.5-flash-lite`, then `gemini-3.1-flash-lite`, then
`gemini-3.8-flash` (`SCOUT_MODELS`). The Flash-Lite models have the largest free quota
(15 requests a minute, 500 a day, per Google Cloud project); a run uses 8-12. Every key in
`GEMINI_API_KEY_1`, `_2`, ... is tried before moving to the next model, and keys from
different projects add their quotas. Adzuna's trial key allows 25 calls, JSearch 200
requests a month (one per 10 ads). Set `SCOUT_MAX_ADS=50` on trial keys. Responses are
cached for 12 hours in `.cache/`, so repeating a run costs nothing.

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

Tests run offline with a scripted model and mocked job APIs:

```bash
pytest
```

## Samples

- `samples/data-analyst-bangalore/`: a clear request that goes straight through.
- `samples/engineer-texas/`: an ambiguous request that triggers the clarifying pause.

Each folder has `brief.json`, `brief.md` and `questions.md`.

## Known limitations

- Pay is rarely stated in Indian postings (4% in the Bangalore sample), so Indian briefs
  usually carry no salary band. The brief says so instead of guessing.
- Postings show demand, not supply. The outlook measures how hard employers compete for a
  profile; it cannot see how many candidates exist.
- Adzuna's snippets are short, so skill counts lean on the Google Jobs postings. If JSearch
  is unavailable, skill shares drop.
- Pay-period detection from the size of a figure can misread edge cases (a high monthly
  salary in INR can look like a low annual one) when neither the source nor the text
  states the period.
- Dedupe needs the same title, employer and city. The same job reworded across boards
  counts twice.
- Run state lives in memory (`MemorySaver`), so a paused run does not survive a server
  restart. Preferences do (SQLite store).
- Free quotas cap usage: about 40 runs a day per Gemini project, 25 Adzuna trial calls and
  about 30 runs a month on JSearch's free tier.
