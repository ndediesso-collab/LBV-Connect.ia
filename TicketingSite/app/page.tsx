import Link from "next/link";
import {
  ArrowRight,
  ArrowUpRight,
  CalendarDays,
  CheckCircle2,
  MapPin,
  QrCode,
  ShieldCheck,
  Ticket,
  Users,
  Wallet
} from "lucide-react";
import type { EventSummary } from "@/lib/api";
import { formatDate, publicApi } from "@/lib/api";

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
        <nav className="nav-links" aria-label="Navigation principale">
          <a href="#evenements">Événements</a>
          <a href="#organisateurs">Organisateurs</a>
          <a href="#fonctionnement">Comment ça marche</a>
        </nav>
        <Link className="topbar-cta" href="/organiser/connexion">
          Espace organisateur <ArrowUpRight size={16} />
        </Link>
      </header>

      <section className="hero">
        <div className="hero-copy">
          <p className="eyebrow"><span className="eyebrow-line" /> La billetterie des événements au Gabon</p>
          <h1>Les bons moments commencent <em>ici.</em></h1>
          <p className="hero-description">
            Découvrez les événements près de chez vous, réservez vos places et gardez vos billets
            numériques à portée de main. Vous organisez une sortie ? Gérez vos ventes au même endroit.
          </p>
          <div className="hero-actions">
            <a className="button button-dark" href="#evenements">
              Découvrir les événements <ArrowRight size={17} />
            </a>
            <Link className="button button-light" href="/organiser/inscription">
              Créer un événement <ArrowUpRight size={16} />
            </Link>
          </div>
          <div className="hero-reassurance">
            <span><ShieldCheck size={15} /> Réservation simple</span>
            <span><QrCode size={15} /> Billet avec QR code</span>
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
            <div className="ticket-bottom"><span>ORIA TICKET</span><span>PASS N° 000001</span></div>
          </div>
          <div className="floating-label"><span className="pulse-dot" /> Les bons moments se partagent</div>
        </div>
        <div className="hero-foot"><span>01 — 03</span><span>SCROLL TO DISCOVER</span><span>LIBREVILLE · GABON</span></div>
      </section>

      <section className="home-proof" aria-label="Les services Oria Ticket">
        <div><Ticket size={20} /><span><strong>Billetterie en ligne</strong><small>Réservation en quelques étapes</small></span></div>
        <div><QrCode size={20} /><span><strong>Billets numériques</strong><small>Un QR code unique par billet</small></span></div>
        <div><Wallet size={20} /><span><strong>Espace organisateur</strong><small>Ventes et suivi centralisés</small></span></div>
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
            <h3>{catalogue.unavailable ? "Le catalogue est momentanément indisponible." : "Les prochains événements se préparent."}</h3>
            <p>
              {catalogue.unavailable
                ? "Nous rencontrons un problème de synchronisation avec le service de billetterie. Le catalogue sera de nouveau disponible dès que la connexion sera rétablie."
                : "Aucun événement à venir n'est publié pour le moment. Revenez bientôt découvrir les prochaines sorties."}
            </p>
            <Link className="button button-dark empty-state-cta" href="/organiser/inscription">
              Vous organisez un événement ? Publiez-le <ArrowUpRight size={16} />
            </Link>
          </div>
        )}
      </section>

      <section className="home-organizer" id="organisateurs">
        <div className="home-organizer-copy">
          <p className="home-organizer-eyebrow"><span className="eyebrow-line" /> Pour les organisateurs</p>
          <h2>Votre événement mérite une organisation <em>sans prise de tête.</em></h2>
          <p>
            Créez votre page de réservation, définissez vos catégories de billets et suivez les ventes.
            Le jour J, contrôlez les entrées directement avec les QR codes.
          </p>
          <div className="home-organizer-actions">
            <Link href="/organiser/inscription" className="button button-paper">
              Créer mon espace organisateur <ArrowUpRight size={16} />
            </Link>
            <Link href="/organiser/connexion" className="home-organizer-login">Déjà inscrit ? Se connecter</Link>
          </div>
        </div>
        <div className="home-organizer-grid">
          <div className="home-organizer-card">
            <CalendarDays size={22} />
            <strong>Publiez</strong>
            <span>Présentez votre événement et vos différentes catégories de billets.</span>
          </div>
          <div className="home-organizer-card">
            <Wallet size={22} />
            <strong>Suivez</strong>
            <span>Consultez vos commandes, vos ventes et votre solde organisateur.</span>
          </div>
          <div className="home-organizer-card">
            <QrCode size={22} />
            <strong>Contrôlez</strong>
            <span>Scannez les billets et vérifiez les entrées à votre événement.</span>
          </div>
        </div>
      </section>

      <section className="steps-section" id="fonctionnement">
        <div className="steps-intro">
          <p className="eyebrow"><span className="eyebrow-line" /> Côté participants</p>
          <h2>Votre place.<br /><em>En trois étapes.</em></h2>
          <p className="steps-intro-description">
            Pas besoin de créer un compte pour réserver un billet. Choisissez, renseignez vos coordonnées
            et retrouvez votre réservation.
          </p>
          <a className="steps-text-link" href="#evenements">Voir les événements <ArrowRight size={15} /></a>
        </div>
        <div className="steps-list">
          <div className="step"><span>01</span><div><h3>Choisissez votre événement</h3><p>Parcourez les événements publiés et sélectionnez la catégorie de billet qui vous convient.</p></div></div>
          <div className="step"><span>02</span><div><h3>Réservez vos places</h3><p>Renseignez les coordonnées demandées et suivez les instructions de paiement de l'organisateur.</p></div></div>
          <div className="step"><span>03</span><div><h3>Présentez votre billet</h3><p>Après confirmation du paiement, présentez votre billet numérique et son QR code à l'entrée.</p></div></div>
        </div>
      </section>

      <section className="home-last-cta">
        <div>
          <p className="eyebrow"><span className="eyebrow-line" /> Prêt à commencer ?</p>
          <h2>Le prochain événement, c'est peut-être <em>le vôtre.</em></h2>
        </div>
        <Link className="button button-dark" href="/organiser/inscription">
          Rejoindre ORIA TICKET <ArrowUpRight size={16} />
        </Link>
      </section>

      <footer className="footer">
        <Link href="/" className="brand"><span className="brand-mark"><Ticket size={18} /></span><span>ORIA<span className="brand-dot"> TICKET</span></span></Link>
        <p>Les événements commencent ici.</p>
        <div className="home-footer-links">
          <Link href="/organiser/connexion">Espace organisateur</Link>
          <Link href="/organiser/inscription">Créer un compte</Link>
        </div>
        <span>© {new Date().getFullYear()} · GABON</span>
      </footer>
    </main>
  );
}
