import { clearCookie } from "../../../../lib/admin.ts";
export async function POST() {
  return Response.json({ ok: true }, { headers: { "Set-Cookie": clearCookie() } });
}
