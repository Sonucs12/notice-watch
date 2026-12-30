# Shared data layout (Upstash Redis, REST API). Prefix `nw:`

Two programs use it: the Next.js app in `web/` (Telegram webhook + admin dashboard, on Vercel)
and `watch.py` (page checker, GitHub Actions).

Owner rule: the web app owns users, pages, owners, my, await, rev. The checker owns seen, health, worker, common.
Both append to `log` and `stats`.

| Key | Type | Value |
|---|---|---|
| `nw:users` | HASH chat id -> JSON `{"on":bool,"first":ms,"last":ms}` | `on` = alerts on. `last` = last message from that person |
| `nw:pages` | HASH site id -> JSON `{"id","url","name","pending":bool,"added":ms}` | pages added by people (not the common ones) |
| `nw:owners:<id>` | SET of chat ids | people who watch that added page |
| `nw:my:<chat>` | HASH site id -> JSON `{"name","paused":bool,"added":ms}` | one person's pages (their own name for it) |
| `nw:await:<chat>` | STRING `"1"`, EX 600 | waiting for a link after "Add a site" |
| `nw:rev` | STRING counter | INCR on every change to users/pages/owners/my, so the checker reloads only when it changed |
| `nw:common` | STRING JSON array `[{"id","name","url","view"?}]` | common pages, written by the checker from sites.json |
| `nw:seen:<id>` | STRING JSON array of urls (max 1500) | checker only |
| `nw:health` | HASH site id -> JSON (below) | checker only |
| `nw:worker` | HASH | `last_check` ms, `started` ms, `phase` ("checking"/"idle"), `checking` JSON `[{"id","url"}]`, `cycle_ms`, `run` |
| `nw:log` | LIST (newest first, LPUSH + LTRIM 0 299) | JSON `{"t":ms,"src":"bot"/"worker","type","msg","chat"?}` |
| `nw:stats` | HASH | `alerts_total`, `alerts_<YYYY-MM-DD>`, `msgs_total`, `webhook_last` (ms) |
| `nw:imported` | STRING `"1"` | old state.enc already copied in |

Site id of an added page: `"u" + sha1(normalized_url).hexdigest()[:10]`.
Common page ids come from sites.json (`bssa`, `afi`, ...).

`nw:health` value: `{"id","name","url","kind":"common"|"user","watchers":n,
"status":"ok"|"blocked"|"error"|"pending"|"js","http":code|null,"error":str|null,
"last_try":ms,"last_ok":ms|null,"fails":n,"links":n,"ms":n,"rendered":bool}`.
`blocked` = HTTP 403, 429 or 503 (or the site refused the checker). `pending` = added, not read yet.

Alert rule: a common page goes to every user with `on`. An added page goes to its owners with `on`
whose `nw:my:<chat>` entry is not `paused`, under the name in that entry.
Limits: 5 pages per person, 40 added pages in total (HLEN nw:pages).
