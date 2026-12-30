import { checkPassword, makeCookie } from "../../../../lib/admin.ts";

export async function POST(req: Request) {
  const body = await req.json().catch(() => ({}));
  await new Promise((r) => setTimeout(r, 600)); // slows down guessing
  if (!checkPassword(String(body.password ?? ""))) return Response.json({ ok: false }, { status: 401 });
  return Response.json({ ok: true }, { headers: { "Set-Cookie": makeCookie() } });
}
