import { renderToStaticMarkup } from "react-dom/server";
import { MemoryRouter } from "react-router-dom";
import { afterEach, describe, expect, it, vi } from "vitest";
import {
  api,
  type ClassUpdateStageResponse,
  type RegisterResponse,
} from "../api/client";
import {
  addClassUpdateBullet,
  buildClassUpdatePayload,
  buildRegisterEntries,
  ClassUpdateView,
  type ClassUpdateViewProps,
  draftFromStudents,
  gradeOptionsFromRegister,
  nextRegisterStatus,
  RegisterView,
  type RegisterViewProps,
  removeClassUpdateBullet,
} from "./Register";

// The repo vitest environment is node (no DOM library), so the screen is
// rendered with react-dom/server and the tap/save transitions are asserted
// through the same pure helpers the component's handlers call.
function baseData(overrides: Partial<RegisterResponse> = {}): RegisterResponse {
  return {
    status: "OK",
    date: "2026-12-12",
    editable: true,
    lock_at: "2026-12-12T23:59:00+04:00",
    classes: ["3"],
    students: [
      { student_id: 1, name: "Maya Haddad", grade_level: 3, status: null, source: null },
      { student_id: 2, name: "Omar Rizk", grade_level: 3, status: "present", source: "teacher_register" },
      { student_id: 3, name: "Lina Karim", grade_level: 3, status: null, source: null },
    ],
    marked_count: 1,
    total_count: 3,
    discrepancies: [],
    ...overrides,
  };
}

function renderView(
  props: Partial<RegisterViewProps> & { data: RegisterResponse },
): string {
  const drafts = props.drafts ?? draftFromStudents(props.data.students);
  return renderToStaticMarkup(
    <MemoryRouter>
      <RegisterView
        touched={new Set()}
        saving={false}
        saveError={null}
        savedMessage={null}
        skipped={[]}
        extraDiscrepancies={[]}
        onCycle={() => undefined}
        onSave={() => undefined}
        onDateChange={() => undefined}
        {...props}
        drafts={drafts}
      />
    </MemoryRouter>,
  );
}

function renderComposer(
  props: Partial<ClassUpdateViewProps> = {},
): string {
  return renderToStaticMarkup(
    <MemoryRouter>
      <ClassUpdateView
        gradeOptions={["3"]}
        gradeLevel="3"
        bullets={[""]}
        channel="email"
        submitting={false}
        error={null}
        result={null}
        onGradeChange={() => undefined}
        onBulletChange={() => undefined}
        onAddBullet={() => undefined}
        onRemoveBullet={() => undefined}
        onChannelChange={() => undefined}
        onSubmit={() => undefined}
        {...props}
      />
    </MemoryRouter>,
  );
}

describe("status pill cycle (one tap per child)", () => {
  it("cycles present → absent → late → excused → clear", () => {
    const sequence: Array<string | null> = [];
    let current: string | null | undefined = null;
    for (let tap = 0; tap < 5; tap += 1) {
      current = nextRegisterStatus(current as never);
      sequence.push(current);
    }
    expect(sequence).toEqual(["present", "absent", "late", "excused", null]);
    expect(nextRegisterStatus(undefined)).toBe("present");
    expect(nextRegisterStatus("excused")).toBeNull();
  });

  it("shows the cycled status on the child's pill", () => {
    const drafts = draftFromStudents(baseData().students);
    drafts[1] = nextRegisterStatus(nextRegisterStatus(drafts[1]));
    const html = renderView({ data: baseData(), drafts });
    expect(html).toContain('data-status="absent"');
    expect(html).toContain("Maya Haddad: Absent. Tap to change status.");
  });
});

describe("save payload", () => {
  it("posts only marked entries the teacher tapped", () => {
    const data = baseData();
    const drafts = draftFromStudents(data.students);
    drafts[1] = "present";
    drafts[3] = "late";
    // Omar is marked on the server but untouched: not re-posted.
    const entries = buildRegisterEntries(data.students, drafts, new Set([1, 3]));
    expect(entries).toEqual([
      { student_id: 1, status: "present" },
      { student_id: 3, status: "late" },
    ]);
    // A cleared child (cycled back to null) is not posted either.
    drafts[3] = nextRegisterStatus("excused");
    expect(buildRegisterEntries(data.students, drafts, new Set([1, 3]))).toEqual([
      { student_id: 1, status: "present" },
    ]);
  });

  it("saveRegister posts {date, entries} to the frozen endpoint", async () => {
    const fetchMock = vi.fn(async () => ({
      ok: true,
      status: 200,
      text: async () => JSON.stringify({
        status: "OK",
        date: "2026-12-12",
        saved_count: 1,
        skipped: [{ student_id: 99, reason: "out_of_scope" }],
        discrepancies: [],
      }),
    }));
    vi.stubGlobal("fetch", fetchMock);
    const response = await api.saveRegister("2026-12-12", [
      { student_id: 1, status: "present" },
    ]);
    expect(response.saved_count).toBe(1);
    const [url, init] = fetchMock.mock.calls[0] as unknown as [string, RequestInit];
    expect(url).toContain("/api/v1/grading/register");
    expect(init.method).toBe("POST");
    expect(JSON.parse(String(init.body))).toEqual({
      date: "2026-12-12",
      entries: [{ student_id: 1, status: "present" }],
    });
  });

  it("getRegister asks for a date and returns the roster", async () => {
    const fetchMock = vi.fn(async () => ({
      ok: true,
      status: 200,
      text: async () => JSON.stringify(baseData()),
    }));
    vi.stubGlobal("fetch", fetchMock);
    const response = await api.getRegister("2026-12-12");
    expect(response.students.map((row) => row.name)).toContain("Maya Haddad");
    const [url] = fetchMock.mock.calls[0] as unknown as [string];
    expect(url).toContain("/api/v1/grading/register?date=2026-12-12");
  });
});

afterEach(() => {
  vi.unstubAllGlobals();
});

describe("register screen rendering", () => {
  it("renders the roster with live marked counts", () => {
    const html = renderView({ data: baseData() });
    expect(html).toContain("Maya Haddad");
    expect(html).toContain("Omar Rizk");
    expect(html).toContain("1 of 3 marked");
    expect(html).toContain("2026-12-12");
    expect(html).toContain("Tap to mark");
    expect(html).toContain('data-testid="register-status-2"');
  });

  it("shows the discrepancy banner in plain English", () => {
    const data = baseData({
      students: [
        { student_id: 1, name: "Maya Haddad", grade_level: 3, status: "present", source: "teacher_register" },
        { student_id: 2, name: "Omar Rizk", grade_level: 3, status: null, source: null },
      ],
      total_count: 2,
      discrepancies: [
        { student_id: 1, teacher_status: "present", system_status: "absent" },
      ],
    });
    const html = renderView({ data });
    expect(html).toContain(
      "Office system had Maya Haddad absent; you marked present — office will check.",
    );
  });

  it("flags an unconfirmed office row and a conflicting tap", () => {
    const data = baseData({
      students: [
        { student_id: 1, name: "Maya Haddad", grade_level: 3, status: "absent", source: "sis" },
      ],
      total_count: 1,
      marked_count: 1,
      discrepancies: [
        { student_id: 1, teacher_status: null, system_status: "absent" },
      ],
    });
    const unconfirmed = renderView({ data });
    expect(unconfirmed).toContain("Office system had Maya Haddad absent");

    const drafts = draftFromStudents(data.students);
    drafts[1] = "present";
    const conflict = renderView({ data, drafts, touched: new Set([1]) });
    expect(conflict).toContain(
      "Office system had Maya Haddad absent; you marked present — office will check.",
    );
  });

  it("disables save and pills when locked, showing the lock time", () => {
    const html = renderView({ data: baseData({ editable: false }) });
    expect(html).toContain("locked at");
    expect(html).toContain("Ask the front office to make a correction");
    expect(html).toContain("Save register");
    expect(html).toContain('disabled=""');
  });

  it("shows the empty-roster message when no class is assigned", () => {
    const html = renderView({
      data: baseData({
        students: [],
        classes: [],
        marked_count: 0,
        total_count: 0,
      }),
    });
    expect(html).toContain("No class assigned yet — ask the front office");
    expect(html).toContain("0 of 0 marked");
  });

  it("shows saved count and skipped reasons after a save", () => {
    const html = renderView({
      data: baseData(),
      savedMessage: "Saved 2 marks.",
      skipped: [{ student_id: 3, reason: "out_of_scope" }],
    });
    expect(html).toContain("Saved 2 marks.");
    expect(html).toContain(
      "Lina Karim was not saved — not in your class list.",
    );
  });
});

describe("daily class update composer (Step 3, spec §6)", () => {
  it("renders the composer embedded in the register page", () => {
    const html = renderView({ data: baseData() });
    expect(html).toContain("Today&#x27;s class update");
    expect(html).toContain("Maths: fractions worksheet page 12");
    expect(html).toContain("Send for approval");
    const composer = renderComposer({ bullets: ["Maths: fractions worksheet page 12", ""] });
    expect(composer).toContain("Library books due tomorrow");
    expect(composer).toContain(
      "Sent from the school&#x27;s official channel after office approval — never your personal phone.",
    );
    expect(composer).toContain('value="email"');
    expect(composer).toContain('value="whatsapp"');
    expect(composer).toContain(">WhatsApp<");
    expect(composer).toContain("34/280");
  });

  it("disables submit while bullets are empty or whitespace", () => {
    const html = renderComposer({ bullets: ["   "] });
    expect(html).toMatch(/data-testid="class-update-submit"[^>]*disabled=""/);
    const ready = renderComposer({ bullets: ["Library books due tomorrow"] });
    expect(ready).not.toMatch(/data-testid="class-update-submit"[^>]*disabled=""/);
  });

  it("derives grade options from the register classes, then student grades", () => {
    expect(gradeOptionsFromRegister(baseData())).toEqual(["3"]);
    expect(
      gradeOptionsFromRegister(baseData({ classes: ["3A", "3B"] })),
    ).toEqual(["3A", "3B"]);
    expect(
      gradeOptionsFromRegister(
        baseData({
          classes: [],
          students: [
            { student_id: 1, name: "Maya Haddad", grade_level: 4, status: null, source: null },
            { student_id: 2, name: "Omar Rizk", grade_level: 4, status: null, source: null },
          ],
        }),
      ),
    ).toEqual(["4"]);
    expect(gradeOptionsFromRegister(baseData({ classes: [], students: [] }))).toEqual([]);
  });

  it("adds and removes bullets, capped at 10 rows", () => {
    expect(addClassUpdateBullet(["One"])).toEqual(["One", ""]);
    const ten = Array.from({ length: 10 }, (_, i) => `Bullet ${i + 1}`);
    expect(addClassUpdateBullet(ten)).toHaveLength(10);
    expect(removeClassUpdateBullet(["One", "Two", "Three"], 1)).toEqual([
      "One",
      "Three",
    ]);
    expect(removeClassUpdateBullet(["Only"], 0)).toEqual([""]);
  });

  it("builds the exact frozen payload (trimmed bullets, channel included)", () => {
    expect(
      buildClassUpdatePayload({
        gradeLevel: " 3 ",
        bullets: ["  Maths: fractions worksheet page 12  ", "", " Library books due tomorrow "],
        channel: "whatsapp",
      }),
    ).toEqual({
      grade_level: "3",
      bullets: ["Maths: fractions worksheet page 12", "Library books due tomorrow"],
      channel: "whatsapp",
    });
  });

  it("stageClassUpdate posts the exact contract payload", async () => {
    const fetchMock = vi.fn(async () => ({
      ok: true,
      status: 200,
      text: async () =>
        JSON.stringify({
          status: "OK",
          approval_id: "APR-1",
          domain: "family",
          channel: "whatsapp",
          recipient_count: 24,
          student_count: 25,
          message: "Staged for approval; nothing sent.",
        }),
    }));
    vi.stubGlobal("fetch", fetchMock);
    const response = await api.stageClassUpdate({
      grade_level: "3",
      bullets: ["Maths: fractions worksheet page 12"],
      channel: "whatsapp",
    });
    expect(response.recipient_count).toBe(24);
    const [url, init] = fetchMock.mock.calls[0] as unknown as [string, RequestInit];
    expect(url).toContain("/api/v1/grading/class-update/stage");
    expect(init.method).toBe("POST");
    expect(JSON.parse(String(init.body))).toEqual({
      grade_level: "3",
      bullets: ["Maths: fractions worksheet page 12"],
      channel: "whatsapp",
    });
  });

  it("shows the waiting-for-approval success card with recipient count and approvals link", () => {
    const result: ClassUpdateStageResponse = {
      status: "OK",
      approval_id: "APR-1",
      domain: "family",
      channel: "email",
      recipient_count: 24,
      student_count: 25,
      message: "Staged for approval; nothing sent.",
    };
    const html = renderComposer({
      bullets: ["Maths: fractions worksheet page 12"],
      result,
    });
    expect(html).toContain(
      "Waiting for office approval — nothing sent yet. 24 families will get it once approved.",
    );
    expect(html).toContain("APR-1");
    expect(html).toContain('href="/approvals"');
  });

  it("surfaces a server refusal (student name in a bullet) verbatim inline", async () => {
    const refusal =
      "Bullet 1 mentions a student by name. Remove student names from class updates and try again — nothing was sent.";
    const fetchMock = vi.fn(async () => ({
      ok: false,
      status: 422,
      text: async () => JSON.stringify({ detail: { message: refusal } }),
    }));
    vi.stubGlobal("fetch", fetchMock);
    let message = "";
    try {
      await api.stageClassUpdate({
        grade_level: "3",
        bullets: ["Maya Haddad finished her worksheet"],
        channel: "email",
      });
    } catch (caught) {
      message = caught instanceof Error ? caught.message : "";
    }
    expect(message).toBe(refusal);
    const html = renderComposer({
      bullets: ["Maya Haddad finished her worksheet"],
      error: message,
    });
    expect(html).toContain(refusal);
  });
});
