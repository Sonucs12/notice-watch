import { isAdmin } from "../../../../lib/admin.ts";
import { PROFILE } from "../../../../lib/screens.ts";
import { telegram } from "../../../../lib/telegram.ts";

export async function POST(req: Request) {
  if (!isAdmin(req)) return Response.json({ error: "login" }, { status: 401 });
  const secret = process.env.TELEGRAM_WEBHOOK_SECRET;
  if (!secret || !process.env.TELEGRAM_BOT_TOKEN) return Response.json({ error: "Set TELEGRAM_BOT_TOKEN and TELEGRAM_WEBHOOK_SECRET in Vercel first" }, { status: 400 });
  const tg = telegram(process.env.TELEGRAM_BOT_TOKEN);
  const url = new URL("/api/telegram", req.url).toString();
  const out = {
    webhook: await tg.call("setWebhook", { url, secret_token: secret, allowed_updates: ["message", "callback_query"], drop_pending_updates: false }),
    description: await tg.call("setMyDescription", { description: PROFILE.description }),
    short: await tg.call("setMyShortDescription", { short_description: PROFILE.short_description }),
    commands: await tg.call("setMyCommands", { commands: PROFILE.commands }),
  };
  return Response.json({ ok: Object.values(out).every((o: any) => o.ok), url, results: out });
}
