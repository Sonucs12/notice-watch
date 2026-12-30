"use client";
import { useCallback, useEffect, useState } from "react";

type Site = { id: string; name: string; url: string; kind: string; watchers: number; status: string; http: number | null; error: string | null; last_try: number; last_ok: number | null; fails: number; links: number; ms: number; rendered?: boolean };
type Data = any;

const ago = (t: number | null | undefined, now: number) => {
  if (!t) return "never";
  const s = Math.max(0, Math.floor((now - t) / 1000));
  if (s < 60) return s + "s ago";
  if (s < 3600) return Math.floor(s / 60) + "m ago";
  if (s < 86400) return Math.floor(s / 3600) + "h ago";
  return Math.floor(s / 86400) + "d ago";
};
const clock = (t: number) => new Date(t).toLocaleTimeString("en-IN", { hour12: false, timeZone: "Asia/Kolkata" });
const day = (t: number) => (t ? new Date(t).toLocaleString("en-IN", { timeZone: "Asia/Kolkata", dateStyle: "medium", timeStyle: "short" }) : "-");

export default function Admin() {
  const [data, setData] = useState<Data>(null);
  const [auth, setAuth] = useState<"load" | "no" | "yes">("load");
  const [err, setErr] = useState("");
  const [pw, setPw] = useState("");
  const [filter, setFilter] = useState<"all" | "blocked" | "error">("all");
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
    setSetup(j.ok ? "✅ Telegram is connected to " + j.url : "❌ " + (j.error ?? JSON.stringify(j.results)));
    load();
  }

  if (auth === "load") return <main className="wrap narrow"><p className="mute">Loading…</p></main>;
  if (auth === "no")
    return (
      <main className="wrap narrow"><h1>🔐 Admin</h1>
        <form onSubmit={login}><input type="password" placeholder="Password" value={pw} onChange={(e) => setPw(e.target.value)} autoFocus />
          <button className="primary" type="submit">Log in</button></form>
        {err && <p style={{ color: "var(--bad)" }}>{err}</p>}
      </main>
    );
  if (!data) return <main className="wrap"><div className="banner bad"><span className="dot" /><b>{err || "Loading…"}</b></div></main>;

  const now: number = data.now, w = data.worker, c = data.counts, tg = data.telegram;
  const lastCheck = Number(w.last_check) || 0, since = lastCheck ? (now - lastCheck) / 60000 : 999;
  const level = since < 3 ? "ok" : since < 10 ? "warn" : "bad";
  const hookOk = tg && tg.url && !tg.last_error_message;
  const sites: Site[] = [...data.sites].sort((a, b) => rank(a.status) - rank(b.status) || a.name.localeCompare(b.name));
  const shown = sites.filter((s) => filter === "all" || (filter === "blocked" ? s.status === "blocked" : s.status === "error" || s.status === "blocked"));
  const bad = sites.filter((s) => s.status === "blocked" || s.status === "error");

  return (
    <main className="wrap">
      <div className="top"><h1>🔔 Notice Watch</h1><span className="mute">live, updates every 5 s</span><span className="sp" />
        <button onClick={doSetup}>Set up Telegram</button><button onClick={logout}>Log out</button></div>
      {setup && <div className="panel">{setup}</div>}
      {err && <div className="banner bad"><span className="dot" /><b>{err}</b></div>}

      <div className={`banner ${level}`}>
        <span className="dot" /><b>{level === "ok" ? "Everything is running" : level === "warn" ? "Page checker is slow" : "Page checker looks stopped"}</b>
        <span>Last page check: <b>{ago(lastCheck, now)}</b></span>
        <span>Last Telegram message: <b>{ago(data.webhookLast, now)}</b></span>
        <span>Webhook: <b style={{ color: hookOk ? "var(--ok)" : "var(--bad)" }}>{!tg ? "unknown" : !tg.url ? "NOT SET (press Set up Telegram)" : tg.last_error_message ? "error: " + tg.last_error_message : "connected"}</b>
          {tg?.pending_update_count ? ` · ${tg.pending_update_count} waiting` : ""}</span>
        <span>Redis: <b>{data.redisMs} ms</b></span>
      </div>

      <div className="grid">
        <Card n={c.users} l="Total users (unique)" /><Card n={c.on} l="Alerts on now" /><Card n={c.active1h} l="Active last hour" /><Card n={c.active24h} l="Active last 24 h" />
        <Card n={c.newToday} l="New today" /><Card n={`${c.alertsToday} / ${c.alertsTotal}`} l="Alerts today / total" /><Card n={c.msgsTotal} l="Messages received" />
        <Card n={`${c.common} + ${c.added}/${c.maxAdded}`} l="Pages: common + added" />
      </div>

      <div className="cols">
        <div className="panel live"><h2>LIVE NOW</h2>
          <p>Checker: <b className={w.phase === "checking" ? "pulse" : ""}>{w.phase === "checking" ? "checking pages…" : w.phase ?? "unknown"}</b>
            <span className="mute"> · last cycle {w.cycle_ms ? (Number(w.cycle_ms) / 1000).toFixed(1) + " s" : "-"} · run {w.run ?? "-"}</span></p>
          <div>{(w.checking ?? []).map((x: any) => <span key={x.id} title={x.url}>{x.url.replace(/^https?:\/\//, "")}</span>)}{!(w.checking ?? []).length && <span className="mute">nothing being read at this second</span>}</div>
        </div>
        <div className="panel"><h2>BLOCKED OR FAILING ({bad.length})</h2>
          {bad.length ? bad.map((s) => <div key={s.id} style={{ marginBottom: 6 }}><span className={`badge b-${s.status}`}>{s.status}</span> <a href={s.url} target="_blank" rel="noreferrer">{s.name}</a>
            <div className="mute">{s.http ? "HTTP " + s.http + " · " : ""}{s.error ?? ""} · {s.fails} fails · last ok {ago(s.last_ok, now)}</div></div>) : <span className="mute">None. All pages are readable. ✅</span>}
        </div>
      </div>

      <div className="panel"><h2>ALL SITES ({sites.length})</h2>
        <div className="chips">{(["all", "error", "blocked"] as const).map((f) => <span key={f} className={"chip" + (filter === f ? " on" : "")} onClick={() => setFilter(f)}>{f === "all" ? "All" : f === "error" ? "Errors + blocked" : "Blocked"}</span>)}</div>
        <table><thead><tr><th>Site</th><th>Type</th><th>Watchers</th><th>Status</th><th>HTTP</th><th>Last ok</th><th>Last try</th><th>Fails</th><th>Links</th><th>Time</th><th>Error</th></tr></thead>
          <tbody>{shown.map((s) => <tr key={s.id}>
            <td><a href={s.url} target="_blank" rel="noreferrer">{s.name}</a><div className="mute url" style={{ maxWidth: 260, overflow: "hidden", textOverflow: "ellipsis", whiteSpace: "nowrap" }}>{s.url}</div></td>
            <td>{s.kind}{s.rendered ? " · browser" : ""}</td><td>{s.watchers}</td><td><span className={`badge b-${s.status}`}>{s.status}</span></td><td>{s.http ?? "-"}</td>
            <td>{ago(s.last_ok, now)}</td><td>{ago(s.last_try, now)}</td><td>{s.fails}</td><td>{s.links}</td><td>{s.ms ? s.ms + " ms" : "-"}</td><td className="mute">{s.error ?? ""}</td></tr>)}
            {!shown.length && <tr><td colSpan={11} className="mute">Nothing here yet.</td></tr>}</tbody></table>
      </div>

      <div className="cols">
        <div className="panel"><h2>ACTIVITY (latest 50)</h2><div className="log">
          {data.log.map((e: any, i: number) => <div key={i}><span className="mute">{clock(e.t)}</span> <b>{e.src}</b> {e.type}: {e.msg}{e.chat ? <span className="mute"> (…{String(e.chat).slice(-4)})</span> : null}</div>)}
          {!data.log.length && <span className="mute">No events yet.</span>}</div></div>
        <div className="panel"><h2>USERS ({c.users})</h2><div className="log"><table><thead><tr><th>User</th><th>Alerts</th><th>Last active</th><th>Own sites</th></tr></thead><tbody>
          {data.users.map((u: any) => <tr key={u.id + u.first}><td>{u.id}</td><td>{u.on ? "on ✅" : "off"}</td><td title={day(u.last)}>{ago(u.last, now)}</td>
            <td>{u.sites.map((s: any, i: number) => <div key={i}>{s.paused ? "🔕 " : ""}<a href={s.url} target="_blank" rel="noreferrer">{s.name}</a></div>)}{!u.sites.length && <span className="mute">-</span>}</td></tr>)}</tbody></table></div></div>
      </div>
    </main>
  );
}
const rank = (s: string) => ({ blocked: 0, error: 1, pending: 2, js: 3, ok: 4 } as Record<string, number>)[s] ?? 5;
function Card({ n, l }: { n: number | string; l: string }) { return <div className="card"><div className="n">{n}</div><div className="l">{l}</div></div>; }
