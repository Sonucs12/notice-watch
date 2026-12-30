export type Markup = { inline_keyboard: Record<string, string>[][] };
export interface Tg {
  call(method: string, params: Record<string, unknown>): Promise<any>;
  send(chat: number, text: string, markup?: Markup): Promise<boolean>;
  edit(chat: number, messageId: number, text: string, markup?: Markup): Promise<boolean>;
  answer(callbackId: string, text?: string): Promise<void>;
}

export function telegram(token: string, fetchImpl: typeof fetch = fetch): Tg {
  const api = `https://api.telegram.org/bot${token}/`;
  async function call(method: string, params: Record<string, unknown>): Promise<any> {
    try {
      const res = await fetchImpl(api + method, {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify(params),
        cache: "no-store",
      });
      return await res.json();
    } catch (err) {
      return { ok: false, error_code: 0, description: String(err) };
    }
  }
  return {
    call,
    // false when the person blocked the bot
    async send(chat, text, markup) {
      for (let i = 0; i < text.length || i === 0; i += 3800) {
        const extra = markup && i + 3800 >= text.length ? { reply_markup: markup } : {};
        const res = await call("sendMessage", {
          chat_id: chat, text: text.slice(i, i + 3800), parse_mode: "HTML", disable_web_page_preview: true, ...extra,
        });
        const d = String(res.description ?? "");
        if (!res.ok && (res.error_code === 400 || res.error_code === 403) && (d.includes("blocked") || d.includes("chat not found"))) return false;
      }
      return true;
    },
    async edit(chat, messageId, text, markup) {
      const res = await call("editMessageText", {
        chat_id: chat, message_id: messageId, text: text.slice(0, 3800), parse_mode: "HTML",
        disable_web_page_preview: true, ...(markup ? { reply_markup: markup } : {}),
      });
      return !!res.ok || String(res.description ?? "").includes("not modified");
    },
    async answer(callbackId, text = "") {
      await call("answerCallbackQuery", { callback_query_id: callbackId, text: text.slice(0, 150) });
    },
  };
}
