/**
 * layout.tsx - the page frame shared by every screen: dark theme, top bar with the tabs that exist so far.
 * Why: one place for fonts, the colour theme, and the app header, so each page only renders its own content.
 */
import type { Metadata, Viewport } from "next";
import { Inter } from "next/font/google";
import "./globals.css";
import { AppHeader } from "@/components/AppHeader";
import { Providers } from "./providers";

export const metadata: Metadata = { title: "StudyGraph", description: "Interview-ready study roadmaps with the exact video segments that teach each concept." };
export const viewport: Viewport = { width: "device-width", initialScale: 1, themeColor: "#121116" };

// Inter, self-hosted by Next at build time (no request to Google from the browser, so the strict CSP stays as it is).
const inter = Inter({ subsets: ["latin"], weight: ["400", "500", "600"], variable: "--font-inter", display: "swap" });

export default function RootLayout({ children }: { children: React.ReactNode }) {
  return (
    <html lang="en" className={inter.variable}>
      <body className="min-h-dvh">
        <Providers>
          <AppHeader />
          <main>{children}</main>
        </Providers>
      </body>
    </html>
  );
}
