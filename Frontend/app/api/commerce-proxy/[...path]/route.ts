import { NextRequest } from "next/server";

export const runtime = "nodejs";
export const dynamic = "force-dynamic";

const API_URL = (process.env.NEXT_PUBLIC_API_URL || "https://lbv-connect-api.onrender.com").replace(/\/$/, "");
const ALLOWED_PREFIXES = ["public/commerce/orders/"];

async function proxyPdf(request: NextRequest, context: { params: Promise<{ path: string[] }> }) {
  const { path } = await context.params;
  const joinedPath = path.join("/");
  if (!ALLOWED_PREFIXES.some(prefix => joinedPath.startsWith(prefix)) || !joinedPath.endsWith(".pdf")) {
    return Response.json({ detail: "Ressource introuvable." }, { status: 404 });
  }

  const upstreamUrl = new URL(`/${joinedPath}`, API_URL);
  request.nextUrl.searchParams.forEach((value, key) => upstreamUrl.searchParams.set(key, value));

  try {
    const upstream = await fetch(upstreamUrl, {
      method: "GET",
      headers: {
        Accept: "application/pdf",
        ...(request.headers.get("range") ? { Range: request.headers.get("range")! } : {}),
      },
      cache: "no-store",
      redirect: "follow",
      signal: AbortSignal.timeout(90000),
    });

    const headers = new Headers();
    for (const name of ["content-type", "content-length", "content-disposition", "content-range", "accept-ranges", "cache-control"]) {
      const value = upstream.headers.get(name);
      if (value) headers.set(name, value);
    }
    headers.set("Cache-Control", "no-store");
    headers.set("X-Content-Type-Options", "nosniff");
    if (!headers.has("content-type")) headers.set("content-type", "application/pdf");

    return new Response(upstream.body, {
      status: upstream.status,
      headers,
    });
  } catch (error) {
    console.error("Commerce PDF proxy failed", error);
    return Response.json(
      { detail: "Le serveur de billets ne répond pas. Réessaie dans un instant." },
      { status: error instanceof Error && error.name === "TimeoutError" ? 504 : 502 },
    );
  }
}

export async function GET(request: NextRequest, context: { params: Promise<{ path: string[] }> }) {
  return proxyPdf(request, context);
}

export async function HEAD(request: NextRequest, context: { params: Promise<{ path: string[] }> }) {
  return proxyPdf(request, context);
}
