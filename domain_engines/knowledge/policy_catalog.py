"""Curated catalog of official UAE education policy source pages.

Only IDs/metadata live here; policy text is fetched live from the official
authority URL by the Policy MCP server. Never treat this catalog as policy
content or a hardcoded policy pack.
"""
from __future__ import annotations

from typing import Any

POLICY_SOURCES: dict[str, dict[str, str]] = {
    "moe.legislations": {
        "authority": "UAE Ministry of Education (MoE)",
        "title": "UAE Ministry of Education — Legislations",
        "url": "https://moe.gov.ae/en/about-us/legislations",
    },
    "moe.child_protection": {
        "authority": "UAE Ministry of Education (MoE)",
        "title": "National Child Protection Policy in Educational Institutions",
        "url": "https://moe.gov.ae/en/about-us/legislations/Pages/National-Child-Protection-Policy-in-Educational-Institutions.aspx",
    },
    "moe.student_assessment_2026_2027": {
        "authority": "UAE Ministry of Education (MoE)",
        "title": "Student Assessment Policy Guide 2026–2027",
        "url": "https://www.moe.gov.ae/en/guides/Pages/Student-Assessment-Policy-Guide-2026-2027.aspx",
    },
    "khda.private_school_regulations": {
        "authority": "Knowledge and Human Development Authority (KHDA), Dubai",
        "title": "KHDA — Private Schools Regulations",
        "url": "https://web.khda.gov.ae/en/About-Us/Legislation/Private-School-Regulation",
    },
    "khda.safeguarding_framework": {
        "authority": "Knowledge and Human Development Authority (KHDA), Dubai",
        "title": "Policy Framework for Safeguarding and Learner Protection in Dubai's Private Educational Institutions",
        "url": "https://web.khda.gov.ae/en/Guides/Education-Providers/Policy-Framework-for-Safeguarding-and-Learner-Prot",
    },
    "adek.school_policies": {
        "authority": "Abu Dhabi Department of Education and Knowledge (ADEK)",
        "title": "ADEK — School Policies",
        "url": "https://www.adek.gov.ae/Education-System/Education-Policies/School-Policies",
    },
    "adek.private_schools": {
        "authority": "Abu Dhabi Department of Education and Knowledge (ADEK)",
        "title": "ADEK — Private Schools",
        "url": "https://adek.gov.ae/Education-System/Private-Schools",
    },
    "spea.policies_and_legislation": {
        "authority": "Sharjah Private Education Authority (SPEA)",
        "title": "SPEA — Policies and Legislation",
        "url": "https://spea.shj.ae/en/sources/policies-and-legislation",
    },
    "spea.guidelines": {
        "authority": "Sharjah Private Education Authority (SPEA)",
        "title": "SPEA — Laws and Regulations / Guidelines",
        "url": "https://spea.shj.ae/en/resources-and-data/guidelines",
    },
}


def catalog_entries() -> list[dict[str, str]]:
    return [
        {"document_id": doc_id, **dict(meta)}
        for doc_id, meta in sorted(POLICY_SOURCES.items())
    ]
