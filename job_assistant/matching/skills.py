"""Skill vocabulary, alias normalization and text detection.

Detection is vocabulary-based: we only ever report skills that literally appear in the
text we scanned, which keeps extraction grounded. Extend :data:`SKILL_ALIASES` freely.
"""

from __future__ import annotations

import re
from collections.abc import Iterable
from functools import lru_cache

# canonical name -> aliases (all lowercase). Canonical names are what we store.
SKILL_ALIASES: dict[str, list[str]] = {
    # languages
    "python": ["python3", "python 3"],
    "java": [],
    "javascript": ["js", "ecmascript"],
    "typescript": ["ts"],
    "go": ["golang"],
    "rust": [],
    "c": [],
    "c++": ["cpp"],
    "c#": ["csharp", "c sharp"],
    "ruby": [],
    "php": [],
    "kotlin": [],
    "swift": [],
    "scala": [],
    "r": [],
    "matlab": [],
    "bash": ["shell scripting", "shell"],
    "powershell": [],
    "sql": ["t-sql", "pl/sql", "plsql"],
    "html": ["html5"],
    "css": ["css3"],
    # web / frameworks
    "react": ["react.js", "reactjs"],
    "angular": ["angularjs"],
    "vue": ["vue.js", "vuejs"],
    "next.js": ["nextjs"],
    "node.js": ["node", "nodejs"],
    "express": ["express.js"],
    "django": [],
    "flask": [],
    "fastapi": [],
    "spring": ["spring boot"],
    ".net": ["dotnet", "asp.net"],
    "rails": ["ruby on rails"],
    "graphql": [],
    "rest apis": ["rest", "restful", "rest api", "restful apis"],
    "grpc": [],
    # data
    "postgresql": ["postgres"],
    "mysql": [],
    "sqlite": [],
    "mongodb": ["mongo"],
    "redis": [],
    "elasticsearch": ["elastic search", "opensearch"],
    "kafka": ["apache kafka"],
    "spark": ["apache spark", "pyspark"],
    "hadoop": [],
    "airflow": ["apache airflow"],
    "dbt": [],
    "snowflake": [],
    "bigquery": [],
    "redshift": [],
    "databricks": [],
    "pandas": [],
    "numpy": [],
    "scikit-learn": ["sklearn", "scikit learn"],
    "tensorflow": [],
    "pytorch": ["torch"],
    "machine learning": ["ml"],
    "deep learning": [],
    "nlp": ["natural language processing"],
    "computer vision": [],
    "llms": ["llm", "large language models", "large language model"],
    "data analysis": ["data analytics"],
    "statistics": ["statistical analysis"],
    "etl": ["elt"],
    "tableau": [],
    "power bi": ["powerbi"],
    "excel": ["microsoft excel"],
    "looker": [],
    # cloud / devops
    "aws": ["amazon web services"],
    "gcp": ["google cloud", "google cloud platform"],
    "azure": ["microsoft azure"],
    "docker": ["containers"],
    "kubernetes": ["k8s"],
    "terraform": [],
    "ansible": [],
    "ci/cd": ["cicd", "ci cd", "continuous integration"],
    "jenkins": [],
    "github actions": [],
    "linux": ["unix"],
    "git": ["github", "gitlab"],
    "microservices": ["microservice"],
    "distributed systems": [],
    "serverless": ["lambda"],
    "observability": ["monitoring", "prometheus", "grafana", "datadog"],
    # practices / other
    "agile": ["scrum", "kanban"],
    "testing": ["unit testing", "pytest", "jest", "test automation"],
    "security": ["cybersecurity", "application security", "infosec"],
    "system design": [],
    "api design": [],
    "data structures": ["algorithms"],
    "figma": [],
    "jira": [],
    "salesforce": [],
    "sap": [],
    "project management": [],
    "product management": [],
    "communication": ["communication skills"],
    "leadership": ["team leadership"],
}

# Aliases that are too ambiguous to detect on their own in free text
# (they are still accepted when *normalizing* a skill the user typed).
_AMBIGUOUS_DETECTION = {
    "c",
    "r",
    "go",
    "ts",
    "js",
    "ml",
    "rest",
    "node",
    "shell",
    "lambda",
    "containers",
    "monitoring",
    "spring",
    "express",
    "swift",
    "github",
    "gitlab",
    "unix",
    "torch",
    "llm",
    "sap",
}


@lru_cache(maxsize=1)
def _alias_index() -> dict[str, str]:
    index: dict[str, str] = {}
    for canonical, aliases in SKILL_ALIASES.items():
        index[canonical] = canonical
        for alias in aliases:
            index[alias] = canonical
    return index


def normalize_skill(name: str) -> str:
    """Map a skill name/alias to its canonical form (unknown skills are lowercased)."""
    key = " ".join(name.strip().lower().split())
    return _alias_index().get(key, key)


def normalize_skills(names: Iterable[str]) -> set[str]:
    return {normalize_skill(n) for n in names if n and n.strip()}


def _pattern_for(term: str) -> re.Pattern[str]:
    escaped = re.escape(term)
    return re.compile(
        rf"(?<![A-Za-z0-9+#.]){escaped}(?![A-Za-z0-9+#]|\.[A-Za-z0-9])", re.IGNORECASE
    )


@lru_cache(maxsize=1)
def _detection_patterns() -> list[tuple[str, re.Pattern[str]]]:
    patterns: list[tuple[str, re.Pattern[str]]] = []
    for alias, canonical in _alias_index().items():
        if alias in _AMBIGUOUS_DETECTION:
            continue
        patterns.append((canonical, _pattern_for(alias)))
    # Special-case short/ambiguous names with context-sensitive patterns.
    patterns.append(("go", re.compile(r"\bgolang\b|\bGo\b(?= ?(?:language|developer|,|/|\)))")))
    patterns.append(("c", re.compile(r"(?<![A-Za-z0-9])C(?=[,/)]| and C\+\+| programming)")))
    patterns.append(("r", re.compile(r"(?<![A-Za-z0-9])R(?=[,/)]| programming| language)")))
    patterns.append(("typescript", re.compile(r"(?<![A-Za-z0-9])TS(?![A-Za-z0-9])")))
    patterns.append(("node.js", re.compile(r"\bNode(?:\.js|JS)?\b")))
    patterns.append(("rest apis", re.compile(r"\bREST(?:ful)?\b")))
    patterns.append(("machine learning", re.compile(r"(?<![A-Za-z0-9])ML(?![A-Za-z0-9])")))
    patterns.append(("git", re.compile(r"\bGit(?:Hub|Lab)?\b")))
    patterns.append(("llms", re.compile(r"\bLLMs?\b")))
    patterns.append(("spring", re.compile(r"\bSpring(?: Boot| Framework)\b")))
    patterns.append(("serverless", re.compile(r"\bAWS Lambda\b")))
    return patterns


def detect_skills(text: str) -> list[str]:
    """Return canonical skills literally mentioned in ``text`` (ordered by first mention)."""
    found: dict[str, int] = {}
    for canonical, pattern in _detection_patterns():
        match = pattern.search(text)
        if match and (canonical not in found or match.start() < found[canonical]):
            found[canonical] = match.start()
    return sorted(found, key=found.__getitem__)


def skill_in_text(skill: str, text: str) -> bool:
    """Grounding check: does ``skill`` (or one of its aliases) literally occur in ``text``?"""
    canonical = normalize_skill(skill)
    terms = {skill.strip().lower(), canonical, *SKILL_ALIASES.get(canonical, [])}
    return any(_pattern_for(t).search(text) for t in terms if t)
