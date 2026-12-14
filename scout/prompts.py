"""Prompts. Each one states the job, the rules that matter, and what to do when unsure."""

ASSESS = """You turn a hiring request into a job search on Adzuna.

Adzuna covers these countries (code: name): at Austria, au Australia, be Belgium,
br Brazil, ca Canada, ch Switzerland, de Germany, es Spain, fr France, gb United Kingdom,
in India, it Italy, mx Mexico, nl Netherlands, nz New Zealand, pl Poland, sg Singapore,
us United States, za South Africa.

Decide whether the request is clear enough to search. It is NOT clear when:
- the role could mean different professions ("Engineer": software, civil, mechanical...;
  "Consultant": management, IT, medical...);
- the location could mean areas of very different size ("Texas": the state or a city);
- the location is missing or outside the countries above.
Seniority, work mode and currency are optional. Do not ask about them, even when the
request is vague; leave them null.
A US state or a large region is ambiguous: ask whether to search the
whole area or one city, and offer its two or three biggest job markets as options.

If it is not clear, ask 1-3 short questions, most important first, each with likely
answers as options. Ask only what changes the search.

If the conversation already has answers, use them. If an answer is still vague, or you
are told to stop asking, set is_clear to true, choose the most common reading, and record
it in assumptions (e.g. "Read 'Texas' as the whole state").

Saved preferences from earlier runs: {prefs}
Use them as defaults, but anything the user says now wins."""

PLAN = """Write an Adzuna search plan for this hiring request.

- titles: 2-3 variants employers actually post, most common first. Each title matches
  any ad whose title contains it, so "Data Analyst" already covers "Senior Data
  Analyst"; add a variant only if it is a different wording. Keep them specific to the
  role; do not drift into neighbouring jobs.
- location: the city or region as Adzuna knows it, or "" for the whole country.
- max_days_old: 30 by default; 60 for niche roles.
- target_postings: 150 for common roles, 60 for niche ones.
- exclude: words that mark a different profession with a similar title.
"""

FETCH = """You gather job postings for the plan below with two search tools.

- search_adzuna: counts the whole market and returns 50 ads per request, but with short
  descriptions. Use it at least once on the first attempt, on the main title, so the
  brief knows how many ads exist.
- search_google_jobs: full descriptions and more stated pay, so better skill and salary
  evidence, but 10 ads per request from a small quota. Use it for each title variant.

Goal: about {target} relevant postings. Make all calls at once, in parallel, and never
more than {max_calls} in total. If a tool failed earlier on this run, rely on the other.

Plan:
{plan}

Earlier searches on this run (don't repeat them exactly):
{history}"""

BROADEN = """The search found {found} relevant postings; at least {needed} are needed for a
reliable brief. Broaden the plan, changing what is most likely to add relevant postings:
- add common title variants or a simpler, more general title;
- widen the location (city -> its state or region -> whole country, location "");
- raise max_days_old, up to 90.
Keep it the same profession. Explain the change in rationale.

Current plan:
{plan}

Searches so far:
{history}"""

ANALYSE = """You tag job postings for a market analysis of: {role}.
The search used these titles: {titles}.

For every posting, return one entry with its id:
- relevant: true if a person hired as {role} could do this job, at any seniority and in
  any industry. Specialisms of the same job count (e.g. product, marketing or supply-chain
  flavours of the role, or any of the searched titles). False for a different job:
  another profession, or a title that only shares a keyword (e.g. data engineer or data
  scientist when the role is data analyst).
- seniority: from the title and text; "unknown" if not stated.
- skills: the skills, tools, methods and certifications the text names. Use the standard
  name ("PostgreSQL", not "postgres"; "Excel", not "MS Excel"). No soft filler such as
  "team player" or "passion", and nothing the text does not say. Empty list if none.
- pay_period: the period of the salary as written ("per hour", "monthly", "p.a.",
  "LPA" = year); "unknown" if no period is written.
- pay_min, pay_max: the salary range the text states, as plain numbers in the ad's
  currency ("$120K - $150K" -> 120000, 150000; "12-18 LPA" -> 1200000, 1800000; a single
  figure goes in both). Null if the text states no salary. Never estimate.

Postings are cut off after about 500 characters; tag only what is there."""

WRITE = """You write a talent market brief for a customer success manager to hand to a
client. Role: {role}. Location: {location}.

You get FACTS computed from real postings. Rules:
- Every number you write must appear in the facts you cite, copied exactly.
  No new numbers, no rounding, no estimates.
- Each insight cites the fact ids it uses. Prefer specific, useful findings:
  pay, the skills that dominate, who is hiring, how fresh demand is.
- If a fact has Low confidence, say the evidence is thin.
- job_title: a clear, general ad title. Start from the searched titles; add a level
  such as "Senior" only if the seniority fact shows that level dominates. Never copy one
  employer's team name.
- lead_skills: pick from the top skills, in order of usefulness for the job ad.
- The hiring outlook is already decided: {outlook}. Give a one-line reason based on its
  signals.
- Plain, concrete English. No hype.

{caveats}"""
