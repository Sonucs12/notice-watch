import { BOT_URL, BOT_USERNAME, SITE_DESCRIPTION, SITE_NAME, SITE_URL } from "../lib/site.ts";

const features = [
  ["Any page you choose", "Send the link of any page that lists notices, news, results or updates. Up to 5 pages per person."],
  ["Checked every minute", "You usually hear about a new post within one or two minutes of it going live."],
  ["Only what is new", "Old items are never repeated. Each alert shows the new items first, then a few earlier ones for context."],
  ["Private", "The pages you add are visible only to you. The bot works only in private chat."],
  ["Works on modern sites", "Pages that build their list with JavaScript are opened in a real browser, so they are not missed."],
  ["Tidy chat", "Send /clean to wipe the chat. Replies and commands remove themselves after 10 minutes. Alerts stay."],
];
const steps = [
  ["Press Start", "Open the bot and press Start."],
  ["Add a site", "Tap Add a site and send the link of the page you want to follow."],
  ["Get notified", "When something new appears there, the bot messages you."],
];
const commands: [string, string][] = [
  ["/start", "Turn alerts on and open the menu"], ["/watch <link>", "Add a page"], ["/sites", "Your pages and the ready-made pages"], ["/unwatch 1", "Remove your page number 1"],
  ["/status", "Is the bot running, when it last checked"], ["/clean", "Delete the chat messages, keep alerts"], ["/stop", "Stop all alerts"],
];
const watched = ["Bihar State Sports Authority", "Bihar Sports Department", "Bihar Olympic Association", "AFI Circulars", "AFI new circulars (PDF)"];
const faq: [string, string][] = [
  ["Is it free?", "Yes. There is nothing to pay. You only press Start in Telegram."],
  ["Can anyone see the pages I add?", "No. A page you add is saved under your chat only, and its alerts go only to you."],
  ["Which pages work?", "Public pages that show a list of links: notice boards, news pages, result pages. A page behind a login cannot be watched."],
  ["How do I stop?", "Send /stop, or tap Stop alerts in the menu. You can also stop one page and keep the rest."],
];

export default function Home() {
  const ld = {
    "@context": "https://schema.org", "@type": "SoftwareApplication", name: SITE_NAME, applicationCategory: "UtilitiesApplication", operatingSystem: "Telegram",
    description: SITE_DESCRIPTION, url: SITE_URL, offers: { "@type": "Offer", price: "0", priceCurrency: "INR" },
  };
  return (
    <div className="wrap">
      <script type="application/ld+json" dangerouslySetInnerHTML={{ __html: JSON.stringify(ld) }} />
      <header className="nav">
        <img src="/icon.png" alt="" width={28} height={28} /><b>Notice Watch</b><span className="sp" />
        <a className="btn primary" href={BOT_URL} target="_blank" rel="noopener noreferrer">Open bot</a>
      </header>

      <section className="hero">
        <div>
          <span className="eyebrow">Telegram bot · Free</span>
          <h1>Add a site. Get notified.</h1>
          <p className="lead">Stop visiting websites again and again to check for new notices, forms or updates. Add the page once. Notice Watch checks it every minute and messages you on Telegram the moment something new appears, so you never miss one.</p>
          <div className="cta">
            <a className="btn primary" href={BOT_URL} target="_blank" rel="noopener noreferrer">Open @{BOT_USERNAME} in Telegram</a>
            <a className="btn" href="#how">How it works</a>
          </div>
        </div>
        <div className="tg" aria-label="Example of an alert in Telegram">
          <div className="hd"><img src="/icon.png" alt="" /><div><b>Notice Watch</b><span>bot</span></div></div>
          <div className="body">
            <div className="msg me">/watch https://example.edu/notices</div>
            <div className="msg"><b>Added.</b>I found 42 links. I will message you when a new one appears.</div>
            <div className="msg"><b>example.edu</b>1 new notice published<br />
              <span className="l">Exam form submission: last date extended</span><br /><span className="mute">Found on page: example.edu</span></div>
          </div>
        </div>
      </section>

      <section className="sec"><h2>What it does</h2>
        <div className="grid3">{features.map(([t, d], i) => (<div className="feat" key={t}><span className="no">{String(i + 1).padStart(2, "0")}</span><h3>{t}</h3><p>{d}</p></div>))}</div>
      </section>

      <section className="sec" id="how"><h2>How it works</h2>
        <div className="steps">{steps.map(([t, d], i) => (<div className="feat" key={t}><span className="no">Step {i + 1}</span><h3>{t}</h3><p>{d}</p></div>))}</div>
      </section>

      <section className="sec"><h2>Ready-made pages</h2>
        <div className="tags">{watched.map((w) => <span className="tag" key={w} style={{ fontFamily: "inherit", fontSize: 13, padding: "5px 11px" }}>{w}</span>)}</div>
      </section>

      <section className="sec"><h2>Commands</h2>
        <div className="panel xscroll"><table className="cmds" style={{ minWidth: 0 }}><tbody>{commands.map(([c, d]) => (<tr key={c}><td>{c}</td><td className="mute">{d}</td></tr>))}</tbody></table></div>
      </section>

      <section className="sec"><h2>Questions</h2>
        <div className="faq">{faq.map(([q, a]) => (<details key={q}><summary>{q}</summary><p>{a}</p></details>))}</div>
      </section>

      <footer className="foot"><span>Notice Watch</span><a href={BOT_URL} target="_blank" rel="noopener noreferrer">@{BOT_USERNAME}</a><span>Reads public pages only.</span></footer>
    </div>
  );
}
