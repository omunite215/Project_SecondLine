import "@fontsource-variable/public-sans";
import "./globals.css";
import type { Metadata } from "next";
import { Rail } from "@/components/Rail";
import { session } from "@/lib/session";

export const metadata: Metadata = { title: "Second-Line review console", description: "Checker inbox and run trace (synthetic data)" };

export default async function RootLayout({ children }: { children: React.ReactNode }) {
  const s = await session();
  return (
    <html lang="en">
      <body>
        <a className="skip" href="#main">Skip to content</a>
        <Rail who={s ? { userId: s.userId, role: s.role } : null} />
        <main id="main" tabIndex={-1}>{children}</main>
      </body>
    </html>
  );
}
