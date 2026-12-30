# notice-watch

Watches web pages and sends a **Telegram message** when a new notice or circular link appears.
Made to catch athlete registration notices (Bihar sports and the Athletics Federation of India), but it works for any page.

It has two parts that share one free Upstash Redis database (layout in `docs/redis-schema.md`):

- **`web/` (Next.js on Vercel):** the Telegram bot itself. Telegram calls its webhook, so every message and button gets an **instant reply**. It also has the **admin dashboard** at `/admin`: bot health, users, every page being checked and whether it is blocked, and live activity.
- **`watch.py` (GitHub Actions):** the page checker. Each run stays alive about 5.5 minutes, checks every page every minute, sends the alerts and writes the health of each page back to Redis. It queues the next run itself, so there is almost no gap. The 5 minute schedule is only a backup. Standard library Python only.

## For the person who wants the alerts

1. Open Telegram and find the bot **@watchmbot**.
2. Send `/start`.
3. The bot replies "You are subscribed" at once. After that every new notice arrives as a message.

The bot is used with **buttons**: `/start` shows a menu with 📋 My sites, 🌐 Common sites, ➕ Add a site (tap it, then send the link), 📊 Status, 📖 Guide, ℹ️ Help and 🔕 Stop alerts. Each of your own sites has a 🗑 Remove button. The old commands still work: `/start` (get notices), `/guide` (how to add a page and which pages to add), `/watch <link>` (add a page of your own), `/sites` (your pages and the common pages), `/unwatch 1` (remove your page 1), `/status` (is it running, when it last checked), `/stop`, `/help`.

**Your own pages are private.** Only the person who added a page sees it in `/sites` and gets its alerts. Nobody sees other people's pages, names or how many people use the bot. Limits: 5 pages per person, 40 added pages in total, public websites only (local and internal addresses are refused), private chats only.

The bot shows an intro and a command menu before Start is pressed.

## Pages being watched

Edit `sites.json`. Each page needs an `id`, a `name` and a `url`.

```json
{"id": "dept", "name": "Bihar Sports Department (Notice)", "url": "https://betastate.bihar.gov.in/sports"}
```

- The first time a page is seen, its current links are remembered silently. Only links added later are sent.
- `"kind": "wp-media"` reads a WordPress uploads list (used for new circular PDFs on indianathletics.in).
- `"js": true` opens the page in a hidden browser (Playwright and Chromium, installed in the background at the start of a run) because its links are built by JavaScript. You do not have to set it: when a page has no links and looks like an empty JavaScript shell, the bot detects this itself and uses the browser from then on (up to 6 such pages; pages people add are loaded in a mode that refuses non-public addresses). A JavaScript page is checked every minute like the others, but each check takes about 5 to 15 seconds. During the first minute of a run the browser may still be starting: those pages are simply checked again at the next check.
- `"insecure": true` skips the certificate check for a site with a broken certificate.

## Setup (one time)

1. Create the bot with @BotFather and copy its token. Never put the token in a file.
2. Create a free database at upstash.com (Redis). Copy its **REST URL** and **REST token**.
3. **GitHub secrets** (repo Settings, Secrets and variables, Actions): `TELEGRAM_BOT_TOKEN`, `UPSTASH_REDIS_REST_URL`, `UPSTASH_REDIS_REST_TOKEN`. Keep `STATE_KEY` (the old key) for the first run only: it lets the checker copy the old people and pages into Redis once.
4. **Vercel**: import this repo, set **Root Directory** to `web`, and add the environment variables from `web/.env.example`: `TELEGRAM_BOT_TOKEN`, `UPSTASH_REDIS_REST_URL`, `UPSTASH_REDIS_REST_TOKEN`, `TELEGRAM_WEBHOOK_SECRET` (any long random text) and `ADMIN_PASSWORD`. Deploy.
5. Open `https://<your-app>.vercel.app/admin`, log in, press **Set up Telegram** (it connects the webhook and sets the bot intro and commands).
6. Actions tab, **Watch notices**, Run workflow once. After that each run starts the next one.

The old `state/state.enc` can be deleted after the first successful run (the dashboard Activity list shows "import: copied ..."). The bot does not poll Telegram any more, so do not run a second copy of the old version.

The dashboard shows the checker as stopped when the last page check is more than 10 minutes old, and Telegram's own webhook status (waiting messages, last error).

## Notes

- Between two runs of the checker there is a gap of roughly 20 to 40 seconds: a new notice that appears then is found at the next check (nothing is lost). Replies in Telegram are never delayed by it. If the chain ever breaks, the 5 minute schedule starts it again, but GitHub may start that late. Open the Actions tab and press Run workflow to start it by hand. Normally a new notice arrives within about 1 to 2 minutes.
- If a page changes its layout and many links look new at once, you get a single "layout changed" message instead of a flood.
- If a site cannot be reached for about 4 hours, you get one warning.
- GitHub can pause only the 5 minute backup schedule after 60 days without commits; the self-queued chain is not affected. If the dashboard says the checker stopped, press Run workflow once.
- It reads links only. A notice that is changed inside an existing PDF or a page text without a new link is not detected.

## Tests

```bash
python -m unittest test_watch -v      # checker
cd web && npm install && npm test      # bot + dashboard logic
```
