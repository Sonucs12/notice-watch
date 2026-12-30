import { handleUpdate } from "../../../lib/bot.ts";
import { envRedis } from "../../../lib/redis.ts";
import { Store } from "../../../lib/store.ts";
import { telegram } from "../../../lib/telegram.ts";

export const maxDuration = 30;
export const dynamic = "force-dynamic";

export async function POST(req: Request) {
  const secret = process.env.TELEGRAM_WEBHOOK_SECRET;
  if (!secret || req.headers.get("x-telegram-bot-api-secret-token") !== secret) return new Response("no", { status: 401 });
  const upd = await req.json().catch(() => null);
  if (!upd) return new Response("ok");
  const store = new Store(envRedis());
  try {
    await handleUpdate({ store, tg: telegram(process.env.TELEGRAM_BOT_TOKEN ?? "") }, upd);
  } catch (err) {
    // Always answer 200, or Telegram sends the same message again and again.
    console.error("update failed", err);
    await store.log("error", String((err as Error)?.message ?? err).slice(0, 200)).catch(() => {});
  }
  return new Response("ok");
}
