# Clinic data note (CLINIC-1)

**Status:** engineering note for DPO/legal review. Not a legal opinion.

Clinic records are special-category health data. In this deployment the school
is the data controller and Alchemist is the processor. The school decides
lawful basis, retention and who may access the record.

## Access

- Route family `/api/v1/clinic/*` requires the `clinic` permission.
- `nurse` has `clinic` but **not** `approvals`; a nurse stages, a principal or
  administrator approves.
- Every episode mutation writes an `audit_log` row with IDs and codes only.
  Parent emails, phone numbers, raw consent tokens and free-text notes are not
  written to the audit detail.

## Retention

`retention_sweep.py` deliberately does **not** delete clinic tables. Medical
retention is a school/DPO decision and must be set before production use. The
evidence pack is generated on demand and hash-stamped; it is not a second copy
of the record.

## Safety

- No diagnosis. Complaint values are coded presentations, not conditions.
- Medication requires a signed, unexpired consent token and an allergy check.
  The check is repeated at approval time and cannot be forced.
- Pattern detection (repeat visits, possible outbreak, safeguarding/injury
  repetition) is read-only; humans create follow-ups and decide escalation.
- Parent messages use coded episode facts only; free-text notes are not sent.
