"use client";

import Link from "next/link";
import { useMemo, useState } from "react";
import { ArrowUpRight, CalendarDays, MapPin, RefreshCw, Search, Ticket } from "lucide-react";
import type { EventSummary } from "@/lib/api";
import { formatDate } from "@/lib/api";

type Props = {
  events: EventSummary[];
  mode: "upcoming" | "archive";
  unavailable?: boolean;
};

export default function PublicEventDirectory({ events, mode, unavailable = false }: Props) {
  const [query, setQuery] = useState("");
  const isArchive = mode === "archive";

  const visibleEvents = useMemo(() => {
    const normalized = query.trim().toLocaleLowerCase("fr");
    const filtered = events.filter((event) => {
      if (!normalized) return true;
      return [event.title, event.description || "", event.venue]
        .some((value) => value.toLocaleLowerCase("fr").includes(normalized));
    });

    return filtered.sort((a, b) => {
      const aTime = new Date(isArchive ? (a.ends_at || a.starts_at) : a.starts_at).getTime();
      const bTime = new Date(isArchive ? (b.ends_at || b.starts_at) : b.starts_at).getTime();
      return isArchive ? bTime - aTime : aTime - bTime;
    });
  }, [events, isArchive, query]);

  return (
    <section className="directory-section" id="evenements">
      <div className="directory-heading">
        <div>
          <p className="eyebrow"><span className="eyebrow-line" /> {isArchive ? "Les événements passés" : "L'agenda des sorties"}</p>
          <h1>{isArchive ? <>Les souvenirs <em>restent.</em></> : <>Trouvez votre prochain <em>rendez-vous.</em></>}</h1>
          <p className="directory-subtitle">
            {isArchive
              ? "Retrouvez les événements qui ont déjà eu lieu."
              : "Concerts, soirées, spectacles et expériences à venir au Gabon."}
          </p>
        </div>
        <span className="directory-count">
          {String(visibleEvents.length).padStart(2, "0")} {visibleEvents.length > 1 ? "ÉVÉNEMENTS" : "ÉVÉNEMENT"}
        </span>
      </div>

      <div className="directory-toolbar">
        <label className="directory-search">
          <Search size={19} aria-hidden="true" />
          <input
            type="search"
            value={query}
            onChange={(event) => setQuery(event.target.value)}
            placeholder="Rechercher un événement, un lieu..."
            aria-label="Rechercher un événement ou un lieu"
          />
          {query && <button type="button" onClick={() => setQuery("")} aria-label="Effacer la recherche">×</button>}
        </label>
        <div className="directory-sort">
          <CalendarDays size={16} />
          <span>{isArchive ? "Du plus récent au plus ancien" : "Du plus proche au plus lointain"}</span>
        </div>
      </div>

      {unavailable ? (
        <div className="directory-empty">
          <span className="empty-icon"><CalendarDays size={24} /></span>
          <h2>Le catalogue est momentanément indisponible.</h2>
          <p>Le service de billetterie ne répond pas correctement pour le moment. Vous pouvez réessayer dans quelques instants.</p>
          <button
            type="button"
            className="button button-light directory-reset"
            onClick={() => window.location.reload()}
          >
            <RefreshCw size={15} /> Réessayer
          </button>
        </div>
      ) : visibleEvents.length > 0 ? (
        <div className="directory-grid">
          {visibleEvents.map((event, index) => {
            const content = (
              <>
                <div className="directory-image-wrap">
                  {event.banner_url ? (
                    <img src={event.banner_url} alt={"Affiche de " + event.title} className="directory-image" />
                  ) : (
                    <div className="directory-image directory-image-placeholder">
                      <span>{String(index + 1).padStart(2, "0")}</span>
                      <Ticket size={53} strokeWidth={1.1} />
                      <small>ORIA TICKET</small>
                    </div>
                  )}
                  <span className={"directory-status" + (isArchive ? " is-archived" : "")}>
                    {isArchive ? "Terminé" : "À venir"}
                  </span>
                  {!isArchive && <span className="directory-image-arrow"><ArrowUpRight size={18} /></span>}
                </div>
                <div className="directory-card-body">
                  <p className="directory-date"><CalendarDays size={15} /> {formatDate(event.starts_at, true)}</p>
                  <h2>{event.title}</h2>
                  <p className="directory-venue"><MapPin size={15} /> {event.venue}</p>
                  {event.description && <p className="directory-description">{event.description}</p>}
                  <span className="directory-card-footer">
                    {isArchive ? "Événement terminé" : "Voir les billets"}
                    {!isArchive && <ArrowUpRight size={16} />}
                  </span>
                </div>
              </>
            );

            return isArchive ? (
              <article className="directory-card is-archive" key={event.id}>{content}</article>
            ) : (
              <Link href={"/e/" + event.slug} className="directory-card" key={event.id}>{content}</Link>
            );
          })}
        </div>
      ) : (
        <div className="directory-empty">
          <span className="empty-icon"><Search size={23} /></span>
          <h2>{query ? "Aucun résultat pour cette recherche." : isArchive ? "Aucun événement archivé pour le moment." : "Aucun événement à venir pour le moment."}</h2>
          <p>
            {query
              ? "Essayez un autre nom d'événement ou recherchez par ville et par lieu."
              : isArchive
                ? "Les événements terminés apparaîtront ici. Ils ne seront plus mélangés à l'agenda des prochaines sorties."
                : "Dès qu'un organisateur publiera un événement sur ORIA TICKET, il apparaîtra ici automatiquement."}
          </p>
          {query && <button className="button button-light directory-reset" type="button" onClick={() => setQuery("")}>Effacer la recherche</button>}
        </div>
      )}
    </section>
  );
}
