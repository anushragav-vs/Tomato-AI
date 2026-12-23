export const API_BASE =
  process.env.NEXT_PUBLIC_API_URL?.replace(/\/$/, "") || "http://localhost:8000";

// On Vercel Hobby with BACKEND_INTERNAL_URL rewrite configured, set
// NEXT_PUBLIC_USE_SAME_ORIGIN_API=true so admin /api/* requests stay same-origin.
export const ADMIN_API_BASE =
  process.env.NEXT_PUBLIC_USE_SAME_ORIGIN_API === "true" ? "" : API_BASE;

export class AuthRequiredError extends Error {
  constructor(message = "Admin authentication required.") {
    super(message);
    this.name = "AuthRequiredError";
  }
}

export async function apiFetch<T>(path: string, init?: RequestInit): Promise<T> {
  const res = await fetch(`${ADMIN_API_BASE}${path}`, {
    ...init,
    credentials: "include",
    headers: {
      "Content-Type": "application/json",
      ...(init?.headers || {}),
    },
    cache: "no-store",
  });
  if (res.status === 401) {
    throw new AuthRequiredError("Session expired or authentication required.");
  }
  if (!res.ok) {
    let msg = `Request failed (${res.status})`;
    try {
      const data = await res.json();
      msg = data?.error?.message || data?.detail?.error?.message || JSON.stringify(data);
    } catch {
      // ignore parse error
    }
    throw new Error(msg);
  }
  return res.json() as Promise<T>;
}
