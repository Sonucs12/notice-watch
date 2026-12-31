import type { Metadata, Viewport } from "next";
import "./globals.css";
import { BOT_URL, GOOGLE_VERIFICATION, SITE_DESCRIPTION, SITE_NAME, SITE_URL } from "../lib/site.ts";

export const metadata: Metadata = {
  metadataBase: new URL(SITE_URL),
  title: { default: "Notice Watch: Telegram alerts for new sports notices", template: "%s | Notice Watch" },
  description: SITE_DESCRIPTION,
  applicationName: SITE_NAME,
  keywords: ["sports notice alerts", "Bihar sports notice", "Athletics Federation of India circular", "AFI circular", "Telegram bot", "athletics registration alert", "BSSA notice", "Khelo India notice"],
  alternates: { canonical: "/" },
  verification: { google: GOOGLE_VERIFICATION },
  robots: { index: true, follow: true },
  openGraph: { type: "website", url: SITE_URL, siteName: SITE_NAME, title: "Notice Watch: Telegram alerts for new sports notices", description: SITE_DESCRIPTION, locale: "en_IN" },
  twitter: { card: "summary", title: "Notice Watch: Telegram alerts for new sports notices", description: SITE_DESCRIPTION },
  other: { "telegram:bot": BOT_URL },
};
export const viewport: Viewport = { themeColor: "#0b0d11", width: "device-width", initialScale: 1 };

export default function Root({ children }: { children: React.ReactNode }) {
  return (<html lang="en"><body>{children}</body></html>);
}
