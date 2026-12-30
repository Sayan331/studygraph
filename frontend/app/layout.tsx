import type { Metadata, Viewport } from "next";
import { Inter } from "next/font/google";
import "./globals.css";
import { AppHeader } from "@/components/AppHeader";
import { Providers } from "./providers";

export const metadata: Metadata = { title: "StudyGraph", description: "Interview-ready study roadmaps with the exact video segments that teach each concept." };
export const viewport: Viewport = { width: "device-width", initialScale: 1, themeColor: "#121116" };

// Self-host the font to avoid Google requests under the strict CSP.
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
