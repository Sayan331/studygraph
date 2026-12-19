/**
 * layout.tsx - the page frame shared by every screen: dark theme, top bar with the tabs that exist so far.
 * Why: one place for fonts, the colour theme, and the app header, so each page only renders its own content.
 */
import type { Metadata, Viewport } from "next";
import "./globals.css";
import { AppHeader } from "@/components/AppHeader";
import { Providers } from "./providers";

export const metadata: Metadata = { title: "StudyGraph", description: "Interview-ready study roadmaps with the exact video segments that teach each concept." };
export const viewport: Viewport = { width: "device-width", initialScale: 1, themeColor: "#0a0f1f" };

export default function RootLayout({ children }: { children: React.ReactNode }) {
  return (
    <html lang="en">
      <body className="min-h-dvh">
        <Providers>
          <AppHeader />
          <main>{children}</main>
        </Providers>
      </body>
    </html>
  );
}
