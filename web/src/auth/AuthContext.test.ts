import { createElement } from "react";
import { renderToStaticMarkup } from "react-dom/server";
import { afterEach, describe, expect, it, vi } from "vitest";
import {
  ApiError,
  api,
  clearSession,
  getSessionToken,
} from "../api/client";
import type { MeResponse } from "../api/types";
import {
  AuthContext,
  SignIn,
  signInErrorMessage,
  submitPasswordSignIn,
  submitServiceKeySignIn,
  type AuthContextValue,
} from "./AuthContext";
import {
  MustChangePasswordCard,
  submitPasswordChange,
} from "../components/Layout";

const authBody = {
  status: "ok",
  token: "token-1",
  token_type: "bearer",
  expires_in: 3600,
  expires_at: 4102444800,
  csrf_token: "csrf-1",
  user: {
    person_id: "person-1",
    name: "Teacher One",
    email: null,
    role: "teacher",
    school_id: "default",
  },
  permissions: [],
};

function mockFetch(status: number, body: unknown) {
  const fetchMock = vi.fn(async (_url: string, _init?: RequestInit) => ({
    ok: status >= 200 && status < 300,
    status,
    text: async () => JSON.stringify(body),
  }));
  vi.stubGlobal("fetch", fetchMock);
  return fetchMock;
}

function lastCall(fetchMock: ReturnType<typeof mockFetch>) {
  const [url, init] = fetchMock.mock.calls.at(-1) ?? [];
  return { url: String(url), init: init as RequestInit };
}

afterEach(() => {
  vi.unstubAllGlobals();
  clearSession();
});

describe("api.loginWithPassword", () => {
  it("posts person credentials and applies the returned session token", async () => {
    const fetchMock = mockFetch(200, authBody);
    const auth = await api.loginWithPassword({
      school_id: "default",
      person_id: " person-1 ",
      password: "temporary-1",
    });
    const { url, init } = lastCall(fetchMock);
    expect(url).toBe("/api/v1/auth/password");
    expect(init.method).toBe("POST");
    expect(JSON.parse(String(init.body))).toEqual({
      school_id: "default",
      person_id: "person-1",
      password: "temporary-1",
    });
    expect(auth.token).toBe("token-1");
    expect(getSessionToken()).toBe("token-1");
  });

  it("omits an empty school_id", async () => {
    const fetchMock = mockFetch(200, authBody);
    await api.loginWithPassword({
      school_id: "  ",
      person_id: "person-1",
      password: "temporary-1",
    });
    const { init } = lastCall(fetchMock);
    expect(JSON.parse(String(init.body))).toEqual({
      person_id: "person-1",
      password: "temporary-1",
    });
  });

  it("surfaces the server plain-English error detail on 401", async () => {
    mockFetch(401, { detail: "Invalid person ID or password. Check both and try again." });
    await expect(
      api.loginWithPassword({ person_id: "person-1", password: "wrong" }),
    ).rejects.toMatchObject({
      status: 401,
      message: "Invalid person ID or password. Check both and try again.",
    });
  });

  it("surfaces a top-level message on 423 locked", async () => {
    mockFetch(423, {
      message: "This account is locked after too many tries. Ask an administrator to unlock it.",
    });
    const problem = await api
      .loginWithPassword({ person_id: "person-1", password: "x" })
      .catch((caught) => caught);
    expect(problem).toBeInstanceOf(ApiError);
    expect((problem as ApiError).status).toBe(423);
    expect((problem as Error).message).toContain("locked");
  });
});

describe("api.changePassword", () => {
  it("posts current and new password to the change endpoint", async () => {
    const fetchMock = mockFetch(200, { status: "ok" });
    await api.changePassword({
      current_password: "temporary-1",
      new_password: "a-brand-new-password",
    });
    const { url, init } = lastCall(fetchMock);
    expect(url).toBe("/api/v1/auth/password/change");
    expect(JSON.parse(String(init.body))).toEqual({
      current_password: "temporary-1",
      new_password: "a-brand-new-password",
    });
  });

  it("surfaces the server min-length error instead of inventing one", async () => {
    mockFetch(400, { detail: "New password must be at least 10 characters." });
    await expect(
      api.changePassword({ current_password: "temporary-1", new_password: "short" }),
    ).rejects.toMatchObject({
      status: 400,
      message: "New password must be at least 10 characters.",
    });
  });
});

describe("password-endpoint 401s are not session expiry", () => {
  it("does not dispatch auth-expired for a wrong current password, but does for /me", async () => {
    const dispatchEvent = vi.fn(() => true);
    vi.stubGlobal("window", {
      dispatchEvent,
      location: { pathname: "/app/" },
    });
    mockFetch(401, { detail: "Current password is incorrect." });
    await expect(
      api.changePassword({ current_password: "nope", new_password: "a-brand-new-password" }),
    ).rejects.toMatchObject({ status: 401 });
    expect(dispatchEvent).not.toHaveBeenCalled();

    await expect(api.me()).rejects.toMatchObject({ status: 401 });
    expect(dispatchEvent).toHaveBeenCalledTimes(1);
  });
});

describe("service-key sign-in regression", () => {
  it("still exchanges the key at /auth/session with the X-API-Key header", async () => {
    const fetchMock = mockFetch(200, authBody);
    await api.createSession(" dev-key ");
    const { url, init } = lastCall(fetchMock);
    expect(url).toBe("/api/v1/auth/session");
    expect((init.headers as Headers).get("X-API-Key")).toBe("dev-key");
    expect(getSessionToken()).toBe("token-1");
  });

  it("refuses an empty key without calling sign-in", async () => {
    const signInWithKey = vi.fn(async () => true);
    expect(await submitServiceKeySignIn(signInWithKey, "   ")).toBe(false);
    expect(signInWithKey).not.toHaveBeenCalled();
  });
});

function authValue(overrides: Partial<AuthContextValue> = {}): AuthContextValue {
  return {
    user: null,
    loading: false,
    error: null,
    scopes: null,
    permVersion: null,
    roles: [],
    mustChangePassword: false,
    signInWithKey: async () => false,
    signInWithPassword: async () => false,
    refreshMe: async () => null,
    signOut: async () => {},
    ...overrides,
  };
}

describe("SignIn", () => {
  it("defaults to the unchanged service-key form with a Password tab beside it", () => {
    const html = renderToStaticMarkup(
      createElement(
        AuthContext.Provider,
        { value: authValue() },
        createElement(SignIn, null),
      ),
    );
    expect(html).toContain('id="service-key"');
    expect(html).toContain("Service API key");
    expect(html).toContain(">Password</button>");
    expect(html).not.toContain('id="person-id"');
  });

  it("renders the password form with school defaulting to \"default\"", () => {
    const html = renderToStaticMarkup(
      createElement(
        AuthContext.Provider,
        { value: authValue() },
        createElement(SignIn, { initialMode: "password" }),
      ),
    );
    expect(html).toContain('id="school-id"');
    expect(html).toContain('value="default"');
    expect(html).toContain('id="person-id"');
    expect(html).toContain('id="password"');
    expect(html).toContain('type="password"');
    expect(html).not.toContain('id="service-key"');
  });

  it("submits trimmed credentials with the default school to signInWithPassword", async () => {
    const signInWithPassword = vi.fn(async () => true);
    const ok = await submitPasswordSignIn(signInWithPassword, {
      school_id: "  ",
      person_id: " person-9 ",
      password: "temporary-1",
    });
    expect(ok).toBe(true);
    expect(signInWithPassword).toHaveBeenCalledWith({
      school_id: "default",
      person_id: "person-9",
      password: "temporary-1",
    });
  });

  it("does not submit a password sign-in without a person ID", async () => {
    const signInWithPassword = vi.fn(async () => true);
    expect(
      await submitPasswordSignIn(signInWithPassword, {
        person_id: " ",
        password: "temporary-1",
      }),
    ).toBe(false);
    expect(signInWithPassword).not.toHaveBeenCalled();
  });

  it("reads the plain-English message out of an ApiError", () => {
    expect(signInErrorMessage(new ApiError(403, { detail: "No role assigned." }))).toBe(
      "No role assigned.",
    );
    expect(signInErrorMessage(null)).toBeNull();
  });
});

describe("MustChangePasswordCard", () => {
  it("renders the change form with the min-10 hint when must_change_password is set", () => {
    const html = renderToStaticMarkup(
      createElement(
        AuthContext.Provider,
        { value: authValue({ mustChangePassword: true }) },
        createElement(MustChangePasswordCard, null),
      ),
    );
    expect(html).toContain("Change your password");
    expect(html).toContain('id="current-password"');
    expect(html).toContain('id="new-password"');
    expect(html).toContain("At least 10 characters.");
    expect(html).not.toContain("Dismiss");
  });

  it("renders nothing once /me no longer requires a change", () => {
    const html = renderToStaticMarkup(
      createElement(
        AuthContext.Provider,
        { value: authValue({ mustChangePassword: false }) },
        createElement(MustChangePasswordCard, null),
      ),
    );
    expect(html).toBe("");
  });

  it("changes the password first, then refreshes /me", async () => {
    const calls: string[] = [];
    const ok = await submitPasswordChange(
      async () => {
        calls.push("change");
      },
      async () => {
        calls.push("refresh");
        return {} as MeResponse;
      },
      { current_password: "temporary-1", new_password: "a-brand-new-password" },
    );
    expect(ok).toBe(true);
    expect(calls).toEqual(["change", "refresh"]);
  });

  it("does not refresh /me when the change is refused", async () => {
    const refreshMe = vi.fn(async () => null);
    await expect(
      submitPasswordChange(
        async () => {
          throw new ApiError(400, {
            detail: "New password must be at least 10 characters.",
          });
        },
        refreshMe,
        { current_password: "temporary-1", new_password: "short" },
      ),
    ).rejects.toMatchObject({ status: 400 });
    expect(refreshMe).not.toHaveBeenCalled();
  });
});
