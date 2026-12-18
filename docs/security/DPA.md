# Data Processing Agreement (DPA) template

Status: **template — not executed** (owner/legal gate E1). Legal review and
signature are external; this is not a binding contract.

## Parties

- Controller: the school/education group (name, address, registration).
- Processor: Alchemist operator entity (entity formation/contracting pending E1).

## Subject matter and duration

Processing of school operational data for the Alchemist/Alan service for the
term of the school agreement and until secure deletion/return.

## Nature and purpose

Read/explain/propose assistance grounded in school data and MoE policy;
communications and writes only through named-human Gate approval and audited
replay-safe outbox. No automated external send, no model training on school
data, no sale of data.

## Categories of data and data subjects

Students, guardians and staff; D1–D4 data classes as defined in the DPIA data
map. Clinic/safeguarding data is restricted to authorised roles and D4 rules.

## Processing instructions and confidentiality

Processor acts only on documented controller instructions; personnel are bound
by confidentiality; access is role/scoped and audited.

## Security measures

Tenant isolation (PostgreSQL RLS + explicit predicates), encryption in transit
and at rest contract, KMS/BYOK envelope contract, PII scrubbing, audit hash
chain, least-privilege roles, backup/restore drills, vulnerability management
and incident response per `docs/security/runbooks.md`.

## Subprocessors

Listed in `docs/security/subprocessors.md`. No live subprocessor contracts
exist yet; controller will be notified before any subprocessor is engaged and
can object.

## Data residency and transfers

GCC residency profiles and local inference contract are implemented as
configuration contracts; real cloud/GPU regions, transfers and DPA updates
remain external gates E1/E5/E9. No international transfer is made by default
offline mode (`MSOE_LLM_EXTERNAL=off`).

## Assistance, breach notification, audit and deletion

Processor assists with data-subject requests (erasure receipts), notifies the
controller without undue delay after confirming a personal-data breach, supports
audits, and deletes/returns data on termination according to retention policy.

## Liability, governing law and signatures

To be completed by UAE counsel (entity, governing law, liability cap).
Signatures: Controller __________ Processor __________ Date __________
