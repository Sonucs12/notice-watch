# notice-watch

Watches web pages and sends a **Telegram message** when a new notice or circular link appears.
Made to catch athlete registration notices (Bihar sports and the Athletics Federation of India), but it works for any page.

It runs free on GitHub Actions. A run starts every 5 minutes and stays alive for about 4.5 minutes: it answers Telegram messages within seconds and checks the pages every minute. No server, standard library Python only.

## For the person who wants the alerts

1. Open Telegram and find the bot **@watchmbot**.
2. Send `/start`.
3. The bot replies "You are subscribed" within seconds (in rare cases up to about 5 minutes, if GitHub starts the next run late). After that every new notice arrives as a message.

Commands: `/start` (get notices), `/status` (is it running, when it last checked), `/sites` (pages being watched), `/stop`, `/help`.

The bot shows an intro and a command menu before Start is pressed.

## Pages being watched

Edit `sites.json`. Each page needs an `id`, a `name` and a `url`.

```json
{"id": "bssa", "name": "Bihar State Sports Authority", "url": "https://biharsports.org/"}
```

- The first time a page is seen, its current links are remembered silently. Only links added later are sent.
- `"kind": "wp-media"` reads a WordPress uploads list (used for new circular PDFs on indianathletics.in).
- `"insecure": true` skips the certificate check for a site with a broken certificate.

## Setup (one time)

1. Create the bot with @BotFather and copy its token.
2. In this repo: Settings, Secrets and variables, Actions, New repository secret.
   Name `TELEGRAM_BOT_TOKEN`, value is the token. Never put the token in a file.
3. Actions tab, **Watch notices**, Run workflow once to test.

## Notes

- GitHub's schedule cannot go faster than every 5 minutes and can start late, so there can be short gaps with nobody listening. Normally a new notice arrives within about 1 to 2 minutes.
- If a page changes its layout and many links look new at once, you get a single "layout changed" message instead of a flood.
- If a site cannot be reached for about 4 hours, you get one warning.
- A small commit is made once a day so GitHub does not pause the schedule for inactivity.
- It reads links only. A notice that is changed inside an existing PDF or a page text without a new link is not detected.

## Tests

```bash
python -m unittest test_watch -v
```
