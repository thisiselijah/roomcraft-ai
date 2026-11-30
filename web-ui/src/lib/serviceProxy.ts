import type { NextRequest } from "next/server";

/**
 * Route handler that forwards to a backend service (Module B, Module C), so
 * the browser never talks to the service host directly and its token stays on
 * the server. Only paths matching `allowed` are forwarded.
 */
export function serviceProxy({
  name,
  baseUrl,
  token,
  allowed,
  immutable,
}: {
  name: string;
  baseUrl: string;
  token?: string;
  /** Service paths (no leading slash) the browser may reach. */
  allowed: RegExp;
  /** Paths whose successful responses never change (cached for a year). */
  immutable?: RegExp;
}) {
  const base = baseUrl.replace(/\/+$/, "");
  const passHeaders = ["content-type", "content-length", "content-disposition", "last-modified", "etag"];

  return async function proxy(
    request: NextRequest,
    { params }: { params: Promise<{ path: string[] }> },
  ): Promise<Response> {
    const path = (await params).path.join("/");
    if (!allowed.test(path) || path.split("/").some((seg) => seg === "." || seg === "..")) {
      return Response.json({ detail: "not found" }, { status: 404 });
    }

    const headers = new Headers();
    const contentType = request.headers.get("content-type");
    if (contentType) headers.set("content-type", contentType);
    if (token) headers.set("authorization", `Bearer ${token}`);

    const hasBody = request.method === "POST";
    let upstream: Response;
    try {
      upstream = await fetch(`${base}/${path}${request.nextUrl.search}`, {
        method: request.method,
        headers,
        body: hasBody ? request.body : undefined,
        // Required by Node's fetch to stream a request body.
        ...(hasBody ? { duplex: "half" } : {}),
        cache: "no-store",
        signal: request.signal,
      } as RequestInit);
    } catch {
      return Response.json({ detail: `${name} service is unreachable` }, { status: 502 });
    }

    const out = new Headers();
    for (const h of passHeaders) {
      const value = upstream.headers.get(h);
      if (value) out.set(h, value);
    }
    out.set(
      "cache-control",
      upstream.ok && immutable?.test(path) ? "private, max-age=31536000, immutable" : "no-store",
    );
    return new Response(upstream.body, { status: upstream.status, headers: out });
  };
}
