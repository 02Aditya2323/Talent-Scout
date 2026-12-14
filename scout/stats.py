"""Every number in the brief is computed here, from postings, never by the LLM.

Confidence thresholds: High needs 30+ postings, Medium 10+, Low below that. At n=30 a
share has a worst-case 95% margin of about +/-18 points, at n=10 about +/-31 points, so
30 is where a share is safe to repeat to a client and 10 is where it is still directional.
"""

import re
import statistics
from collections import Counter
from datetime import UTC, datetime

from pydantic import BaseModel

from .pay import annual_pay, per_period, with_text_pay
from .schemas import Confidence, Fact, Outlook, PayPeriod, Posting, PostingTags, SalaryBand
from .skills import count_skills

HIGH, MEDIUM = 30, 10
MIN_BAND = 5  # postings that state pay before a salary band is recommended
TOP_SKILLS = 8
REMOTE = re.compile(r"\b(remote|hybrid|work from home|wfh)\b", re.I)


class Market(BaseModel):
    facts: list[Fact]
    salary_band: SalaryBand | None
    titles: list[str]
    skills: list[str]
    outlook: Outlook
    outlook_signals: list[str]
    outlook_confidence: Confidence


def by_count(n: int) -> Confidence:
    return "High" if n >= HIGH else "Medium" if n >= MEDIUM else "Low"


def downgrade(level: Confidence) -> Confidence:
    return {"High": "Medium", "Medium": "Low", "Low": "Low"}[level]


def lowest(levels: list[Confidence]) -> Confidence:
    order = ["Low", "Medium", "High"]
    return min(levels, key=order.index) if levels else "Low"


def money(value: float, currency: str) -> str:
    return f"{currency} {value:,.2f}" if value < 1000 else f"{currency} {round(value, -3):,.0f}"


def pct(part: int, whole: int) -> int:
    return round(100 * part / whole) if whole else 0


def analyse_market(
    postings: list[Posting],
    tags: dict[str, PostingTags],
    *,
    currency: str,
    display_currency: str | None = None,
    fx: float = 1.0,
    period: PayPeriod = "year",
    window_days: int = 30,
    market_total: int = 0,
    now: datetime | None = None,
) -> Market:
    now = now or datetime.now(UTC)
    n = len(postings)
    ids = [p.id for p in postings]
    facts: list[Fact] = []

    def add(label: str, value: str, posting_ids: list[str], confidence: Confidence | None = None):
        facts.append(
            Fact(
                id=f"F{len(facts) + 1}",
                label=label,
                value=value,
                postings=len(posting_ids),
                confidence=confidence or by_count(len(posting_ids)),
                posting_ids=posting_ids,
            )
        )

    volume_text = f"{n} relevant postings analysed from the last {window_days} days"
    if market_total:
        volume_text += f"; Adzuna lists {market_total:,} ads matching the search"
    add("Demand", volume_text, ids)
    if not n:
        return Market(
            facts=facts,
            salary_band=None,
            titles=[],
            skills=[],
            outlook="Hard to fill",
            outlook_signals=["No relevant postings found, so demand cannot be measured"],
            outlook_confidence="Low",
        )

    # Recency
    ages = [max((now - p.created).days, 0) for p in postings]
    last_week = [p.id for p, age in zip(postings, ages, strict=True) if age <= 7]
    add(
        "Recency",
        f"{pct(len(last_week), n)}% posted in the last 7 days; "
        f"median posting age {statistics.median(ages):.0f} days",
        ids,
    )

    # Employers
    by_employer = Counter(p.company for p in postings if p.company)
    top = by_employer.most_common(5)
    add(
        "Top employers",
        f"{len(by_employer)} distinct employers; top: "
        + ", ".join(f"{name} ({count})" for name, count in top),
        ids,  # the ranking is read from every posting, not just the top five
    )

    # Compensation
    paid: list[tuple[str, float]] = []
    for p in postings:
        tag = tags.get(p.id)
        if tag:
            p = with_text_pay(p, tag.pay_min, tag.pay_max)
        if (annual := annual_pay(p, currency, tag.pay_period if tag else "unknown")) is not None:
            paid.append((p.id, per_period(annual * fx, period)))
    pay_ids = [pid for pid, _ in paid]
    shown = display_currency or currency
    add(
        "Pay disclosure",
        f"{pct(len(paid), n)}% of postings state a salary ({len(paid)} of {n})",
        ids,
    )
    band = None
    if len(paid) >= 2:
        values = sorted(v for _, v in paid)
        p25, median, p75 = statistics.quantiles(values, n=4, method="inclusive")
        spread = (p75 - p25) / median if median else 1.0
        confidence = by_count(len(paid))
        if spread > 0.6:
            confidence = downgrade(confidence)
        if len(paid) >= MIN_BAND:  # fewer than this is a data point, not a band to recommend
            band = SalaryBand(
                currency=shown,
                period=period,
                low=p25,
                median=median,
                high=p75,
                postings_with_pay=len(paid),
                disclosed_share=round(len(paid) / n, 3),
            )
        add(
            "Salary",
            f"median {money(median, shown)} per {period}; "
            f"middle 50% {money(p25, shown)} to {money(p75, shown)} ({len(paid)} postings)",
            pay_ids,
            confidence,
        )

    # Seniority, contract, work mode
    levels = Counter(tags[p.id].seniority for p in postings if p.id in tags)
    senior = [pid for pid in ids if pid in tags and tags[pid].seniority in ("senior", "lead")]
    if levels:
        mix = ", ".join(
            f"{lvl} {pct(c, n)}%" for lvl, c in levels.most_common() if lvl != "unknown"
        )
        add("Seniority mix", mix or "seniority not stated", ids)
    full_time = [p.id for p in postings if p.contract_time == "full_time"]
    contract = [p.id for p in postings if p.contract_type == "contract"]
    if full_time or contract:
        add(
            "Contract terms",
            f"{pct(len(full_time), n)}% full-time, {pct(len(contract), n)}% fixed-term contract",
            ids,
        )
    remote = [p.id for p in postings if p.remote or REMOTE.search(f"{p.title} {p.description}")]
    add("Work mode", f"{pct(len(remote), n)}% mention remote or hybrid work", ids)

    # Skills
    skill_counts = count_skills({p.id: tags[p.id].skills for p in postings if p.id in tags})
    for skill, skill_ids in skill_counts[:TOP_SKILLS]:
        add(
            f"Skill: {skill}",
            f"{skill} requested in {len(skill_ids)} of {n} postings ({pct(len(skill_ids), n)}%)",
            skill_ids,
            lowest([by_count(len(skill_ids)), by_count(n)]),
        )

    titles = [t for t, _ in Counter(p.title for p in postings).most_common(5)]
    rating, signals = outlook(
        market_total=market_total,
        fresh_share=len(last_week) / n,
        employers=len(by_employer),
        senior_share=len(senior) / n,
    )
    return Market(
        facts=facts,
        salary_band=band,
        titles=titles,
        skills=[skill for skill, _ in skill_counts[:TOP_SKILLS]],
        outlook=rating,
        outlook_signals=signals,
        outlook_confidence=by_count(n),
    )


def outlook(
    *, market_total: int, fresh_share: float, employers: int, senior_share: float
) -> tuple[Outlook, list[str]]:
    """Score demand-side pressure from 0 to 5 and map it to a rating.

    Adzuna shows demand, not supply, so this measures how hard employers are competing
    for the profile. 0-1 is Favourable, 2-3 Competitive, 4-5 Hard to fill.
    """
    volume = 2 if market_total >= 1000 else 1 if market_total >= 200 else 0
    volume_text = (
        f"{market_total:,} live ads match the search"
        if market_total
        else "total ad volume unknown (Adzuna gave no count)"
    )
    checks = [
        (volume, volume_text),
        (int(fresh_share >= 0.4), f"{fresh_share:.0%} of postings are under a week old"),
        (int(employers >= 30), f"{employers} different employers are hiring"),
        (int(senior_share >= 0.5), f"{senior_share:.0%} of roles are senior or lead"),
    ]
    score = sum(points for points, _ in checks)
    rating: Outlook = (
        "Favourable" if score <= 1 else "Competitive" if score <= 3 else "Hard to fill"
    )
    return rating, [f"{text} (+{points})" for points, text in checks]
