import { dashboardData, isAdmin } from "../../../../lib/admin.ts";
import { envRedis } from "../../../../lib/redis.ts";
import { telegram } from "../../../../lib/telegram.ts";

export const dynamic = "force-dynamic";

export async function GET(req: Request) {
  if (!isAdmin(req)) return Response.json({ error: "login" }, { status: 401 });
  try {
    const tg = telegram(process.env.TELEGRAM_BOT_TOKEN ?? "");
    const data = await dashboardData(envRedis(), async () => (await tg.call("getWebhookInfo", {})).result ?? null);
    return Response.json(data, { headers: { "Cache-Control": "no-store" } });
  } catch (err) {
    return Response.json({ error: "redis", detail: String((err as Error).message) }, { status: 500 });
  }
}
