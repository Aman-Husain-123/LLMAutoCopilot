import { NextRequest } from "next/server";

type Context = { params: Promise<{ path: string[] }> };

async function proxy(request: NextRequest, context: Context) {
  const { path } = await context.params;
  if (
    !["v1", "health"].includes(path[0]) ||
    path.some((part) => !/^[a-z0-9_-]+$/i.test(part))
  ) {
    return Response.json(
      { error: { message: "Unknown API path." } },
      { status: 404 },
    );
  }
  const endpoint = new URL(
    "/" + path.join("/"),
    process.env.API_BASE_URL || "http://127.0.0.1:8000",
  );
  endpoint.search = request.nextUrl.search;
  const headers = new Headers();
  for (const key of ["content-type", "idempotency-key"]) {
    const value = request.headers.get(key);
    if (value) headers.set(key, value);
  }
  if (process.env.AUTOPILOT_API_KEY) {
    headers.set("x-api-key", process.env.AUTOPILOT_API_KEY);
  }
  if (["POST", "PUT"].includes(request.method)) {
    const origin = request.headers.get("origin");
    if (origin) {
      let originHost: string | null = null;
      try {
        originHost = new URL(origin).host;
      } catch {
        originHost = null;
      }
      if (originHost !== request.headers.get("host")) {
        return Response.json(
          { error: { message: "Use the local dashboard origin." } },
          { status: 403 },
        );
      }
    }
  }
  try {
    const options: RequestInit & { duplex?: "half" } = {
      method: request.method,
      headers,
      cache: "no-store",
    };
    if (request.body && request.method !== "GET") {
      options.body = request.body;
      options.duplex = "half";
    }
    const upstream = await fetch(endpoint, options);
    const outgoing = new Headers({
      "content-type": "application/json",
      "cache-control": "no-store",
    });
    const retry = upstream.headers.get("retry-after");
    if (retry) outgoing.set("retry-after", retry);
    return new Response(upstream.body, {
      status: upstream.status,
      headers: outgoing,
    });
  } catch {
    return Response.json(
      { error: { message: "The routing API is unavailable." } },
      { status: 503 },
    );
  }
}
export { proxy as GET, proxy as POST, proxy as PUT };
