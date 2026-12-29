import Link from "next/link";
import { ArrowUpRight, Ticket } from "lucide-react";
import PublicEventDirectory from "@/components/public-event-directory";
import type { EventSummary } from "@/lib/api";
import { publicApi } from "@/lib/api";

export const dynamic = "force-dynamic";

async function loadEvents(): Promise<{ events: EventSummary[]; unavailable: boolean }> {
  try {
    const payload = await publicApi<{ events: EventSummary[] }>("/public/commerce/events?limit=100");
    return { events: payload.events || [], unavailable: false };
  } catch {
    return { events: [], unavailable: true };
  }
}

export default async function HomePage() {
  const catalogue = await loadEvents();

  return (
    <main className="site-shell">
      <header className="topbar directory-topbar">
        <Link href="/" className="brand" aria-label="Accueil Oria Ticket">
          <span className="brand-mark"><Ticket size={20} strokeWidth={2.3} /></span>
          <span>ORIA<span className="brand-dot"> TICKET</span></span>
        </Link>
        <nav className="nav-links" aria-label="Navigation principale">
          <Link href="/">Événements à venir</Link>
          <Link href="/archives">Événements passés</Link>
        </nav>
        <div className="topbar-actions">
          <Link className="topbar-login" href="/organiser/connexion">Se connecter</Link>
          <Link className="topbar-cta" href="/organiser/inscription">Espace organisateur <ArrowUpRight size={16} /></Link>
        </div>
      </header>

      <PublicEventDirectory events={catalogue.events} mode="upcoming" unavailable={catalogue.unavailable} />

      <section className="organizer-invite">
        <div>
          <p className="eyebrow"><span className="eyebrow-line" /> Vous organisez un événement ?</p>
          <h2>Publiez votre événement sur <em>ORIA TICKET.</em></h2>
          <p>Créez votre billetterie, gérez vos réservations, suivez vos ventes et contrôlez les entrées avec les QR codes.</p>
        </div>
        <div className="organizer-invite-actions">
          <Link href="/organiser/inscription" className="button button-paper">Créer mon événement <ArrowUpRight size={16} /></Link>
          <Link href="/organiser/connexion" className="organizer-invite-login">J'ai déjà un compte</Link>
        </div>
      </section>

      <footer className="footer directory-footer">
        <Link href="/" className="brand"><span className="brand-mark"><Ticket size={18} /></span><span>ORIA<span className="brand-dot"> TICKET</span></span></Link>
        <div className="home-footer-links">
          <Link href="/archives">Événements passés</Link>
          <Link href="/organiser/connexion">Espace organisateur</Link>
          <Link href="/organiser/inscription">Créer un compte</Link>
        </div>
        <span>© {new Date().getFullYear()} · GABON</span>
      </footer>
    </main>
  );
}
