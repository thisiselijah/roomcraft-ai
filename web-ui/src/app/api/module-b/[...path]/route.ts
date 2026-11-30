import type { NextRequest } from "next/server";

/**
 * Proxy to the Module B service (module_b/service), so the browser never talks
 * to the GPU host directly and the token stays on the server.
 *
 *   MODULE_B_URL    service base URL (default http://127.0.0.1:8100)
 *   MODULE_B_TOKEN  sent as "Authorization: Bearer …" when set
 */
const BASE_URL = (process.env.MODULE_B_URL ?? "http://127.0.0.1:8100").replace(/\/+$/, "");
const TOKEN = process.env.MODULE_B_TOKEN;

/** The only service paths the browser may reach. */
const ALLOWED = /^(health|templates|furniture(\/[0-9a-f]{32}(\/files\/[\w.-]+(\/[\w.-]+)*)?)?)$/;

/** Response headers worth passing through. */
const PASS_HEADERS = ["content-type", "content-length", "content-disposition", "last-modified", "etag"];

type Context = { params: Promise<{ path: string[] }> };

async function proxy(request: NextRequest, { params }: Context): Promise<Response> {
  const path = (await params).path.join("/");
  if (!ALLOWED.test(path) || path.split("/").some((seg) => seg === "." || seg === "..")) {
    return Response.json({ detail: "not found" }, { status: 404 });
  }

  const headers = new Headers();
  const contentType = request.headers.get("content-type");
  if (contentType) headers.set("content-type", contentType);
  if (TOKEN) headers.set("authorization", `Bearer ${TOKEN}`);

  const hasBody = request.method === "POST";
  let upstream: Response;
  try {
    upstream = await fetch(`${BASE_URL}/${path}${request.nextUrl.search}`, {
      method: request.method,
      headers,
      body: hasBody ? request.body : undefined,
      // Required by Node's fetch to stream a request body (multipart uploads).
      ...(hasBody ? { duplex: "half" } : {}),
      cache: "no-store",
      signal: request.signal,
    } as RequestInit);
  } catch {
    return Response.json({ detail: "Module B service is unreachable" }, { status: 502 });
  }

  const out = new Headers();
  for (const name of PASS_HEADERS) {
    const value = upstream.headers.get(name);
    if (value) out.set(name, value);
  }
  // Output files never change for a given item id.
  out.set("cache-control", path.includes("/files/") && upstream.ok ? "private, max-age=31536000, immutable" : "no-store");
  return new Response(upstream.body, { status: upstream.status, headers: out });
}

export { proxy as GET, proxy as POST, proxy as DELETE };
