import type { Metadata, Viewport } from "next";
import "./globals.css";
import { Providers } from "./providers";

export const metadata: Metadata = {
  title: {
    default: "AGROCONNECT AI — From farm to market, without the waste",
    template: "%s · AGROCONNECT AI",
  },
  description:
    "AGROCONNECT AI connects Kwara farmers, buyers, transporters and cooperatives with market intelligence, matching and AI coordination that reduces post-harvest food loss.",
  applicationName: "AGROCONNECT AI",
  keywords: ["agriculture", "Nigeria", "Kwara", "marketplace", "food loss", "farmers", "logistics"],
};

export const viewport: Viewport = {
  width: "device-width",
  initialScale: 1,
  themeColor: "#14532d",
};

export default function RootLayout({ children }: { children: React.ReactNode }) {
  return (
    <html lang="en">
      <body className="min-h-screen bg-surface text-ink antialiased">
        <a href="#main" className="skip-link absolute left-4 top-4 z-[100] rounded-lg bg-primary px-4 py-2 font-semibold text-primary-ink">
          Skip to main content
        </a>
        <Providers>{children}</Providers>
      </body>
    </html>
  );
}
