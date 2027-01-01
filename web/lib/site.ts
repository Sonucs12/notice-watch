// The bot's public address and the website address (used for the sitemap, links and search-engine tags).
export const BOT_USERNAME = "watchmbot";
export const BOT_URL = `https://t.me/${BOT_USERNAME}`;
export const SITE_NAME = "Notice Watch";
export const SITE_URL = (process.env.NEXT_PUBLIC_SITE_URL || (process.env.VERCEL_PROJECT_PRODUCTION_URL ? `https://${process.env.VERCEL_PROJECT_PRODUCTION_URL}` : "https://noticewatchbot.vercel.app")).replace(/\/+$/, "");
export const SITE_DESCRIPTION = "Add any website page and get a Telegram message the moment something new is posted there. Free, checked every minute. Ready-made pages for Bihar sports and Athletics Federation of India notices.";
export const GOOGLE_VERIFICATION = "vkQzM28LhTGJ-Vjxn2O87-NRM254jzK0EEtV41ljVHw";
