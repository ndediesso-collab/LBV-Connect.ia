import type { Metadata } from "next";
import type { ReactNode } from "react";
import "./globals.css";

export const metadata: Metadata = {
  title: {
    default: "Billetterie | Découvrez les événements",
    template: "%s | Billetterie"
  },
  description: "Découvrez les événements et réservez vos billets en ligne au Gabon.",
  applicationName: "Billetterie",
  metadataBase: new URL(process.env.NEXT_PUBLIC_SITE_URL || "https://billetterie.example.com")
};

export default function RootLayout({ children }: { children: ReactNode }) {
  return (
    <html lang="fr">
      <body>{children}</body>
    </html>
  );
}