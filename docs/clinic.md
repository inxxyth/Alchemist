# Clinic episodes (CLINIC-1)

The clinic is a **closed episode** system, not a message trigger:

```text
trigger → coded record → rule/consent check → evidence → human decision
        → recorded outcome → attendance reconciliation → pattern
```

## Core objects

| Object | Table | Purpose |
|---|---|---|
| Student medical profile | `clinic_student_profiles` | allergies, chronic conditions, emergency contact |
| Episode | `clinic_episodes` | complaint, triage, outcome, attendance effect, hash |
| Observation | `clinic_observations` | repeatable coded vitals/symptoms/notes |
| Action | `clinic_actions` | rest, first aid, contact parent, send home, return |
| Medication | `clinic_medications` | dose, route, consent link, MAR, refusal |
| Follow-up | `clinic_followups` | due date, owner, status (per-student or cluster) |

Reused, not duplicated: `students`, `attendance_logs`, `consent_tokens`,
`approval_actions`, `action_outbox`, `audit_log`, `family_notifications`.

## Write gates

| Class | Examples | Gate |
|---|---|---|
| Local clinical documentation | open episode, observation, rest/first aid, profile, follow-up | `clinic` permission + audit |
| Consequential consequence | attendance effect, medication administration, parent message | `approval_actions` → human approve/reject → outbox |
| Read-only | patterns, medication check, evidence pack, incident draft, MAR | no state change |
| Hard refusal | medication without valid consent, allergy conflict | `409`, no approval row, `force` cannot bypass |

## API

`/api/v1/clinic/*`: catalog, student search/detail/profile/consents, episodes
(open/list/detail/observation/action/attendance/notify/close/mark-incomplete/
reopen), patterns, follow-ups, evidence-pack, incident draft, MAR.

## Refusal codes

`NO_CONSENT`, `CONSENT_EXPIRED`, `ALLERGY_CONFLICT`, `MEDICATION_UNKNOWN`,
`EPISODE_INCOMPLETE`, plus the existing approval `APPROVAL_BLOCKED`.

## Patterns

- repeat visit: 3+ episodes / 30 days
- possible outbreak: 5+ distinct students, same outbreak complaint / 7 days
- safeguarding review: 2+ injury episodes / 60 days, or a manual flag
- incomplete episode: open > 24h
- medication safety: a refused medication / 30 days
- absence correlation: 2+ visits and 3+ unexcused absences / 30 days
- overdue follow-up

Thresholds are environment-configurable (`MSOE_CLINIC_*`); see
`GET /api/v1/clinic/catalog`.

## Agent tools

`clinic.timeline`, `clinic.pattern_scan`, `clinic.medication_check`,
`clinic.notification_draft` (propose only), `clinic.evidence_pack`.

## Demo

```bash
make demo-fast
make clinic-seed
make e2e-clinic
```

Seed data is synthetic (`CLINIC-DEMO-*`), never real student data.
