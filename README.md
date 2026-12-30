# notice-watch

Watches web pages and sends a **Telegram message** when a new notice or circular link appears.
Made to catch athlete registration notices (Bihar sports and the Athletics Federation of India), but it works for any page.

It runs free on GitHub Actions. Each run stays alive about 5.5 minutes (it answers Telegram messages within seconds and checks the pages every minute) and queues the next run itself, so there is almost no gap. The 5 minute schedule is only a backup, because GitHub often starts scheduled runs late or not at all. No server, standard library Python only.

## For the person who wants the alerts

1. Open Telegram and find the bot **@watchmbot**.
2. Send `/start`.
3. The bot replies "You are subscribed" within seconds (in rare cases up to about 5 minutes, if GitHub starts the next run late). After that every new notice arrives as a message.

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

1. Create the bot with @BotFather and copy its token.
2. In this repo: Settings, Secrets and variables, Actions, New repository secret. Add two secrets:
   - `TELEGRAM_BOT_TOKEN`: the token. Never put the token in a file.
   - `STATE_KEY`: any long random text (for example 30 random letters and numbers). The saved data (subscribers and the pages people added) is committed to this public repo **encrypted** with this key, so nobody can read it. Keep a copy of the key: if it is lost or changed, delete `state/state.enc` and everybody has to press Start again.
3. Actions tab, **Watch notices**, Run workflow once. After that each run starts the next one.

## Notes

- Between two runs there is a gap of roughly 20 to 40 seconds (Telegram keeps waiting messages, so nothing is lost). If the chain ever breaks, the 5 minute schedule starts it again, but GitHub may start that late. Open the Actions tab and press Run workflow to start it by hand. Normally a new notice arrives within about 1 to 2 minutes.
- If a page changes its layout and many links look new at once, you get a single "layout changed" message instead of a flood.
- If a site cannot be reached for about 4 hours, you get one warning.
- A small commit is made once a day so GitHub does not pause the schedule for inactivity.
- It reads links only. A notice that is changed inside an existing PDF or a page text without a new link is not detected.

## Tests

```bash
python -m unittest test_watch -v
```
