---
title: UAE EdTech Audit — Competitor Claims Verification (for audit campaign posts)
date: 2026-12-14
status: verification memo — not legal advice
source_doc: docs/planning/uae-edtech-gap-analysis-and-execution-plan.md
---

# Claims Verification — UAE EdTech Gap Analysis Campaign

Independent web check (Dec 2026) of every competitor claim used in the
Buffer drafts (X / LinkedIn / Instagram carousel). Verdicts:
**VERIFIED** (primary/public source) · **REPORTED** (user reviews —
attribute as reported, never as proven system behaviour) ·
**OVERSTATED** (audit wording goes beyond evidence — softened in drafts) ·
**UNVERIFIED** (no source found — removed from drafts).

## Claim-by-claim

| # | Claim (audit wording) | Verdict | Evidence |
|---|---|---|---|
| 1 | Alef "67% score cap when all answers are right" | **REPORTED, OVERSTATED as a system cap** | Apple App Store (AE) review, 23 Apr 2024: a student reports 67% with all answers correct; Alef's developer reply says it was resolved. A second review (Sep 2023) reports a blank answer submitting to 67 (not 0). Likely 3-question exit tickets. Drafts now attribute these as *reported* reviews incl. Alef's response. |
| 2 | Alef exit tickets rest on very few questions (one wrong = −33%) | **VERIFIED (peer-reviewed)** | Emara et al., *Social Sciences* 2023 (MDPI): parents recommend more exit-ticket questions because final grades rest on 3 questions; one wrong loses 33%. |
| 3 | Alef adaptive progression dead-ends | **REPORTED** | App Store review (Sep 2025): "won't put me in the next level" + developer reply. Single-review anecdote — drafts say "some reviews report". |
| 4 | Alef "structurally locked to MoE curriculum" | **OVERSTATED** | Alef annual report: flagship "designed to align with the UAE Ministry of Education syllabus"; capabilities page also claims adaptability to other national curricula and NGSS pathways exist. Drafts now say exam-board (IGCSE/IB) content "is not its focus in public materials" — no IGCSE/IB coverage found in public materials checked Dec 2026. |
| 5 | SchoolVoice 2.9★ Google Play | **VERIFIED (dated)** | Google Play listing shows 2.9 (hundreds of reviews, checked Dec 2026); App Store AE also 2.9. One tracker reported ≈3.1 in Nov 2026 — drafts date-stamp the rating. |
| 6 | SchoolVoice crashes (8 AM rush) | **REPORTED (general pattern)** | Many Play Store/App Store reviews across years report constant crashes/slowness. The specific "8 AM rush" timing was not independently sourced — drafts say "reviews repeatedly report crashes". |
| 7 | SchoolVoice data hosted eu-west-1 (Ireland) | **UNVERIFIED — removed** | No primary source found. SchoolVoice's privacy policy names no hosting region; a competitor comparison (BeeNet, Oct 2026) states hosting is not stated on its site. Drafts now say exactly that. |
| 8 | Lunero: Arabic grading "without published benchmarks" | **VERIFIED as a search observation (dated)** | No accuracy benchmarks found on lunero.ai public materials (site search + fetch, Dec 2026). Drafts phrase as "we found no published benchmarks in its public materials (checked Dec 2026)". |
| 9 | Arabic HTR "7.91%–70% CER" | **OVERSTATED exact bounds** | Published results vary widely by dataset/model: Qalam (ACL 2024) reports KHATT CER 18.45 (SOTA ref) → 10.43, Historical Manuscripts 21.9 → 30.88; other studies report ~42% CER (EasyOCR) and far higher word error on real student essays (ArEssays 2026). The audit's exact 7.91–70% range is unsourced — drafts now describe the verified variance without those bounds. |
| 10 | Weeklik: "zero deployments / zero AI-safety" for SEN AI | **UNVERIFIED as absolutes** | Public profile (LeBusiness, Jun 2026; company LinkedIn): early-stage UAE platform by founders from a tutoring centre, 3 employees; no named school deployments and no AI-safety documentation found in public materials (Dec 2026). Drafts use that dated, search-scoped wording. |
| 11 | ADEK mandates SEN/Individual Assistant records in eSIS/PASS | **VERIFIED (official)** | ADEK Inclusion Policy (eff. Oct 2023, compliance AY2025/26): schools must keep accurate ALN records on eSIS and Individual Assistant records on eSIS/PASS. |
| 12 | eSIS/Phoenix/Taaleem: "no public write-back APIs" | **PARTIALLY VERIFIED (eSIS), OVERSTATED (others)** | eSIS: third-party vendor docs (Balqalam compliance framework: official API connector is a stub awaiting ADEK developer access; DRY_RUN = registrar uploads CSV via portal; Zyntra: school uploads file itself) corroborate portal/file submission without a generally available official API. Phoenix RISE/Taaleem specifics not independently confirmed — drafts now scope the claim to portal/file submissions, exemplified by eSIS vendor documentation. |
| 13 | WhatsApp groups expose parent numbers (PDPL risk); 8 PM teacher curfews | **VERIFIED (general + specific school)** | Khaleej Times (Sep 2026): Sharjah Indian School asks teachers not to post after 8pm except emergencies. PDPL exposure of parent numbers in class groups is widely documented (Ein360, QuickWA guides, 2026). The audit's "30+ groups per 800 students" ratio was **not** independently sourced — removed; drafts use the general, sourced statement. |
| 14 | UAE 2025–26 attendance policy: Day 1→3→6→10→15, Friday/holiday double-count, SEN/chronic exemptions | **VERIFIED (MoE, Sep 2025)** | MoE guidelines reported by The National, Khaleej Times, Gulf News (1–2 Sep 2025) and MoE guide summaries: warning after 1 day, escalation 1/3/6/10/15 days, Friday and pre/post-holiday absences count double, max 5 unexcused/term and 15/year, exemptions for disabled pupils and chronic illness. |

## Drafting rules applied afterwards

1. Reviews are attributed as reviews ("students have reported…"), with
   dates and vendor responses where relevant — never stated as proven
   current system behaviour.
2. Absence claims are scoped and dated ("we found no … in public
   materials (checked Dec 2026)"), never absolute ("zero deployments").
3. Unverifiable specifics (eu-west-1 hosting, exact CER bounds, 30+
   groups/800 students, "0% blank auto-submit") were removed.
4. "Nobody computes the attendance policy" was dropped — a competitor
   (SchoolVoice) publicly claims UAE attendance-policy alignment, so the
   absolute was unsafe. The verified policy complexity itself is retained.

## Residual risk note

This memo is an evidence check, not legal advice. Before publishing,
have counsel review the final Buffer draft texts/images; competitor
facts (ratings, app behaviour) also drift over time — re-check the
dated items (rating, benchmark searches) if publication slips.

## Addendum (2026-12-14, founder decision): generic pivot

The founder decided against competitor-named content entirely. The
Buffer drafts were rewritten generically ("Schools don't need another
dashboard") with evidence limited to: MoE 2025–26 attendance policy
ladder, ADEK eSIS/PASS inclusion & reporting obligations, KHDA
approved-platform safeguarding guidance, UAE PDPL consent principles,
OECD TALIS 2024 teacher time-use (admin ~6%, marking ~9% of working
time), and published Arabic handwriting benchmark variance (Qalam/
KHATT CER figures). No competitor names, ratings, or product-specific
numbers remain in the published-facing drafts. Carousel rebuilt at
/tmp/opencode/social-generic-campaign (scripts in /tmp/opencode/;
regenerate into repo assets if this campaign is ever re-run).
