import { describe, expect, it } from "vitest";
import { NAV_GROUPS, visibleNavGroups } from "./Layout";

const pathList = (groups: ReturnType<typeof visibleNavGroups>) =>
  groups.flatMap((group) => group.items.map((item) => item.to));

const allNavPaths = NAV_GROUPS.flatMap((group) =>
  group.items.map((item) => item.to),
);

const principal = {
  scopes: [
    "attendance",
    "cover",
    "family",
    "clinic",
    "grading",
    "roster",
    "policy",
    "connector",
    "system",
    "audit",
    "rbac",
    "outbox",
  ].flatMap((domain) =>
    ["read", "propose", "approve"].map((action) => `${domain}:${action}`),
  ),
  permissions: [],
};

const vicePrincipal = {
  scopes: [
    "attendance:read",
    "attendance:propose",
    "attendance:approve",
    "cover:read",
    "cover:propose",
    "cover:approve",
    "family:read",
    "family:propose",
    "family:approve",
    "audit:read",
  ],
  permissions: [],
};

const frontOffice = {
  scopes: [
    "roster:read",
    "attendance:read",
    "attendance:propose",
    "attendance:approve",
    "family:approve",
    "outbox:read",
  ],
  permissions: [],
};

const nurse = {
  scopes: ["clinic:read", "clinic:propose", "clinic:approve", "audit:read"],
  permissions: [],
};

const teacher = {
  scopes: [
    "grading:read",
    "grading:propose",
    "grading:approve",
    "attendance:propose",
    "cover:propose",
  ],
  permissions: [],
};

const systemAdmin = {
  scopes: ["system:admin", "connector:configure", "rbac:admin", "audit:read"],
  permissions: [],
};

describe("nav visibility from a mocked /me", () => {
  it("gives the principal/admin every nav item", () => {
    expect(new Set(pathList(visibleNavGroups(principal)))).toEqual(
      new Set(allNavPaths),
    );
  });

  it("gives the vice-principal operations without clinic or grading", () => {
    const paths = pathList(visibleNavGroups(vicePrincipal));
    expect(paths).toEqual(
      expect.arrayContaining([
        "/attendance",
        "/substitutes",
        "/compliance",
        "/approvals",
      ]),
    );
    expect(paths).not.toContain("/clinic");
    expect(paths).not.toContain("/grading");
    expect(paths).not.toContain("/templates");
    expect(paths).not.toContain("/connectors");
  });

  it("gives the front office attendance follow-ups and the outbox queue", () => {
    const paths = pathList(visibleNavGroups(frontOffice));
    expect(paths).toEqual(
      expect.arrayContaining(["/attendance", "/approvals"]),
    );
    expect(paths).not.toContain("/clinic");
    expect(paths).not.toContain("/grading");
    expect(paths).not.toContain("/audit");
  });

  it("lands the nurse in the clinic house with no grades or campaigns", () => {
    const paths = pathList(visibleNavGroups(nurse));
    expect(paths).toEqual(
      expect.arrayContaining(["/clinic", "/approvals", "/audit"]),
    );
    expect(paths).not.toContain("/grading");
    expect(paths).not.toContain("/curriculum");
    expect(paths).not.toContain("/templates");
  });

  it("gives the teacher own-class work and no audit", () => {
    const paths = pathList(visibleNavGroups(teacher));
    expect(paths).toEqual(
      expect.arrayContaining([
        "/grading",
        "/curriculum",
        "/attendance",
        "/substitutes",
      ]),
    );
    expect(paths).not.toContain("/audit");
    expect(paths).not.toContain("/clinic");
    expect(paths).not.toContain("/templates");
  });

  it("gives IT admin system settings and connectors only", () => {
    const paths = pathList(visibleNavGroups(systemAdmin));
    expect(new Set(paths)).toEqual(new Set(["/connectors", "/audit"]));
    expect(paths).not.toContain("/");
    expect(paths).not.toContain("/clinic");
    expect(paths).not.toContain("/grading");
    expect(paths).not.toContain("/chat");
  });
});

describe("nav visibility on a legacy /me", () => {
  it("keeps today's links when scopes are absent", () => {
    const legacyNurse = { permissions: ["dashboard", "chat", "clinic"] };
    const paths = pathList(visibleNavGroups(legacyNurse));
    expect(paths).toEqual(
      expect.arrayContaining(["/", "/chat", "/clinic", "/plugin", "/connectors"]),
    );
    expect(paths).not.toContain("/grading");
    expect(paths).not.toContain("/audit");
  });
});
