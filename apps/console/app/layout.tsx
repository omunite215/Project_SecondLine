import "@fontsource-variable/public-sans";
import "./globals.css";
import type { Metadata } from "next";
import { Providers } from "@/components/Providers";
import { Rail } from "@/components/Rail";
import { TourProvider } from "@/components/tour/Tour";
import { session } from "@/lib/session";

export const metadata: Metadata = { title: "Second-Line review console", description: "Checker inbox and run trace (synthetic data)" };

export default async function RootLayout({ children }: { children: React.ReactNode }) {
  const s = await session();
  return (
    <html lang="en">
      <body>
        <Providers userId={s?.userId ?? null}>
        <TourProvider>
          <a className="skip" href="#main">Skip to content</a>
          <div className="shell">
            <Rail who={s ? { userId: s.userId, role: s.role } : null} />
            <main id="main" tabIndex={-1}>{children}</main>
          </div>
        </TourProvider>
        </Providers>
      </body>
    </html>
  );
}
