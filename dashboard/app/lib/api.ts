/** Shared client for the Control API (proxied at /control by next.config). */
export async function apiJson<T>(path: string, body?: unknown, method = body !== undefined ? "POST" : "GET"): Promise<T> {
  const res = await fetch("/control" + path, {
    method,
    headers: body !== undefined ? { "Content-Type": "application/json" } : undefined,
    body: body !== undefined ? JSON.stringify(body) : undefined,
    cache: "no-store",
  });
  const data = await res.json().catch(() => ({}));
  if (!res.ok) {
    throw new Error(data?.detail?.[0]?.msg || data?.detail || data?.error?.message || `Request failed (${res.status})`);
  }
  return data;
}

export function str(value: unknown, fallback = ""): string {
  return typeof value === "string" ? value : value == null ? fallback : JSON.stringify(value);
}
