import type { Metadata } from "next";
import type { ReactNode } from "react";
import "./globals.css";
import BackToTop from "@/components/back-to-top";

export const metadata: Metadata = {
  title: {
    default: "ORIA TICKET | Découvrez les événements",
    template: "%s | ORIA TICKET"
  },
  description: "Découvrez les événements et réservez vos billets en ligne au Gabon.",
  applicationName: "ORIA TICKET",
  metadataBase: new URL(process.env.NEXT_PUBLIC_SITE_URL || "https://oria-ticket.vercel.app")
};

export default function RootLayout({ children }: { children: ReactNode }) {
  return (
    <html lang="fr">
      <body>
        {children}
        <BackToTop />
      </body>
    </html>
  );
}