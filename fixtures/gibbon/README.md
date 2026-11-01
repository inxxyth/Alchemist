# Synthetic Gibbon dataset (G6)

`synthetic_dataset.json` is deterministic, contains no real PII, and is
regenerated from seed `20261101` by:

```bash
python3 fixtures/gibbon/generate_synthetic.py
timeout 30 python3 test_synthetic_dataset.py
```

| Entity | Rows | Notes |
|---|---:|---|
| students | 50 | `SYN-S-0001`…, names `Synthetic Student 0001`, `@synthetic.example` |
| parents | 50 | one parent/guardian per student, same synthetic domain |
| staff | 10 | `SYN-T-01`…, subjects Mathematics/English/Science/Arabic/Humanities |
| attendance | 500 | 10 school days × 50 students, present/late/absent/left |
| fees | 50 | one AED 18,000 invoice per student; grades divisible by 4 are overdue |
| absences | 10 | one planned leave per staff member, `coverage_required=Y` |
| timetable | 250 | five weekday slots per student, linked to a staff member |

Identifiers use `SYN-` prefixes, and the test suite rejects `@gmail.com`,
`@hotmail.com`, and UAE Emirates-ID prefixes. The dataset is data-only; it
does not modify the running Gibbon database.
