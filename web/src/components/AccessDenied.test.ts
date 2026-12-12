import { createElement, type ReactElement } from "react";
import { renderToStaticMarkup } from "react-dom/server";
import { MemoryRouter, Route, Routes } from "react-router-dom";
import { describe, expect, it } from "vitest";
import type { MeResponse } from "../api/types";
import { AuthContext, RequirePermission } from "../auth/AuthContext";
import { navAccess } from "../lib/branding";
import { LocaleProvider } from "./LocaleProvider";
import { AccessDenied, type AccessDeniedProps } from "./AccessDenied";

const nurse: MeResponse = {
  status: "ok",
  authenticated: true,
  auth_kind: "session",
  user: {
    person_id: "person-nurse",
    name: "School nurse",
    email: null,
    role: "nurse",
    school_id: "school-1",
  },
  permissions: [],
  scopes: ["clinic:read", "clinic:propose", "clinic:approve", "audit:read"],
  perm_version: 7,
  roles: ["nurse"],
  expires_at: null,
};

function render(props: AccessDeniedProps) {
  return renderToStaticMarkup(
    createElement(
      MemoryRouter,
      null,
      createElement(LocaleProvider, null, createElement(AccessDenied, props)),
    ),
  );
}

/** Render a real route through the production auth/scope gate. */
function renderRoute(path: string, element: ReactElement) {
  return renderToStaticMarkup(
    createElement(
      MemoryRouter,
      { initialEntries: [path] },
      createElement(
        AuthContext.Provider,
        {
          value: {
            user: nurse,
            loading: false,
            error: null,
            scopes: nurse.scopes ?? null,
            permVersion: nurse.perm_version ?? null,
            roles: nurse.roles ?? [],
            mustChangePassword: false,
            signInWithKey: async () => false,
            signInWithPassword: async () => false,
            refreshMe: async () => nurse,
            signOut: async () => {},
          },
        },
        createElement(
          LocaleProvider,
          null,
          createElement(
            Routes,
            null,
            createElement(Route, { path, element }),
          ),
        ),
      ),
    ),
  );
}

describe("AccessDenied", () => {
  it("answers a hidden-route direct URL in plain English", () => {
    const html = render({
      required: ["audit:read"],
      role: "nurse",
      path: "/audit",
      homePath: "/clinic",
      permVersion: 7,
    });
    expect(html).toContain("This screen is outside your role");
    expect(html).toContain("/audit");
    expect(html).toContain("audit:read");
    expect(html).toContain("nurse");
    expect(html).toContain("What is missing");
    expect(html).toContain("What you can try next");
    expect(html).toContain('href="/clinic"');
    expect(html).toContain("Permissions version 7");
    expect(html).not.toContain("Something went wrong");
  });

  it("still gives a next step when the role has no home screen", () => {
    const html = render({
      required: ["roster:read", "policy:read"],
      role: "guest",
      path: "/graph",
      homePath: null,
    });
    expect(html).toContain("roster:read, policy:read");
    expect(html).toContain("grant a read permission");
  });

  it("renders the denial page for a direct URL the role cannot open", () => {
    const clinicMarker = createElement("div", null, "CLINIC_SCREEN_MARKER");
    const html = renderRoute(
      "/clinic",
      createElement(RequirePermission, {
        rule: navAccess["/clinic"],
        children: clinicMarker,
      }),
    );
    // The nurse holds clinic:read, so the real screen wins.
    expect(html).toContain("CLINIC_SCREEN_MARKER");
    expect(html).not.toContain("This screen is outside your role");

    const attendanceMarker = createElement(
      "div",
      null,
      "ATTENDANCE_SCREEN_MARKER",
    );
    const denied = renderRoute(
      "/attendance",
      createElement(RequirePermission, {
        rule: navAccess["/attendance"],
        children: attendanceMarker,
      }),
    );
    // Same signed-in nurse, direct URL only: no crash, no blank screen.
    expect(denied).not.toContain("ATTENDANCE_SCREEN_MARKER");
    expect(denied).toContain("This screen is outside your role");
    expect(denied).toContain("attendance:read");
    expect(denied).toContain("nurse");
  });
});
