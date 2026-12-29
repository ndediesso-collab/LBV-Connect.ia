import Link from "next/link";
import { CalendarDays, MapPin, Ticket, ArrowUpRight, ShieldCheck } from "lucide-react";
import { EventSummary, formatDate, publicApi } from "@/lib/api";

export const dynamic = "force-dynamic";

async function loadEvents(): Promise<{ events: EventSummary[]; unavailable: boolean }> {
  try {
    const payload = await publicApi<{ events: EventSummary[] }>("/public/commerce/events?limit=24");
    return { events: payload.events || [], unavailable: false };
  } catch {
    return { events: [], unavailable: true };
  }
}

export default async function HomePage() {
  const catalogue = await loadEvents();
  const events = catalogue.events;

  return (
    <main className="site-shell">
      <header className="topbar">
        <Link href="/" className="brand" aria-label="Accueil Oria Ticket">
          <span className="brand-mark"><Ticket size={20} strokeWidth={2.3} /></span>
          <span>ORIA<span className="brand-dot"> TICKET</span></span>
        </Link>
        <nav className="nav-links">
          <a href="#evenements">Événements</a>
          <a href="#fonctionnement">Comment ça marche</a>
        </nav>
        <a className="topbar-cta" href="#evenements">Trouver un billet <ArrowUpRight size={16} /></a>
      </header>

      <section className="hero">
        <div className="hero-copy">
          <p className="eyebrow"><span className="eyebrow-line" /> Vivez les événements autrement</p>
          <h1>Le prochain souvenir commence <em>ici.</em></h1>
          <p className="hero-description">
            Concerts, soirées, spectacles et expériences. Découvrez les événements à venir
            et réservez vos places en quelques étapes.
          </p>
          <div className="hero-actions">
            <a className="button button-dark" href="#evenements">Explorer les événements <ArrowUpRight size={17} /></a>
            <span className="secure-note"><ShieldCheck size={16} /> Réservation en ligne</span>
          </div>
        </div>
        <div className="hero-art" aria-hidden="true">
          <div className="hero-art-glow" />
          <div className="hero-ticket">
            <div className="ticket-topline"><span>ADMISSION</span><span>GABON · LIVE</span></div>
            <div className="ticket-graphic"><Ticket size={72} strokeWidth={1.15} /></div>
            <div className="ticket-caption">
              <strong>MAKE IT<br />A MOMENT.</strong>
              <span>YOUR NIGHT. YOUR PEOPLE.</span>
            </div>
            <div className="ticket-perforation" />
            <div className="ticket-bottom"><span>PASS N° 000001</span><span>•••• •••• ••••</span></div>
          </div>
          <div className="floating-label"><span className="pulse-dot" /> Les bons moments se partagent</div>
        </div>
        <div className="hero-foot"><span>01 — 03</span><span>SCROLL TO DISCOVER</span><span>LIBREVILLE · GABON</span></div>
      </section>

      <section className="events-section" id="evenements">
        <div className="section-heading">
          <div>
            <p className="eyebrow"><span className="eyebrow-line" /> À ne pas manquer</p>
            <h2>Les prochains <em>rendez-vous.</em></h2>
          </div>
          <span className="event-count">{String(events.length).padStart(2, "0")} ÉVÉNEMENT(S)</span>
        </div>

        {events.length > 0 ? (
          <div className="event-grid">
            {events.map((event, index) => (
              <article className="event-card" key={event.id}>
                <Link href={"/e/" + event.slug} className="event-image-link">
                  {event.banner_url ? (
                    <img src={event.banner_url} alt={"Affiche de " + event.title} className="event-image" />
                  ) : (
                    <div className="event-image event-image-placeholder">
                      <span className="placeholder-number">{String(index + 1).padStart(2, "0")}</span>
                      <Ticket size={58} strokeWidth={1} />
                      <span>À DÉCOUVRIR</span>
                    </div>
                  )}
                  <span className="event-image-arrow"><ArrowUpRight size={18} /></span>
                </Link>
                <div className="event-card-body">
                  <div className="event-date"><CalendarDays size={14} /> {formatDate(event.starts_at, false)}</div>
                  <h3>{event.title}</h3>
                  <p className="event-venue"><MapPin size={14} /> {event.venue}</p>
                  {event.description && <p className="event-description">{event.description}</p>}
                  <Link href={"/e/" + event.slug} className="event-card-link">Voir les billets <ArrowUpRight size={16} /></Link>
                </div>
              </article>
            ))}
          </div>
        ) : (
          <div className="empty-state">
            <span className="empty-icon"><CalendarDays size={24} /></span>
            <h3>{catalogue.unavailable ? "Le catalogue est momentanément indisponible." : "Les prochains événements arrivent."}</h3>
            <p>{catalogue.unavailable
              ? "Le service de billetterie rencontre un problème temporaire. Réessayez dans quelques instants."
              : "Les événements publiés apparaîtront ici. Revenez bientôt pour découvrir les prochaines sorties."}</p>
          </div>
        )}
      </section>

      <section className="steps-section" id="fonctionnement">
        <div className="steps-intro">
          <p className="eyebrow"><span className="eyebrow-line" /> Simple comme bonjour</p>
          <h2>Votre place.<br /><em>En trois étapes.</em></h2>
        </div>
        <div className="steps-list">
          <div className="step"><span>01</span><div><h3>Choisissez votre événement</h3><p>Parcourez les événements et sélectionnez la catégorie de billet qui vous convient.</p></div></div>
          <div className="step"><span>02</span><div><h3>Réservez vos places</h3><p>Renseignez vos coordonnées et suivez les instructions de paiement affichées.</p></div></div>
          <div className="step"><span>03</span><div><h3>Recevez votre billet</h3><p>Retrouvez votre billet numérique et son QR code après confirmation du paiement.</p></div></div>
        </div>
      </section>

      <footer className="footer">
        <Link href="/" className="brand"><span className="brand-mark"><Ticket size={18} /></span><span>ORIA<span className="brand-dot"> TICKET</span></span></Link>
        <p>Les événements commencent ici.</p>
        <span>© {new Date().getFullYear()} · GABON</span>
      </footer>
    </main>
  );
}