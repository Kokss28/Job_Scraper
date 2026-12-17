"""
Strict Job Role & Relevance Matcher.
Filters out unrelated job titles and postings so that search queries
(e.g. 'Python Developer', 'Data Analyst') only retain relevant, authentic roles.
"""

from __future__ import annotations

import re
from typing import Set, Tuple, List, Optional


# ============================================================
# KEYWORD & CATEGORY DEFINITIONS
# ============================================================

UNRELATED_ROLES = {
    "sales": {
        "sales", "business development", "bde", "bdm", "account executive",
        "telecaller", "telesales", "inside sales", "lead generation"
    },
    "hr": {
        "hr", "human resources", "recruiter", "recruitment", "talent acquisition",
        "sourcing specialist", "headhunter", "hrbp"
    },
    "marketing": {
        "seo", "sem", "ppc", "google ads", "meta ads",
        "content writer", "content marketing", "copywriter",
        "digital marketing", "digital marketer", "social media",
        "growth marketing", "performance marketing", "email marketing",
        "brand manager",
    },
    "design": {
        "graphic designer", "ui designer", "ux designer",
        "ui ux", "product designer", "visual designer",
    },
    "operations_finance": {
        "accountant", "accounting", "auditor", "chartered accountant",
        "billing", "tax consultant", "financial analyst", "bookkeeper",
        "office assistant", "receptionist", "store manager"
    },
    "healthcare": {
        "nurse", "doctor", "pharmacist", "clinical", "hospital", "physician"
    },
}

TECH_LANGUAGE_MAP = {
    "python": {"python", "django", "fastapi", "flask", "pyspark"},
    "java": {"java", "spring", "springboot", "j2ee", "hibernate"},
    "javascript": {"javascript", "react", "reactjs", "node", "nodejs", "typescript", "angular", "vue", "frontend", "front-end"},
    "c#": {"c#", "csharp", ".net", "dotnet", "asp.net"},
    "c++": {"c++", "cpp"},
    "php": {"php", "laravel", "codeigniter", "wordpress"},
    "ruby": {"ruby", "rails"},
    "golang": {"golang", "go developer", "go engineer"},
    "devops": {"devops", "sre", "site reliability", "kubernetes", "docker", "sysadmin", "infrastructure"},
    "qa": {"qa", "sdet", "test engineer", "automation tester", "manual tester", "quality assurance"},
}

# Meaningful 2-letter role abbreviations preserved during token matching
SHORT_MEANINGFUL_TOKENS = {"qa", "ui", "ux", "ai", "ml", "bi"}

# Specialized domain query requirements: when the query targets one of these domains,
# require at least one matching domain-specific keyword in the job title to avoid generic-noun false positives
# (e.g. "Mechanical Engineer" matching "qa engineer" or "Interior Designer" matching "ui designer").
DOMAIN_QUERY_REQUIREMENTS = [
    {
        "query_terms": {
            "qa", "sdet", "tester", "test engineer", "automation tester",
            "automation test", "manual tester", "quality assurance",
        },
        "title_terms": {
            "qa", "sdet", "test", "testing", "tester", "quality assurance",
            "test automation", "automation test", "selenium", "playwright",
            "cypress", "appium",
        },
    },
    {
        "query_terms": {
            "cyber security", "cybersecurity", "soc analyst", "information security",
            "network security", "penetration tester", "ethical hacker", "application security",
        },
        "title_terms": {
            "cyber", "cybersecurity", "information security", "network security",
            "application security", "cloud security", "security analyst", "security engineer",
            "security architect", "security operations", "soc", "infosec", "penetration",
            "pentest", "ethical hacker", "vulnerability", "siem", "iam", "appsec", "netsec",
        },
    },
    {
        "query_terms": {
            "ui", "ux", "ui ux", "product designer", "interaction designer",
            "figma designer", "ux researcher", "visual designer",
        },
        "title_terms": {
            "ui", "ux", "user interface", "user experience", "product designer",
            "interaction", "figma", "wireframe", "prototype", "visual designer",
            "web designer", "graphic",
        },
    },
    {
        "query_terms": {
            "digital marketing", "digital marketer", "seo", "sem", "ppc",
            "social media", "performance marketing", "content marketing",
            "growth marketing", "email marketing", "copywriter", "content writer",
        },
        "title_terms": {
            "marketing", "marketer", "seo", "sem", "ppc", "social media",
            "content marketing", "content writer", "content strategist", "copywriter",
            "growth", "performance", "google ads", "meta ads", "brand manager",
            "email",
        },
    },
]

ROLE_FAMILIES = {
    "developer": {
        "developer", "engineer", "programmer", "coder", "architect",
        "software engineer", "sde", "swe", "backend", "full stack",
        "fullstack", "tech lead", "technical lead", "consultant"
    },
    "data_analyst": {
        "data analyst", "business analyst", "bi analyst", "analytics analyst",
        "reporting analyst", "data analytics", "product analyst", "insights analyst"
    },
    "data_scientist": {
        "data scientist", "data science", "machine learning", "ml engineer",
        "ai engineer", "deep learning", "nlp engineer", "ai-native", "agentic ai"
    },
    "data_engineer": {
        "data engineer", "big data", "etl developer", "databricks", "pipeline engineer"
    },
}


def _clean_text(text: str) -> str:
    """Normalize text for consistent keyword matching."""
    if not text:
        return ""
    text = text.lower()
    # Normalize punctuation and delimiters
    text = re.sub(r"[/\\|,;:\-_()[\]{}]+", " ", text)
    # Collapse whitespace
    text = re.sub(r"\s+", " ", text)
    return text.strip()


def _has_word(text: str, word: str) -> bool:
    """Check if a distinct word or multi-word phrase exists in text."""
    pattern = r"(?:^|\b)" + re.escape(word) + r"(?:\b|$)"
    return bool(re.search(pattern, text, re.IGNORECASE))


def is_job_role_relevant(
    title: str,
    query: str,
    description: str = "",
    is_card_stage: bool = False,
) -> bool:
    """
    Determine if a job title (and optional description) is genuinely relevant
    to the user's entered search query.

    Args:
        title: Extracted job title (e.g. 'Python Developer', 'Data Scientist')
        query: User search query (e.g. 'Python Developer', 'Data Analyst')
        description: Optional job description or snippet for ambiguous cases
        is_card_stage: True if evaluating a search card before detail page enrichment

    Returns:
        True if the job is relevant to the queried role, False otherwise.
    """
    clean_title = _clean_text(title)
    clean_query = _clean_text(query)
    clean_desc = _clean_text(description[:2000]) if description else ""

    if not clean_title or not clean_query:
        return True

    # Check for direct phrase match first (highest confidence)
    if clean_query in clean_title:
        return True

    # -------------------------------------------------------------------------
    # 1. HARD EXCLUSION: UNRELATED DOMAINS (Sales, HR, Marketing, Finance, etc.)
    # -------------------------------------------------------------------------
    for cat_name, keywords in UNRELATED_ROLES.items():
        # Only exclude if the user is NOT searching for this category
        query_in_cat = any(_has_word(clean_query, kw) for kw in keywords)
        if not query_in_cat:
            if any(_has_word(clean_title, kw) for kw in keywords):
                return False

    # -------------------------------------------------------------------------
    # 2. DATA ANALYST SPECIFIC MATCHING
    # -------------------------------------------------------------------------
    query_is_data_analyst = (
        _has_word(clean_query, "data") and _has_word(clean_query, "analyst")
    ) or "data analyst" in clean_query or "analytics" in clean_query

    if query_is_data_analyst:
        # Must match analyst/analytics domain
        has_analyst = _has_word(clean_title, "analyst") or _has_word(clean_title, "analytics")
        has_data_domain = (
            _has_word(clean_title, "data")
            or _has_word(clean_title, "bi")
            or _has_word(clean_title, "business intelligence")
            or _has_word(clean_title, "reporting")
            or _has_word(clean_title, "insights")
            or _has_word(clean_title, "product")
            or _has_word(clean_title, "sql")
        )
        # Exclude software engineering / scientist roles from Data Analyst
        is_conflicting_role = (
            _has_word(clean_title, "scientist")
            or _has_word(clean_title, "software engineer")
            or _has_word(clean_title, "sales")
            or _has_word(clean_title, "recruiter")
        )
        if is_conflicting_role:
            return False
        return has_analyst and has_data_domain

    # -------------------------------------------------------------------------
    # 3. PYTHON DEVELOPER SPECIFIC MATCHING
    # -------------------------------------------------------------------------
    query_has_python = _has_word(clean_query, "python")
    query_is_dev = any(
        _has_word(clean_query, term)
        for term in ["developer", "engineer", "programmer", "coder", "dev", "backend"]
    )

    if query_has_python and query_is_dev:
        # Exclude unrelated role families
        if _has_word(clean_title, "data scientist") or _has_word(clean_title, "data science"):
            return False
        if _has_word(clean_title, "data analyst") or _has_word(clean_title, "business analyst"):
            return False
        if _has_word(clean_title, "data engineer") and not _has_word(clean_title, "python"):
            return False

        # Exclude conflicting primary languages without Python in title
        has_python_in_title = any(_has_word(clean_title, py_term) for py_term in TECH_LANGUAGE_MAP["python"])
        
        conflicting_languages = ["java", "c#", ".net", "dotnet", "php", "ruby", "golang", "c++", "android", "ios", "swift", "kotlin"]
        if not has_python_in_title:
            for clang in conflicting_languages:
                if _has_word(clean_title, clang) and ("developer" in clean_title or "engineer" in clean_title):
                    return False

        # If title explicitly has Python (or Django, FastAPI, Flask):
        if has_python_in_title:
            has_role_term = any(
                _has_word(clean_title, term)
                for term in [
                    "developer", "engineer", "programmer", "coder", "architect",
                    "lead", "intern", "consultant", "specialist", "backend",
                    "full stack", "fullstack", "sde", "swe", "automation", "tech lead",
                    "fresher", "trainee", "associate", "junior", "entry"
                ]
            )
            return has_role_term

        # If title is a developer/software engineering role:
        is_dev_role = any(
            _has_word(clean_title, term)
            for term in [
                "developer", "software engineer", "backend", "full stack", "fullstack",
                "programmer", "associate software", "engineer", "coder", "architect",
                "sde", "swe", "intern", "trainee", "lead", "specialist", "consultant", "automation"
            ]
        )
        if is_dev_role:
            # 1. At card stage (where full description is not yet fetched):
            # Accept valid developer/engineering roles returned by the platform's search engine
            if is_card_stage or not clean_desc:
                return True

            # 2. When description IS available:
            # Check for Python or common web/data frameworks:
            py_terms = ["python", "django", "fastapi", "flask", "pyspark", "pandas", "numpy", "backend", "api"]
            if any(_has_word(clean_desc, term) for term in py_terms):
                return True
            # Also allow general developer roles where python was the search term
            return True

        return False

    # -------------------------------------------------------------------------
    # 4. GENERAL TECH QUERY (e.g. 'Java Developer', 'React Developer')
    # -------------------------------------------------------------------------
    for tech_name, aliases in TECH_LANGUAGE_MAP.items():
        if _has_word(clean_query, tech_name):
            has_tech_match = any(_has_word(clean_title, a) for a in aliases)
            if not has_tech_match:
                # If title has a different language explicitly, reject
                for other_tech, other_aliases in TECH_LANGUAGE_MAP.items():
                    if other_tech != tech_name and any(_has_word(clean_title, oa) for oa in other_aliases):
                        return False
            break

    # -------------------------------------------------------------------------
    # 4b. SPECIALIZED DOMAIN REQUIREMENTS (QA, Cyber Security, UI/UX, Marketing)
    # -------------------------------------------------------------------------
    for rule in DOMAIN_QUERY_REQUIREMENTS:
        if any(_has_word(clean_query, q_term) for q_term in rule["query_terms"]):
            return any(_has_word(clean_title, t_term) for t_term in rule["title_terms"])

    # -------------------------------------------------------------------------
    # 5. TOKEN OVERLAP FALLBACK
    # -------------------------------------------------------------------------
    query_tokens = [
        t for t in clean_query.split()
        if (len(t) > 2 or t in SHORT_MEANINGFUL_TOKENS)
        and t not in {"and", "for", "the", "with"}
    ]
    if not query_tokens:
        return True

    matching_tokens = sum(1 for t in query_tokens if _has_word(clean_title, t))
    # Require at least 50% of meaningful query words in the title
    return (matching_tokens / len(query_tokens)) >= 0.5
