import { vi } from "vitest";

export type Route = (url: URL, init: RequestInit) => { status?: number; body: unknown } | undefined;

/** Replace fetch with a table of handlers; records every call for assertions. */
export function mockFetch(routes: Record<string, unknown | Route>) {
  const calls: { method: string; path: string; query: string; body: unknown; auth: string | null }[] = [];
  const fn = vi.fn(async (input: RequestInfo | URL, init: RequestInit = {}) => {
    const url = new URL(String(input), "http://localhost");
    const method = init.method ?? "GET";
    const headers = (init.headers ?? {}) as Record<string, string>;
    const body = typeof init.body === "string" ? JSON.parse(init.body) : init.body ?? null;
    calls.push({ method, path: url.pathname.replace("/api/v1", ""), query: url.search, body, auth: headers.Authorization ?? null });
    const key = `${method} ${url.pathname.replace("/api/v1", "")}`;
    const handler = routes[key] ?? routes[url.pathname.replace("/api/v1", "")];
    let res: { status?: number; body: unknown } = { status: 404, body: { detail: `no mock for ${key}` } };
    if (typeof handler === "function") res = (handler as Route)(url, init) ?? res;
    else if (handler !== undefined) res = { status: 200, body: handler };
    return new Response(JSON.stringify(res.body), { status: res.status ?? 200, headers: { "Content-Type": "application/json" } });
  });
  vi.stubGlobal("fetch", fn);
  return calls;
}
