import { describe, expect, it } from "vitest";
import {
  canAccess,
  canApproveAny,
  canRestage,
  hasScope,
  homePathFor,
  navAccess,
} from "./branding";

const ALL_DOMAINS = [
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
];

const principal = {
  scopes: ALL_DOMAINS.flatMap((domain) =>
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
  scopes: [
    "clinic:read",
    "clinic:propose",
    "clinic:approve",
    "audit:read",
  ],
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

describe("scope matching", () => {
  it("treats approve as stronger than propose and read, never the reverse", () => {
    expect(hasScope(["clinic:approve"], "clinic:read")).toBe(true);
    expect(hasScope(["clinic:approve"], "clinic:propose")).toBe(true);
    expect(hasScope(["clinic:propose"], "clinic:read")).toBe(true);
    expect(hasScope(["clinic:read"], "clinic:propose")).toBe(false);
    expect(hasScope(["clinic:read"], "clinic:approve")).toBe(false);
  });

  it("keeps admin/configure inside their own domain", () => {
    expect(hasScope(["system:admin"], "system:read")).toBe(true);
    expect(hasScope(["system:admin"], "clinic:read")).toBe(false);
    expect(hasScope(["connector:configure"], "connector:read")).toBe(true);
  });
});

describe("navigation gates", () => {
  it("opens the dashboard to the principal and the clinic to the nurse", () => {
    expect(canAccess(principal, navAccess["/"])).toBe(true);
    expect(canAccess(nurse, navAccess["/"])).toBe(false);
    expect(canAccess(nurse, navAccess["/clinic"])).toBe(true);
  });

  it("keeps IT admin out of every student-content screen", () => {
    for (const path of [
      "/",
      "/attendance",
      "/clinic",
      "/compliance",
      "/grading",
      "/curriculum",
      "/substitutes",
      "/graph",
      "/plugin",
      "/chat",
      "/artifacts",
    ]) {
      expect(canAccess(systemAdmin, navAccess[path])).toBe(false);
    }
    expect(canAccess(systemAdmin, navAccess["/connectors"])).toBe(true);
    expect(canAccess(systemAdmin, navAccess["/audit"])).toBe(true);
  });

  it("opens the approval queue to a domain approver or the outbox reader", () => {
    expect(canAccess(teacher, navAccess["/approvals"])).toBe(true);
    expect(
      canAccess({ scopes: ["outbox:read"] }, navAccess["/approvals"]),
    ).toBe(true);
    expect(canApproveAny({ scopes: ["grading:propose"] })).toBe(false);
    expect(canApproveAny({ scopes: ["outbox:read"] })).toBe(false);
    expect(canApproveAny({ scopes: ["clinic:approve"] })).toBe(true);
  });

  it("lets a proposer re-stage but not an outbox reader", () => {
    expect(canRestage({ scopes: ["attendance:propose"] })).toBe(true);
    expect(canRestage({ scopes: ["grading:approve"] })).toBe(true);
    expect(canRestage({ scopes: ["outbox:read"] })).toBe(false);
    expect(canRestage({ scopes: ["system:admin"] })).toBe(false);
  });
});

describe("legacy fallback while scopes are absent", () => {
  const legacyNurse = { permissions: ["dashboard", "chat", "clinic"] };

  it("uses the flat permissions array when /me has no scopes", () => {
    expect(canAccess(legacyNurse, navAccess["/clinic"])).toBe(true);
    expect(canAccess(legacyNurse, navAccess["/grading"])).toBe(false);
    expect(canAccess(legacyNurse, navAccess["/chat"])).toBe(true);
    expect(canAccess(legacyNurse, navAccess["/approvals"])).toBe(false);
  });

  it("never unions legacy permissions into a scopes response", () => {
    expect(
      canAccess(
        { scopes: [], permissions: ["dashboard", "chat", "clinic"] },
        navAccess["/clinic"],
      ),
    ).toBe(false);
  });
});

describe("role homes", () => {
  it("sends each role to the first house its scopes open", () => {
    expect(homePathFor(principal)).toBe("/");
    expect(homePathFor(vicePrincipal)).toBe("/attendance");
    expect(homePathFor(frontOffice)).toBe("/approvals");
    expect(homePathFor(nurse)).toBe("/clinic");
    expect(homePathFor(teacher)).toBe("/grading");
    expect(homePathFor(systemAdmin)).toBe("/connectors");
  });

  it("keeps today's dashboard landing on a legacy /me", () => {
    expect(homePathFor({ permissions: ["dashboard", "chat", "clinic"] })).toBe("/");
    expect(homePathFor({ permissions: ["chat", "clinic"] })).toBe("/clinic");
  });

  it("returns null when no scope opens a screen", () => {
    expect(homePathFor({ scopes: [], permissions: ["dashboard"] })).toBeNull();
  });

  it("still finds a home for a single narrow key", () => {
    expect(homePathFor({ scopes: ["roster:read"] })).toBe("/graph");
  });
});
