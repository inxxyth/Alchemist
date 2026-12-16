export const ENTERPRISE_API_PREFIX = "/api/enterprise/v1";

export async function enterpriseRequest<T>(
  path: string,
  init: RequestInit = {},
): Promise<T> {
  if (!path.startsWith("/")) {
    throw new Error("enterprise API path must start with a slash");
  }
  const response = await fetch(`${ENTERPRISE_API_PREFIX}${path}`, {
    credentials: "include",
    ...init,
    headers: {
      "Content-Type": "application/json",
      ...(init.headers ?? {}),
    },
  });
  if (!response.ok) {
    let message = "";
    try {
      const payload = (await response.json()) as { message?: unknown };
      if (payload && typeof payload.message === "string") {
        message = payload.message;
      }
    } catch {
      /* non-JSON error body */
    }
    throw new Error(message || `enterprise API request failed with HTTP ${response.status}`);
  }
  return (await response.json()) as T;
}
