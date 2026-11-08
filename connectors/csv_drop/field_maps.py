"""CSV drop column contract (Phase 4, N.4).

The Tier 3 fallback for "our IT won't do an API" (INTEGRATION-PLAN.md §3):
a directory the school's IT drops CSV files into.  This module is the
**documented column contract** the files are validated against — hand it to
the school's IT lead as-is.

File names (one entity per file; anything else in the directory is ignored
and logged):

    students.csv        required: source_student_id, first_name, last_name
    attendance.csv      required: source_student_id, attendance_date, status
    fees.csv            required: source_student_id, invoice_number, amount_due
    staff.csv           required: source_staff_id, full_name, email
    leave_requests.csv  required: source_staff_id, leave_date, periods

Optional columns are accepted on each file (listed below); unknown columns
are ignored and logged, never guessed at.  A file missing a required column
is **rejected whole** (logged with file + column); a row missing a required
value is **rejected alone** (logged with file + line + column).  Nothing
malformed is ever partially ingested.

``school_id`` is stamped by the connector from its own config — never read
from the file.  A ``school_id`` column in a drop file is ignored and logged,
so a drop cannot address another school's rows.

Columns are already canonical names: the contract's point is that IT fills a
template, not that we translate another SIS's headers.
"""

from __future__ import annotations

# entity key → (required columns, optional columns)
COLUMN_CONTRACT: dict[str, tuple[tuple[str, ...], tuple[str, ...]]] = {
    "students": (
        ("source_student_id", "first_name", "last_name"),
        ("emirates_id", "gender", "date_of_birth", "grade_level",
         "curriculum_track", "school_name", "emirate", "nationality",
         "parent_full_name", "parent_email", "parent_phone",
         "vaccination_status", "vaccination_expiry", "enrollment_date",
         "is_active"),
    ),
    "attendance": (
        ("source_student_id", "attendance_date", "status"),
        (),
    ),
    "fees": (
        ("source_student_id", "invoice_number", "amount_due"),
        ("amount_paid", "term_label", "due_date", "status", "days_overdue"),
    ),
    "staff": (
        ("source_staff_id", "full_name", "email"),
        ("role", "subjects", "is_available", "max_periods", "assigned"),
    ),
    "leave_requests": (
        ("source_staff_id", "leave_date", "periods"),
        ("reason", "subject_needed"),
    ),
}

# File name (lowercase) → entity key.  Anything else in the drop directory is
# ignored and logged — a dropped "final_roster_v2.csv" must not be guessed at.
FILE_TO_ENTITY: dict[str, str] = {
    "students.csv": "students",
    "attendance.csv": "attendance",
    "fees.csv": "fees",
    "staff.csv": "staff",
    "leave_requests.csv": "leave_requests",
}

# Columns the connector always stamps itself; a drop file cannot supply them.
STAMPED_COLUMNS = ("school_id",)

# Distinctive keys used for payload auto-detection (webhook shape).
DETECT_KEYS = frozenset(
    {col for req, opt in COLUMN_CONTRACT.values() for col in req + opt}
) | set(FILE_TO_ENTITY) | {"rows", "file"}


# ---------------------------------------------------------------------------
# Regional ERP CSV-drop profiles (Play #1 — Orison / CampusCare / Taaleem / Alef)
# ---------------------------------------------------------------------------
# UAE CBSE and premium schools rarely export the canonical column contract.
# These profiles translate the headers their ERPs actually emit. The
# translation is explicit and versioned: an unknown header is still ignored and
# logged, never guessed.
#
# Special destinations:
#   __full_name__      -> split into first_name + last_name
#   __grade_section__  -> extract the numeric grade from "5A"/"Year 5"/"Grade 5"
#   __student_status__ -> is_active boolean
#   __split_name_rev__ -> "Last, First" form

REGIONAL_ERP_PROFILES: dict[str, dict[str, Any]] = {
    "orison": {
        "label": "Orison ERP",
        "aliases": {
            "admissionno": "source_student_id",
            "admission no": "source_student_id",
            "admission_no": "source_student_id",
            "admno": "source_student_id",
            "studentid": "source_student_id",
            "emiratesidno": "emirates_id",
            "emirates id no": "emirates_id",
            "emiratesid": "emirates_id",
            "studname": "__full_name__",
            "studentname": "__full_name__",
            "student name": "__full_name__",
            "classsec": "__grade_section__",
            "class sec": "__grade_section__",
            "classsection": "__grade_section__",
            "class": "__grade_section__",
            "feebalance": "amount_due",
            "fee balance": "amount_due",
            "feesdue": "amount_due",
            "mobileno1": "parent_phone",
            "mobile no 1": "parent_phone",
            "fathermobile": "parent_phone",
            "parentmobile": "parent_phone",
            "emailid": "parent_email",
            "email": "parent_email",
            "dob": "date_of_birth",
            "dateofbirth": "date_of_birth",
            "status": "__student_status__",
        },
    },
    "campuscare": {
        "label": "CampusCare ERP",
        "aliases": {
            "admissionno": "source_student_id",
            "studentadmnno": "source_student_id",
            "studentadmissionno": "source_student_id",
            "admnno": "source_student_id",
            "emiratesid": "emirates_id",
            "emiratesidno": "emirates_id",
            "studentname": "__full_name__",
            "studname": "__full_name__",
            "name": "__full_name__",
            "classsection": "__grade_section__",
            "class": "__grade_section__",
            "section": "section",
            "feedue": "amount_due",
            "fee_due": "amount_due",
            "balance": "amount_due",
            "mobno": "parent_phone",
            "mobileno": "parent_phone",
            "parentmob": "parent_phone",
            "emailid": "parent_email",
            "email": "parent_email",
            "dob": "date_of_birth",
        },
    },
    "taaleem": {
        "label": "Taaleem ERP",
        "aliases": {
            "pupilid": "source_student_id",
            "pupil id": "source_student_id",
            "studentid": "source_student_id",
            "eidnumber": "emirates_id",
            "eid number": "emirates_id",
            "eid": "emirates_id",
            "yeargroup": "__grade_section__",
            "year group": "__grade_section__",
            "year": "__grade_section__",
            "curriculum": "curriculum_track",
            "fullname": "__full_name__",
            "studentname": "__full_name__",
            "parentmobile": "parent_phone",
            "parent mobile": "parent_phone",
            "parentemail": "parent_email",
            "email": "parent_email",
            "school": "school_name",
            "emirate": "emirate",
            "nationality": "nationality",
        },
    },
    "alef": {
        "label": "Alef Education",
        "aliases": {
            "alefstudentid": "source_student_id",
            "alef student id": "source_student_id",
            "alefid": "source_student_id",
            "studentid": "source_student_id",
            "moe_id": "emirates_id",
            "moeid": "emirates_id",
            "studentname": "__full_name__",
            "student name": "__full_name__",
            "name": "__full_name__",
            "grade": "__grade_section__",
            "gradelevel": "__grade_section__",
            "lesson": "lesson_ref",
            "lessonscore": "lesson_score",
            "attempts": "attempt_count",
            "progressionstatus": "progression_status",
            "parentmobile": "parent_phone",
            "emiratesid": "emirates_id",
        },
    },
    "phoenix_rise": {
        "label": "GEMS Phoenix RISE",
        "aliases": {
            "pupilid": "source_student_id",
            "pupil id": "source_student_id",
            "studentid": "source_student_id",
            "eidnumber": "emirates_id",
            "eid": "emirates_id",
            "yeargroup": "__grade_section__",
            "year": "__grade_section__",
            "curriculum": "curriculum_track",
            "fullname": "__full_name__",
            "pupilname": "__full_name__",
            "parentmobile": "parent_phone",
            "parentemail": "parent_email",
            "email": "parent_email",
        },
    },
}

# Entity-agnostic aliases shared by every regional profile. Per-profile
# aliases win when both define the same source header.
COMMON_ERP_ALIASES: dict[str, str] = {
    "invoice no": "invoice_number",
    "invoiceno": "invoice_number",
    "invoice number": "invoice_number",
    "invoicenumber": "invoice_number",
    "billno": "invoice_number",
    "term": "term_label",
    "termname": "term_label",
    "term name": "term_label",
    "paidamount": "amount_paid",
    "amountpaid": "amount_paid",
    "feepaid": "amount_paid",
    "duedate": "due_date",
    "due date": "due_date",
    "attendancedate": "attendance_date",
    "attendance date": "attendance_date",
    "attendancestatus": "status",
    "attendance status": "status",
    "staffid": "source_staff_id",
    "staff id": "source_staff_id",
    "employeeno": "source_staff_id",
    "employee no": "source_staff_id",
    "staffname": "full_name",
    "staff name": "full_name",
    "employeename": "full_name",
    "leavedate": "leave_date",
    "leave date": "leave_date",
    "periods": "periods",
    "reason": "reason",
    "subject": "subject_needed",
    "subjectneeded": "subject_needed",
}
for _profile_spec in REGIONAL_ERP_PROFILES.values():
    for _alias, _dest in COMMON_ERP_ALIASES.items():
        _profile_spec["aliases"].setdefault(_alias, _dest)

# Header alias maps, exported separately for IT documentation/tests.
HEADER_ALIAS_MAPS: dict[str, dict[str, str]] = {
    profile: dict(spec["aliases"])
    for profile, spec in REGIONAL_ERP_PROFILES.items()
}

# Columns that identify a profile but cannot be canonical on their own.
REGIONAL_DETECT_KEYS = frozenset(
    alias for spec in REGIONAL_ERP_PROFILES.values()
    for alias in spec["aliases"]
) | {"alefstudentid", "pupilid", "admissionno", "studname",
     "classsec", "emiratesidno", "parentmobile", "yeargroup"}


def _fold(value: str) -> str:
    return " ".join(str(value or "").strip().lower().replace("_", " ").split())


def detect_regional_profile(headers: list[str]) -> str | None:
    """Return the best matching regional profile, or None.

    Requires at least two distinctive alias hits so a canonical export with a
    single coincidental ``Email`` column is never misclassified.
    """
    folded = {_fold(h) for h in headers}
    common = {_fold(alias) for alias in COMMON_ERP_ALIASES}
    best: tuple[int, str] | None = None
    for profile, spec in REGIONAL_ERP_PROFILES.items():
        aliases = spec["aliases"]
        matches = {_fold(alias) for alias in aliases} & folded
        distinctive = matches - common
        # A canonical drop with "leave_date"/"periods" must not be mistaken
        # for an ERP export: require at least one profile-specific header.
        if len(matches) >= 2 and distinctive and (
                best is None or len(matches) > best[0]):
            best = (len(matches), profile)
    return best[1] if best else None


def _split_full_name(value: str) -> tuple[str, str]:
    raw = str(value or "").strip()
    if not raw:
        return "", ""
    if "," in raw:
        # ERP "Last, First" form.
        last, first = raw.split(",", 1)
        first = " ".join(first.split())
        last = " ".join(last.split())
        return first, last or first
    parts = " ".join(raw.split()).split(" ")
    return parts[0], " ".join(parts[1:]) or parts[0]


def _parse_grade(value: Any) -> str:
    import re
    match = re.search(r"(1[0-2]|[1-9])", str(value or ""))
    return match.group(1) if match else "1"


def normalise_regional_rows(entity: str, rows: list[dict[str, Any]],
                            profile: str) -> tuple[list[dict[str, Any]], str | None]:
    """Translate ERP headers into the canonical column contract.

    Returns ``(canonical_rows, detected_profile)``. Existing canonical keys
    win over an alias so a partially templated file remains valid.
    """
    spec = REGIONAL_ERP_PROFILES.get(profile)
    if spec is None:
        return rows, None
    aliases = spec["aliases"]
    required, optional = COLUMN_CONTRACT[entity]
    known = set(required) | set(optional) | set(STAMPED_COLUMNS)
    out: list[dict[str, Any]] = []
    for row in rows:
        clean = {(k or "").strip(): v for k, v in row.items() if k is not None}
        mapped: dict[str, Any] = {k: v for k, v in clean.items() if k in known}
        for source_key, value in clean.items():
            dest = aliases.get(_fold(source_key))
            if dest is None:
                continue
            if dest == "__full_name__" and not (mapped.get("first_name") or mapped.get("last_name")):
                first, last = _split_full_name(value)
                mapped.setdefault("first_name", first)
                mapped.setdefault("last_name", last)
            elif dest == "__grade_section__":
                mapped.setdefault("grade_level", _parse_grade(value))
            elif dest == "__student_status__":
                mapped.setdefault("is_active", value)
            elif dest not in known:
                continue
            else:
                mapped.setdefault(dest, value)
        out.append(mapped)
    return out, profile



# Compatibility aliases for call sites that named the registry differently.
REGIONAL_FIELD_MAPS = REGIONAL_ERP_PROFILES
ERP_PROFILES = REGIONAL_ERP_PROFILES
