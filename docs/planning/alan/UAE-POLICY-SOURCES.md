# UAE Education Policy Sources (researched 2026-12-19)

Official regulator pages used to ground Alan's live Policy MCP. Content must be
fetched live from these sources; nothing here is a copied policy pack.

| Authority | Official source page | Notes |
|---|---|---|
| UAE Ministry of Education (MoE) | https://moe.gov.ae/en/about-us/legislations | Legislations hub: Cabinet Resolutions, Regulations & Guidelines, Educational Policies, Ministerial Decisions, Federal Laws |
| MoE example policy pages | https://moe.gov.ae/en/about-us/legislations/Pages/National-Child-Protection-Policy-in-Educational-Institutions.aspx · https://www.moe.gov.ae/en/guides/Pages/Student-Assessment-Policy-Guide-2026-2027.aspx | Child protection policy; Student Assessment Policy Guide 2026–2027 PDF (Arabic originals prevail where linked) |
| KHDA (Dubai) | https://web.khda.gov.ae/en/About-Us/Legislation/Private-School-Regulation | Private Schools Regulations, inclusive education, fee resolutions, safeguarding frameworks, compliance handbooks |
| ADEK (Abu Dhabi) | https://www.adek.gov.ae/Education-System/Education-Policies/School-Policies · https://adek.gov.ae/Education-System/Private-Schools | School Policies (fees, licensing, inclusion, student protection, performance reports, etc.) and private schools regulations |
| SPEA / Sharjah Private Education Authority | https://spea.shj.ae/en/sources/policies-and-legislation · https://spea.shj.ae/en/resources-and-data/guidelines | Policies and Legislation plus Guidelines (learner admission, behaviour, fees, child protection, staff charter) |

## Policy MCP contract

- `GET /health` — server liveness.
- `GET /policies/{document_id}` — live-fetch the catalogued official page/PDF,
  extract text, split into clauses, return:
  `document_id`, `title`, `source` (official URL), `revision`
  (`live-<content derivative>`), `effective_date` (page metadata/Last-Modified
  when present, else fetch date with caveat), `content`, `clauses`.
- Auth: bearer token from `MSOE_POLICY_MCP_TOKEN` (required by client;
  local bench uses a synthetic non-secret token).
- Client validates source/revision/effective date/content hash, caches
  immutable snapshots, cites exact source/revision/clause, and refuses rather
  than inventing policy content when unavailable.
