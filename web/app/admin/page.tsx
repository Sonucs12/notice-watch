"use client";
import { useCallback, useEffect, useState } from "react";

type Site = { id: string; name: string; url: string; kind: string; watchers: number; status: string; http: number | null; error: string | null; last_try: number; last_ok: number | null; fails: number; links: number; ms: number; rendered?: boolean };
type State = "ok" | "warn" | "bad";
type Check = { key: string; title: string; state: State; value: string; detail: string };

const ago = (t: number | null | undefined, now: number) => {
  if (!t) return "never";
  const s = Math.max(0, Math.floor((now - t) / 1000));
  if (s < 60) return s + "s ago";
  if (s < 3600) return Math.floor(s / 60) + "m ago";
  if (s < 86400) return Math.floor(s / 3600) + "h ago";
  return Math.floor(s / 86400) + "d ago";
};
const clock = (t: number) => new Date(t).toLocaleTimeString("en-IN", { hour12: false, timeZone: "Asia/Kolkata" });
const stamp = (t: number) => new Date(t).toLocaleString("en-IN", { timeZone: "Asia/Kolkata", dateStyle: "medium", timeStyle: "short" });
const rank = (s: string) => ({ blocked: 0, error: 1, pending: 2, js: 3, ok: 4 } as Record<string, number>)[s] ?? 5;

function buildChecks(data: any): Check[] {
  const now: number = data.now, w = data.worker, tg = data.telegram;
  const lastCheck = Number(w.last_check) || 0, mins = lastCheck ? (now - lastCheck) / 60000 : 999;
  const sites: Site[] = data.sites;
  const failing = sites.filter((s) => s.status === "blocked" || s.status === "error");
  const waiting = Number(tg?.pending_update_count) || 0;
  const hook: Check = !tg ? { key: "hook", title: "Telegram webhook", state: "warn", value: "Unknown", detail: "Could not ask Telegram" }
    : !tg.url ? { key: "hook", title: "Telegram webhook", state: "bad", value: "Not set", detail: "Press Set up Telegram" }
    : tg.last_error_message ? { key: "hook", title: "Telegram webhook", state: "bad", value: "Delivery error", detail: String(tg.last_error_message) }
    : { key: "hook", title: "Telegram webhook", state: "ok", value: "Registered", detail: "Last message " + ago(data.webhookLast, now) };
  return [
    hook,
    { key: "checker", title: "Page checker", state: mins < 3 ? "ok" : mins < 10 ? "warn" : "bad", value: mins < 3 ? "Running" : mins < 10 ? "Slow" : "Stopped",
      detail: lastCheck ? `Last check ${ago(lastCheck, now)}` + (mins >= 10 ? ". Run the workflow in GitHub Actions" : "") : "Has not run yet. Run the workflow in GitHub Actions" },
    { key: "redis", title: "Redis database", state: data.redisMs > 3000 ? "warn" : "ok", value: data.redisMs > 3000 ? "Slow" : "Connected", detail: data.redisMs + " ms" },
    { key: "sites", title: "Sites readable", state: failing.length ? "bad" : "ok", value: failing.length ? `${failing.length} failing` : "All readable",
      detail: failing.length ? failing.slice(0, 2).map((s) => s.name).join(", ") + (failing.length > 2 ? "…" : "") : `${sites.length} checked` },
    { key: "queue", title: "Waiting messages", state: waiting > 50 ? "bad" : waiting > 0 ? "warn" : "ok", value: waiting ? String(waiting) : "None", detail: waiting ? "Telegram is holding messages" : "Replies are instant" },
  ];
}

export default function Admin() {
  const [data, setData] = useState<any>(null);
  const [auth, setAuth] = useState<"load" | "no" | "yes">("load");
  const [err, setErr] = useState("");
  const [pw, setPw] = useState("");
  const [filter, setFilter] = useState<"all" | "problems">("all");
  const [setup, setSetup] = useState("");

  const load = useCallback(async () => {
    try {
      const res = await fetch("/api/admin/data", { cache: "no-store" });
      if (res.status === 401) { setAuth("no"); return; }
      const j = await res.json();
      if (j.error) { setErr("Redis problem: " + (j.detail ?? j.error)); setAuth("yes"); return; }
      setErr(""); setData(j); setAuth("yes");
    } catch { setErr("Cannot reach the dashboard server"); }
  }, []);
  useEffect(() => { load(); const t = setInterval(() => { if (document.visibilityState === "visible") load(); }, 5000); return () => clearInterval(t); }, [load]);

  async function login(e: React.FormEvent) {
    e.preventDefault();
    const res = await fetch("/api/admin/login", { method: "POST", body: JSON.stringify({ password: pw }), headers: { "Content-Type": "application/json" } });
    if (res.ok) { setPw(""); setErr(""); load(); } else setErr("Wrong password");
  }
  async function logout() { await fetch("/api/admin/logout", { method: "POST" }); setData(null); setAuth("no"); }
  async function doSetup() {
    setSetup("Working…");
    const j = await (await fetch("/api/admin/setup", { method: "POST" })).json();
    setSetup(j.ok ? "Connected to " + j.url : "Failed: " + (j.error ?? JSON.stringify(j.results)));
    load();
  }

  if (auth === "load") return <div className="login"><p className="mute">Loading…</p></div>;
  if (auth === "no")
    return (
      <div className="login">
        <div className="bar"><img src="/icon.png" alt="" /><div><div className="t">Notice Watch</div><div className="s">Admin</div></div></div>
        <form onSubmit={login}><input type="password" placeholder="Password" value={pw} onChange={(e) => setPw(e.target.value)} autoFocus autoComplete="current-password" />
          <button className="btn primary" type="submit" style={{ width: "100%", height: 42 }}>Log in</button></form>
        {err && <p style={{ color: "var(--bad)", marginTop: 10 }}>{err}</p>}
      </div>
    );
  if (!data) return <div className="wrap"><div className="status bad"><span className="ic">!</span><div><b>{err || "Loading…"}</b></div></div></div>;

  const now: number = data.now, w = data.worker, c = data.counts;
  const checks = buildChecks(data);
  const bads = checks.filter((k) => k.state === "bad"), warns = checks.filter((k) => k.state === "warn");
  const level: State = bads.length ? "bad" : warns.length ? "warn" : "ok";
  const sites: Site[] = [...data.sites].sort((a: Site, b: Site) => rank(a.status) - rank(b.status) || a.name.localeCompare(b.name));
  const problems = sites.filter((s) => s.status === "blocked" || s.status === "error");
  const shown = filter === "all" ? sites : problems;
  const checking: { id: string; url: string }[] = w.checking ?? [];

  return (
    <div className="wrap">
      <div className="bar">
        <img src="/icon.png" alt="" />
        <div><div className="t">Notice Watch</div><div className="s">Admin dashboard</div></div><span className="sp" />
        <button className="btn" onClick={doSetup}>Set up Telegram</button><button className="btn" onClick={logout}>Log out</button>
      </div>
      {setup && <div className="panel" style={{ marginBottom: 12 }}>{setup}</div>}
      {err && <div className="status bad"><span className="ic">!</span><div><b>{err}</b></div></div>}

      <div className={`status ${level}`}>
        <span className="ic">{level === "ok" ? "✓" : "!"}</span>
        <div><b>{level === "ok" ? "All checks passed" : level === "bad" ? (bads.length === 1 ? "1 check needs attention" : `${bads.length} checks need attention`) : "Running with warnings"}</b>
          <span>{level === "ok" ? "Telegram, Redis and the page checker are healthy." : [...bads, ...warns].map((k) => `${k.title}: ${k.value}`).join(" · ")}</span>
          <span style={{ display: "block", marginTop: 2 }}>Updated {clock(now)} IST · refreshes every 5 s</span></div>
      </div>

      <div className="h">Health checks</div>
      <div className="checks">{checks.map((k) => (
        <div className={`check ${k.state}`} key={k.key}><div className="k"><span>{k.title}</span><span className={`ic ${k.state}`} style={{ width: 8, height: 8, borderRadius: "50%", display: "inline-block" }} /></div>
          <div className="v">{k.value}</div><div className="d">{k.detail}</div></div>))}</div>

      <div className="h">Overview</div>
      <div className="stats">
        <Stat n={c.users} l="Users (unique)" /><Stat n={c.on} l="Alerts on" /><Stat n={c.active1h} l="Active last hour" /><Stat n={c.active24h} l="Active last 24 h" />
        <Stat n={c.newToday} l="New today" /><Stat n={`${c.alertsToday} / ${c.alertsTotal}`} l="Alerts today / total" /><Stat n={c.msgsTotal} l="Messages received" />
        <Stat n={`${c.common} + ${c.added}`} l={`Common + added (max ${c.maxAdded})`} />
      </div>

      <div className="h">Right now</div>
      <div className="cols">
        <div className="panel">
          <div style={{ display: "flex", alignItems: "center", gap: 8, marginBottom: 8 }}>
            <span className={`dot ${w.phase === "checking" ? "ok pulse" : lastCheck(w) && (now - lastCheck(w)) < 180000 ? "ok" : "bad"}`} />
            <b>{w.phase === "checking" ? "Reading pages" : w.phase === "idle" ? "Waiting for the next check" : "Checker has not reported"}</b></div>
          <div className="mute" style={{ marginBottom: 10, fontSize: 12.5 }}>Last cycle {w.cycle_ms ? (Number(w.cycle_ms) / 1000).toFixed(1) + " s" : "-"} · run <span className="mono">{w.run ?? "-"}</span></div>
          <div className="tags">{checking.map((x) => <span className="tag" key={x.id} title={x.url}>{x.url.replace(/^https?:\/\//, "")}</span>)}
            {!checking.length && <span className="mute">No page is being read at this second.</span>}</div>
        </div>
        <div className="panel">
          <div style={{ display: "flex", alignItems: "center", gap: 8, marginBottom: 8 }}>
            <span className={`dot ${problems.length ? "bad" : "ok"}`} /><b>{problems.length ? `${problems.length} site${problems.length > 1 ? "s" : ""} blocked or failing` : "No site is blocked or failing"}</b></div>
          {problems.map((s) => (<div className="row" key={s.id}><span className={`pill p-${s.status}`}>{s.status}</span>
            <div style={{ minWidth: 0 }}><a href={s.url} target="_blank" rel="noreferrer">{s.name}</a>
              <div className="mute" style={{ fontSize: 12.5 }}>{s.http && !/HTTP/.test(s.error ?? "") ? "HTTP " + s.http + ". " : ""}{s.error ?? ""} · {s.fails} fails · last ok {ago(s.last_ok, now)}</div></div></div>))}
        </div>
      </div>

      <div className="h">Sites ({sites.length})</div>
      <div className="panel">
        <div className="chips"><button className={"chip" + (filter === "all" ? " on" : "")} onClick={() => setFilter("all")}>All</button>
          <button className={"chip" + (filter === "problems" ? " on" : "")} onClick={() => setFilter("problems")}>Problems ({problems.length})</button></div>
        <div className="xscroll"><table><thead><tr><th>Site</th><th>Type</th><th>Users</th><th>Status</th><th>HTTP</th><th>Last ok</th><th>Last try</th><th>Fails</th><th>Links</th><th>Time</th></tr></thead>
          <tbody>{shown.map((s) => (<tr key={s.id}>
            <td><a href={s.url} target="_blank" rel="noreferrer">{s.name}</a><div className="mute mono" style={{ maxWidth: 280, overflow: "hidden", textOverflow: "ellipsis", whiteSpace: "nowrap" }}>{s.url}</div>
              {s.error && <div style={{ color: "var(--warn)", fontSize: 12 }}>{s.error}</div>}</td>
            <td>{s.kind}{s.rendered ? " · browser" : ""}</td><td>{s.watchers}</td><td><span className={`pill p-${s.status}`}>{s.status}</span></td><td>{s.http ?? "-"}</td>
            <td>{ago(s.last_ok, now)}</td><td>{ago(s.last_try, now)}</td><td>{s.fails}</td><td>{s.links}</td><td>{s.ms ? s.ms + " ms" : "-"}</td></tr>))}
            {!shown.length && <tr><td colSpan={10} className="mute">Nothing here yet.</td></tr>}</tbody></table></div>
      </div>

      <div className="h">Activity and users</div>
      <div className="cols">
        <div className="panel"><div className="mute" style={{ fontSize: 12, marginBottom: 6 }}>Latest 50 events</div><div className="log noscroll">
          {data.log.map((e: any, i: number) => (<div key={i}><span className="mute mono">{clock(e.t)}</span> <span className={`pill ${/down|error|blocked/.test(e.type) ? "p-bad" : /alert|joined|watching|recovered/.test(e.type) ? "p-ok" : "p-js"}`}>{e.type}</span> {e.msg}{e.chat ? <span className="mute mono"> …{String(e.chat).slice(-4)}</span> : null}</div>))}
          {!data.log.length && <span className="mute">No events yet.</span>}</div></div>
        <div className="panel"><div className="mute" style={{ fontSize: 12, marginBottom: 6 }}>{c.users} users, newest activity first</div><div className="log noscroll xscroll"><table style={{ minWidth: 0 }}><thead><tr><th>User</th><th>Alerts</th><th>Active</th><th>Own sites</th></tr></thead><tbody>
          {data.users.map((u: any) => (<tr key={u.id + u.first}><td className="mono">{u.id}</td><td>{u.on ? <span className="pill p-ok">on</span> : <span className="pill p-js">off</span>}</td><td title={stamp(u.last)}>{ago(u.last, now)}</td>
            <td>{u.sites.map((s: any, i: number) => <div key={i}>{s.paused ? "(paused) " : ""}<a href={s.url} target="_blank" rel="noreferrer">{s.name}</a></div>)}{!u.sites.length && <span className="mute">-</span>}</td></tr>))}</tbody></table></div></div>
      </div>
    </div>
  );
}
const lastCheck = (w: any) => Number(w.last_check) || 0;
function Stat({ n, l }: { n: number | string; l: string }) { return <div className="stat"><div className="n">{n}</div><div className="l">{l}</div></div>; }
