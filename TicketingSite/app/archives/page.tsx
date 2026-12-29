import Link from "next/link";
import { ArrowLeft, ArrowUpRight, Ticket } from "lucide-react";
import PublicEventDirectory from "@/components/public-event-directory";
import type { EventSummary } from "@/lib/api";
import { publicApi } from "@/lib/api";

export const dynamic = "force-dynamic";

async function loadPastEvents(): Promise<{ events: EventSummary[]; unavailable: boolean }> {
  try {
    const payload = await publicApi<{ events: EventSummary[] }>("/public/commerce/events/past?limit=100");
    return { events: payload.events || [], unavailable: false };
  } catch {
    return { events: [], unavailable: true };
  }
}

export default async function PastEventsPage() {
  const catalogue = await loadPastEvents();

  return (
    <main className="site-shell">
      <header className="topbar directory-topbar">
        <Link href="/" className="brand" aria-label="Accueil Oria Ticket">
          <span className="brand-mark"><Ticket size={20} strokeWidth={2.3} /></span>
          <span>ORIA<span className="brand-dot"> TICKET</span></span>
        </Link>
        <nav className="nav-links" aria-label="Navigation principale">
          <Link href="/">Événements à venir</Link>
          <Link href="/archives" aria-current="page">Événements passés</Link>
        </nav>
        <Link className="topbar-cta" href="/">Voir les prochains événements <ArrowUpRight size={16} /></Link>
      </header>

      <PublicEventDirectory events={catalogue.events} mode="archive" unavailable={catalogue.unavailable} />

      <div className="archive-back">
        <Link href="/" className="button button-light"><ArrowLeft size={16} /> Retour aux événements à venir</Link>
      </div>

      <footer className="footer directory-footer">
        <Link href="/" className="brand"><span className="brand-mark"><Ticket size={18} /></span><span>ORIA<span className="brand-dot"> TICKET</span></span></Link>
        <span>© {new Date().getFullYear()} · GABON</span>
      </footer>
    </main>
  );
}
