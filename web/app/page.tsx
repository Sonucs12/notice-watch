import { BOT_URL, BOT_USERNAME, SITE_DESCRIPTION, SITE_NAME, SITE_URL } from "../lib/site.ts";

const features = [
  ["Checked every minute", "Every page is read once a minute. A new notice usually reaches you within one to two minutes of being published."],
  ["Your own pages", "Add up to 5 pages of your own: a district association, a college, an exam board. Send the link, nothing else."],
  ["Private by design", "Pages you add are visible only to you. Other people never see your list, and the bot works only in private chat."],
  ["Works on modern sites", "Pages that build their list with JavaScript are opened in a real browser, so they are not missed."],
  ["Only what is new", "Old notices are never repeated. If a site redesigns and everything looks new, you get one short message, not a flood."],
  ["Tidy chat", "Say hi for the menu, send /clean to wipe the chat. Replies and commands remove themselves after 10 minutes. Alerts stay."],
];
const steps = [
  ["Press Start", "Open the bot and press Start. Replies are instant."],
  ["Pick your pages", "Use the common Bihar and AFI pages, or tap Add a site and send a link."],
  ["Wait for the message", "You hear from the bot only when something new is published."],
];
const commands: [string, string][] = [
  ["/start", "Turn alerts on and open the menu"], ["/menu", "Open the buttons"], ["/watch <link>", "Add a page of your own"], ["/sites", "Your pages and the common pages"],
  ["/unwatch 1", "Remove your page number 1"], ["/status", "Is the bot running, when it last checked"], ["/clean", "Delete the chat messages, keep alerts"], ["/stop", "Stop all alerts"],
];
const watched = ["Bihar State Sports Authority", "Bihar Sports Department notices", "Bihar Olympic Association", "Athletics Federation of India", "AFI new circulars (PDF)"];
const faq: [string, string][] = [
  ["Is it free?", "Yes. There is nothing to pay and no sign-up besides pressing Start in Telegram."],
  ["Can anyone see the pages I add?", "No. A page you add is saved under your Telegram chat only. Alerts for it are sent only to you, under the name you gave it."],
  ["Why did I not get a message?", "The bot messages you only when a new link appears. If a site is blocked or down, the admin sees it at once and you get a warning after several hours."],
  ["How do I stop?", "Send /stop, or open the menu and tap Stop alerts. You can also stop a single page and keep the rest."],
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
          <h1>New sports notices, in your Telegram within minutes.</h1>
          <p className="lead">Notice Watch reads the Bihar sports pages and the Athletics Federation of India website every minute and messages you the moment a new notice, circular or registration link appears. Add your own pages too.</p>
          <div className="cta">
            <a className="btn primary" href={BOT_URL} target="_blank" rel="noopener noreferrer">Open @{BOT_USERNAME} in Telegram</a>
            <a className="btn" href="#how">How it works</a>
          </div>
        </div>
        <div className="tg" aria-label="Example of an alert in Telegram">
          <div className="hd"><img src="/icon.png" alt="" /><div><b>Notice Watch</b><span>bot</span></div></div>
          <div className="body">
            <div className="msg me">/start</div>
            <div className="msg"><b>You are subscribed.</b>I message you only when something new is published.</div>
            <div className="msg"><b>Athletics Federation of India</b><br />New notice published<br />
              <span className="l">AFI circular: Inter-University Championships 2026-27</span><br /><span className="mute">Found on page: indianathletics.in</span></div>
          </div>
        </div>
      </section>

      <section className="sec"><h2>What it does</h2>
        <div className="grid3">{features.map(([t, d], i) => (<div className="feat" key={t}><span className="no">{String(i + 1).padStart(2, "0")}</span><h3>{t}</h3><p>{d}</p></div>))}</div>
      </section>

      <section className="sec" id="how"><h2>How it works</h2>
        <div className="steps">{steps.map(([t, d], i) => (<div className="feat" key={t}><span className="no">Step {i + 1}</span><h3>{t}</h3><p>{d}</p></div>))}</div>
      </section>

      <section className="sec"><h2>Pages watched for everyone</h2>
        <div className="tags">{watched.map((w) => <span className="tag" key={w} style={{ fontFamily: "inherit", fontSize: 13, padding: "5px 11px" }}>{w}</span>)}</div>
      </section>

      <section className="sec"><h2>Commands</h2>
        <div className="panel xscroll"><table className="cmds" style={{ minWidth: 0 }}><tbody>{commands.map(([c, d]) => (<tr key={c}><td>{c}</td><td className="mute">{d}</td></tr>))}</tbody></table></div>
      </section>

      <section className="sec"><h2>Questions</h2>
        <div className="faq">{faq.map(([q, a]) => (<details key={q}><summary>{q}</summary><p>{a}</p></details>))}</div>
      </section>

      <footer className="foot"><span>Notice Watch</span><a href={BOT_URL} target="_blank" rel="noopener noreferrer">@{BOT_USERNAME}</a><span>Reads public pages only. Not affiliated with the sites it watches.</span></footer>
    </div>
  );
}
