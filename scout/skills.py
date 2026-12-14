"""Skill name canonicalisation, so "Postgres", "PostgreSQL" and "postgre sql" count once.

Two layers: a punctuation-blind key merges spelling variants (Node.js / nodejs / Node JS),
and a short alias table merges names that differ in words (k8s / Kubernetes).
"""

import re
from collections import Counter, defaultdict

ALIASES = {
    "postgres": "PostgreSQL",
    "postgresql": "PostgreSQL",
    "postgre": "PostgreSQL",
    "mssql": "SQL Server",
    "sqlserver": "SQL Server",
    "microsoftsqlserver": "SQL Server",
    "mysql": "MySQL",
    "mongo": "MongoDB",
    "mongodb": "MongoDB",
    "js": "JavaScript",
    "javascript": "JavaScript",
    "ecmascript": "JavaScript",
    "ts": "TypeScript",
    "typescript": "TypeScript",
    "node": "Node.js",
    "nodejs": "Node.js",
    "react": "React",
    "reactjs": "React",
    "vue": "Vue.js",
    "vuejs": "Vue.js",
    "angularjs": "Angular",
    "angular": "Angular",
    "golang": "Go",
    "go": "Go",
    "py": "Python",
    "python": "Python",
    "python3": "Python",
    "k8s": "Kubernetes",
    "kubernetes": "Kubernetes",
    "docker": "Docker",
    "aws": "AWS",
    "amazonwebservices": "AWS",
    "gcp": "GCP",
    "googlecloud": "GCP",
    "googlecloudplatform": "GCP",
    "azure": "Azure",
    "microsoftazure": "Azure",
    "excel": "Excel",
    "msexcel": "Excel",
    "microsoftexcel": "Excel",
    "advancedexcel": "Excel",
    "powerbi": "Power BI",
    "microsoftpowerbi": "Power BI",
    "tableau": "Tableau",
    "ml": "Machine Learning",
    "machinelearning": "Machine Learning",
    "ai": "AI",
    "artificialintelligence": "AI",
    "genai": "Generative AI",
    "generativeai": "Generative AI",
    "llm": "LLMs",
    "llms": "LLMs",
    "nlp": "NLP",
    "naturallanguageprocessing": "NLP",
    "cicd": "CI/CD",
    "ci": "CI/CD",
    "git": "Git",
    "github": "Git",
    "restapi": "REST APIs",
    "restapis": "REST APIs",
    "rest": "REST APIs",
    "autocad": "AutoCAD",
    "solidworks": "SolidWorks",
    "sap": "SAP",
    "communication": "Communication",
    "communicationskills": "Communication",
    "stakeholdermanagement": "Stakeholder management",
}


def key(name: str) -> str:
    return re.sub(r"[\s.\-_/]+", "", name.lower())


def canonical(name: str) -> str:
    return ALIASES.get(key(name), name.strip())


def count_skills(skills_by_posting: dict[str, list[str]]) -> list[tuple[str, list[str]]]:
    """Return (skill, posting_ids) pairs, most requested first, each posting counted once.

    The display name is the alias target if there is one, otherwise the spelling used
    by most postings.
    """
    postings_for: dict[str, set[str]] = defaultdict(set)
    spellings: dict[str, Counter] = defaultdict(Counter)
    for posting_id, skills in skills_by_posting.items():
        for raw in skills:
            if not raw.strip():
                continue
            name = canonical(raw)
            k = key(name)
            postings_for[k].add(posting_id)
            spellings[k][name] += 1

    ranked = sorted(postings_for, key=lambda k: (-len(postings_for[k]), k))
    return [(spellings[k].most_common(1)[0][0], sorted(postings_for[k])) for k in ranked]
