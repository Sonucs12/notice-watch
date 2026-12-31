// The bot's public address and the website address (used for the sitemap, links and search-engine tags).
export const BOT_USERNAME = "watchmbot";
export const BOT_URL = `https://t.me/${BOT_USERNAME}`;
export const SITE_NAME = "Notice Watch";
export const SITE_URL = (process.env.NEXT_PUBLIC_SITE_URL || (process.env.VERCEL_PROJECT_PRODUCTION_URL ? `https://${process.env.VERCEL_PROJECT_PRODUCTION_URL}` : "https://noticewatchbot.vercel.app")).replace(/\/+$/, "");
export const SITE_DESCRIPTION = "Notice Watch is a free Telegram bot that sends you a message the moment a new notice, circular or registration link appears on Bihar sports and Athletics Federation of India websites. Add your own pages too.";
export const GOOGLE_VERIFICATION = "vkQzM28LhTGJ-Vjxn2O87-NRM254jzK0EEtV41ljVHw";
