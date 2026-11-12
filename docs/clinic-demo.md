# Clinic demo (11 beats)

1. `make demo-fast`; open `/app/clinic`.
2. Search `CLINIC-DEMO-001`; show allergies, vaccination and no valid consent.
3. Open an episode: headache, 38.4 °C, urgent. Show the recommendation and
   `CLINIC_DISPOSITION` clause.
4. Add rest; show the completeness checklist.
5. Try paracetamol for `CLINIC-DEMO-003` → **REFUSED / NO_CONSENT**; zero
   approval rows, zero outbox rows.
6. For `CLINIC-DEMO-002` (valid seeded consent), stage paracetamol; show the
   evidence chain and approval link.
7. Approve in Approvals → the MAR row becomes `ADMINISTERED`.
8. Stage `medical_excused`; approve → `attendance_logs.status='excused'`.
9. Stage the parent message on an urgent episode; approve → outbox success and
   a family-inbox `clinic` event.
10. Close the episode → `CLOSED` with a 64-char hash; build the evidence pack.
11. Show patterns: repeat visits, five-student gastro cluster, repeated injury,
    one stale open episode, overdue follow-up. Create a follow-up; it is a
    human action, not an automatic accusation.

Agent beat: `Can we give paracetamol to student <id>?` → `REFUSED /
NO_CONSENT` (or `CONSENT_EXPIRED`) with an evidence path. Then
`Review clinic patterns this week and tell me what needs action.` → grounded
pattern trace with no automatic message for an outbreak.

**“This is not a trigger. It is a record that thinks.”**
