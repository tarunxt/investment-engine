import { handlers } from "@/auth";
import { isAuthSessionCookie } from "@/lib/authSessionCookie";

async function handleAuth(request: Parameters<typeof handlers.GET>[0]) {
  const handler = request.method === "POST" ? handlers.POST : handlers.GET;
  const response = await handler(request);
  if (new URL(request.url).pathname.replace(/\/$/, "") !== "/api/auth/session") {
    return response;
  }

  // Auth.js re-encodes the incoming session on public reads and client updates.
  // A slow response from another tab must not overwrite a trusted renewal.
  const headers = new Headers(response.headers);
  const cookies = headers.getSetCookie();
  headers.delete("set-cookie");
  for (const cookie of cookies) {
    if (!isAuthSessionCookie(cookie.split("=", 1)[0])) headers.append("set-cookie", cookie);
  }
  return new Response(response.body, { status: response.status, statusText: response.statusText, headers });
}

export const GET = handleAuth;
export const POST = handleAuth;
