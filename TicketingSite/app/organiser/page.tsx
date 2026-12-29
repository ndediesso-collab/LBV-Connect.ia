"use client";

import Link from "next/link";
import { useCallback, useEffect, useMemo, useState } from "react";
import type { FormEvent } from "react";
import { useRouter } from "next/navigation";
import { CalendarDays, LoaderCircle, LogOut, MapPin, Plus, Ticket, Users, Wallet } from "lucide-react";
import { organiserApi } from "@/lib/organiser-api";
import { createClient } from "@/lib/supabase";

type Business = { id: string; name: string; currency: string };
type EventItem = {
  id: string;
  slug: string;
  title: string;
  venue: string;
  starts_at: string;
  status: "draft" | "published" | "cancelled" | "completed";
  tickets_sold?: number;
  paid_orders?: number;
};

const statusLabel: Record<EventItem["status"], string> = {
  draft: "Brouillon",
  published: "Publié",
  cancelled: "Annulé",
  completed: "Terminé"
};

function dateLabel(value: string) {
  const date = new Date(value);
  return Number.isNaN(date.getTime())
    ? value
    : new Intl.DateTimeFormat("fr-GA", { dateStyle: "medium", timeStyle: "short" }).format(date);
}

export default function OrganiserDashboardPage() {
  const router = useRouter();
  const supabase = useMemo(() => createClient(), []);
  const [email, setEmail] = useState("");
  const [businesses, setBusinesses] = useState<Business[]>([]);
  const [businessId, setBusinessId] = useState("");
  const [events, setEvents] = useState<EventItem[]>([]);
  const [loading, setLoading] = useState(true);
  const [saving, setSaving] = useState(false);
  const [showEventForm, setShowEventForm] = useState(false);
  const [businessName, setBusinessName] = useState("");
  const [showBusinessForm, setShowBusinessForm] = useState(false);
  const [error, setError] = useState("");
  const [notice, setNotice] = useState("");
  const [eventForm, setEventForm] = useState({
    title: "",
    description: "",
    venue: "",
    starts_at: "",
    ends_at: "",
    sales_open_at: "",
    sales_close_at: "",
    airtel_money_number: "",
    moov_money_number: "",
    payment_instructions: "Après votre transfert Airtel Money ou Moov Money, la commande sera confirmée après vérification du paiement."
  });

  const loadEvents = useCallback(async (id: string) => {
    if (!id) {
      setEvents([]);
      return;
    }
    const payload = await organiserApi<{ events: EventItem[] }>("/commerce/businesses/" + id + "/events");
    setEvents(Array.isArray(payload.events) ? payload.events : []);
  }, []);

  const loadBusinesses = useCallback(async () => {
    const payload = await organiserApi<{ businesses: Business[] }>("/commerce/businesses");
    const rows = Array.isArray(payload.businesses) ? payload.businesses : [];
    setBusinesses(rows);
    setBusinessId((current) => rows.some((item) => item.id === current) ? current : (rows[0]?.id || ""));
    setShowBusinessForm(rows.length === 0);
    return rows;
  }, []);

  useEffect(() => {
    let active = true;
    async function boot() {
      try {
        const { data: { session } } = await supabase.auth.getSession();
        if (!session) {
          router.replace("/organiser/connexion");
          return;
        }
        if (active) setEmail(session.user.email || "");
        await loadBusinesses();
      } catch (err) {
        if (active) setError(err instanceof Error ? err.message : "Impossible de charger votre espace organisateur.");
      } finally {
        if (active) setLoading(false);
      }
    }
    void boot();
    return () => { active = false; };
  }, [loadBusinesses, router, supabase]);

  useEffect(() => {
    if (!businessId) return;
    let active = true;
    void loadEvents(businessId).catch((err) => {
      if (active) setError(err instanceof Error ? err.message : "Impossible de charger les événements.");
    });
    return () => { active = false; };
  }, [businessId, loadEvents]);

  async function signOut() {
    await supabase.auth.signOut();
    router.replace("/organiser/connexion");
  }

  async function createBusiness(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    setSaving(true);
    setError("");
    setNotice("");
    try {
      await organiserApi("/commerce/businesses", {
        method: "POST",
        body: JSON.stringify({
          name: businessName.trim(),
          business_type: "event_management",
          country_code: "GA",
          currency: "XAF",
          timezone: "Africa/Libreville"
        })
      });
      setBusinessName("");
      await loadBusinesses();
      setNotice("Votre espace organisateur est prêt.");
    } catch (err) {
      setError(err instanceof Error ? err.message : "Impossible de créer votre espace.");
    } finally {
      setSaving(false);
    }
  }

  async function createEvent(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    if (!businessId) return;
    if (!eventForm.airtel_money_number.trim() && !eventForm.moov_money_number.trim()) {
      setError("Renseignez au moins un numéro Airtel Money ou Moov Money pour recevoir les paiements dans le parcours actuel.");
      return;
    }
    setSaving(true);
    setError("");
    setNotice("");
    const toIso = (value: string) => value ? new Date(value).toISOString() : null;
    try {
      const payload = await organiserApi<{ event: EventItem }>("/commerce/businesses/" + businessId + "/events", {
        method: "POST",
        body: JSON.stringify({
          title: eventForm.title.trim(),
          description: eventForm.description.trim() || null,
          venue: eventForm.venue.trim(),
          starts_at: toIso(eventForm.starts_at),
          ends_at: toIso(eventForm.ends_at),
          sales_open_at: toIso(eventForm.sales_open_at),
          sales_close_at: toIso(eventForm.sales_close_at),
          airtel_money_number: eventForm.airtel_money_number.trim() || null,
          moov_money_number: eventForm.moov_money_number.trim() || null,
          payment_instructions: eventForm.payment_instructions.trim() || null,
          marketplace_mode: true
        })
      });
      router.push("/organiser/evenement/" + payload.event.id);
    } catch (err) {
      setError(err instanceof Error ? err.message : "Impossible de créer l'événement.");
    } finally {
      setSaving(false);
    }
  }

  if (loading) {
    return <main className="portal-loading"><LoaderCircle className="spin" size={25} /><span>Chargement de votre espace…</span></main>;
  }

  return (
    <main className="portal-shell">
      <header className="portal-header">
        <Link href="/" className="brand"><span className="brand-mark"><Ticket size={19} /></span><span>ORIA<span className="brand-dot"> TICKET</span></span></Link>
        <div className="portal-user">
          <span>{email}</span>
          <button type="button" className="icon-button" onClick={signOut} aria-label="Se déconnecter"><LogOut size={17} /></button>
        </div>
      </header>

      <div className="portal-content">
        <div className="portal-heading">
          <div>
            <p className="eyebrow"><span className="eyebrow-line" /> Votre espace organisateur</p>
            <h1>Vos événements.</h1>
            <p>Créez vos événements, configurez vos billets et suivez vos ventes depuis un seul espace.</p>
          </div>
          {businesses.length > 0 && (
            <div className="portal-heading-actions">
              <Link href={"/organiser/solde/" + businessId} className="button button-light"><Wallet size={17} /> Mon solde</Link>
              <button type="button" className="button button-dark" onClick={() => { setShowEventForm(true); setError(""); }}><Plus size={17} /> Créer un événement</button>
            </div>
          )}
        </div>

        {error && <div className="feedback error" role="alert">{error}</div>}
        {notice && <div className="feedback success" role="status">{notice}</div>}

        {showBusinessForm && (
          <section className="portal-panel onboarding-panel">
            <span className="auth-icon"><Users size={21} /></span>
            <h2>Commençons par votre structure.</h2>
            <p>Indiquez le nom de votre organisation ou de votre activité événementielle.</p>
            <form onSubmit={createBusiness} className="inline-create-form">
              <input required maxLength={140} value={businessName} onChange={(event) => setBusinessName(event.target.value)} placeholder="Ex. OUT OF LINE EVENTS" />
              <button type="submit" className="button button-dark" disabled={saving || !businessName.trim()}>{saving ? <LoaderCircle className="spin" size={16} /> : <Plus size={16} />} Créer mon espace</button>
            </form>
          </section>
        )}

        {businesses.length > 1 && (
          <div className="business-switcher">
            <label htmlFor="business-select">Organisation</label>
            <select id="business-select" value={businessId} onChange={(event) => setBusinessId(event.target.value)}>
              {businesses.map((business) => <option key={business.id} value={business.id}>{business.name}</option>)}
            </select>
          </div>
        )}

        {businesses.length > 0 && (
          <>
            <div className="portal-stats">
              <div><span>Événements</span><strong>{events.length}</strong></div>
              <div><span>Billets vendus</span><strong>{events.reduce((sum, item) => sum + (item.tickets_sold || 0), 0)}</strong></div>
              <div><span>Commandes payées</span><strong>{events.reduce((sum, item) => sum + (item.paid_orders || 0), 0)}</strong></div>
            </div>

            <section className="portal-panel">
              <div className="panel-heading"><div><p className="eyebrow">Gestion des ventes</p><h2>Vos événements publiés et brouillons</h2></div><span className="event-count">{events.length} AU TOTAL</span></div>
              {events.length === 0 ? (
                <div className="portal-empty"><span className="empty-icon"><CalendarDays size={23} /></span><h3>Aucun événement pour le moment.</h3><p>Créez votre premier événement, ajoutez des catégories de billets puis publiez sa page de réservation.</p><button type="button" className="button button-dark" onClick={() => setShowEventForm(true)}><Plus size={16} /> Créer mon premier événement</button></div>
              ) : (
                <div className="portal-event-list">
                  {events.map((item) => (
                    <Link key={item.id} href={"/organiser/evenement/" + item.id} className="portal-event-row">
                      <span className="portal-event-icon"><Ticket size={19} /></span>
                      <span className="portal-event-main"><strong>{item.title}</strong><small><MapPin size={12} /> {item.venue} · <CalendarDays size={12} /> {dateLabel(item.starts_at)}</small></span>
                      <span className={"event-status " + item.status}>{statusLabel[item.status]}</span>
                      <span className="portal-event-count"><b>{item.tickets_sold || 0}</b><small>billets</small></span>
                    </Link>
                  ))}
                </div>
              )}
            </section>
          </>
        )}
      </div>

      {showEventForm && (
        <div className="modal-backdrop">
          <form className="portal-modal" onSubmit={createEvent}>
            <div className="panel-heading"><div><p className="eyebrow">Nouvel événement</p><h2>Les informations essentielles.</h2></div><button type="button" className="icon-button" onClick={() => setShowEventForm(false)} aria-label="Fermer">×</button></div>
            <div className="portal-form-grid">
              <label className="wide">Nom de l'événement<input required maxLength={180} value={eventForm.title} onChange={(event) => setEventForm((old) => ({ ...old, title: event.target.value }))} placeholder="Ex. Baddies After Christmas" /></label>
              <label className="wide">Description<textarea rows={3} maxLength={5000} value={eventForm.description} onChange={(event) => setEventForm((old) => ({ ...old, description: event.target.value }))} placeholder="Présentez votre événement aux participants…" /></label>
              <label className="wide">Lieu<input required maxLength={220} value={eventForm.venue} onChange={(event) => setEventForm((old) => ({ ...old, venue: event.target.value }))} placeholder="Lieu et adresse" /></label>
              <label>Date et heure<input type="datetime-local" required value={eventForm.starts_at} onChange={(event) => setEventForm((old) => ({ ...old, starts_at: event.target.value }))} /></label>
              <label>Fin (facultatif)<input type="datetime-local" value={eventForm.ends_at} onChange={(event) => setEventForm((old) => ({ ...old, ends_at: event.target.value }))} /></label>
              <label>Ouverture des ventes<input type="datetime-local" value={eventForm.sales_open_at} onChange={(event) => setEventForm((old) => ({ ...old, sales_open_at: event.target.value }))} /></label>
              <label>Clôture des ventes<input type="datetime-local" value={eventForm.sales_close_at} onChange={(event) => setEventForm((old) => ({ ...old, sales_close_at: event.target.value }))} /></label>
              <label>Numéro Airtel Money<input maxLength={24} value={eventForm.airtel_money_number} onChange={(event) => setEventForm((old) => ({ ...old, airtel_money_number: event.target.value }))} placeholder="+241…" /></label>
              <label>Numéro Moov Money<input maxLength={24} value={eventForm.moov_money_number} onChange={(event) => setEventForm((old) => ({ ...old, moov_money_number: event.target.value }))} placeholder="+241…" /></label>
              <label className="wide">Consignes de paiement<textarea rows={2} maxLength={2000} value={eventForm.payment_instructions} onChange={(event) => setEventForm((old) => ({ ...old, payment_instructions: event.target.value }))} /></label>
            </div>
            <div className="modal-actions"><button type="button" className="button button-light" onClick={() => setShowEventForm(false)}>Annuler</button><button type="submit" className="button button-dark" disabled={saving || !eventForm.title.trim() || !eventForm.venue.trim() || !eventForm.starts_at || (!eventForm.airtel_money_number.trim() && !eventForm.moov_money_number.trim())}>{saving ? <LoaderCircle className="spin" size={16} /> : <Plus size={16} />} Créer l'événement</button></div>
          </form>
        </div>
      )}
    </main>
  );
}