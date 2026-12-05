"use client";

import Link from "next/link";
import { useCallback, useEffect, useMemo, useState, type FormEvent } from "react";
import { ArrowLeft, CalendarDays, LoaderCircle, MapPin, Plus, Ticket, Users } from "lucide-react";
import { useRouter } from "next/navigation";
import { createClient } from "@/lib/supabase/client";

const API_URL = (process.env.NEXT_PUBLIC_API_URL || "https://lbv-connect-api.onrender.com").replace(/\/$/, "");

type Business = { id: string; name: string; currency: string };
type EventItem = {
  id: string;
  slug: string;
  title: string;
  venue: string;
  starts_at: string;
  status: "draft" | "published" | "cancelled" | "completed";
  tickets_sold: number;
  paid_orders: number;
};

const statusLabel: Record<EventItem["status"], string> = {
  draft: "Brouillon",
  published: "Publié",
  cancelled: "Annulé",
  completed: "Terminé",
};

function dateLabel(value: string) {
  const date = new Date(value);
  return Number.isNaN(date.getTime())
    ? value
    : new Intl.DateTimeFormat("fr-GA", { dateStyle: "medium", timeStyle: "short" }).format(date);
}

export default function TicketingHomePage() {
  const router = useRouter();
  const supabase = useMemo(() => createClient(), []);
  const [businesses, setBusinesses] = useState<Business[]>([]);
  const [businessId, setBusinessId] = useState("");
  const [events, setEvents] = useState<EventItem[]>([]);
  const [loading, setLoading] = useState(true);
  const [saving, setSaving] = useState(false);
  const [showCreate, setShowCreate] = useState(false);
  const [error, setError] = useState("");
  const [notice, setNotice] = useState("");
  const [form, setForm] = useState({
    title: "",
    description: "",
    venue: "",
    starts_at: "",
    ends_at: "",
    sales_open_at: "",
    sales_close_at: "",
    airtel_money_number: "",
    moov_money_number: "",
    payment_instructions: "Après votre transfert Airtel Money ou Moov Money, indiquez la référence de transaction. Votre billet sera émis après vérification.",
  });

  const api = useCallback(async <T,>(path: string, init: RequestInit = {}): Promise<T> => {
    const { data: { session } } = await supabase.auth.getSession();
    if (!session?.access_token) throw new Error("Session ORIA expirée. Reconnecte-toi.");
    const headers = new Headers(init.headers);
    headers.set("Content-Type", "application/json");
    headers.set("Authorization", `Bearer ${session.access_token}`);
    const response = await fetch(`${API_URL}${path}`, { ...init, headers, cache: "no-store" });
    const payload = await response.json().catch(() => ({}));
    if (!response.ok) throw new Error(typeof payload.detail === "string" ? payload.detail : "Une erreur est survenue.");
    return payload as T;
  }, [supabase]);

  const loadEvents = useCallback(async (id: string) => {
    if (!id) {
      setEvents([]);
      return;
    }
    const payload = await api<{ events: EventItem[] }>(`/commerce/businesses/${id}/events`);
    setEvents(Array.isArray(payload.events) ? payload.events : []);
  }, [api]);

  useEffect(() => {
    let active = true;
    void api<{ businesses: Business[] }>("/commerce/businesses")
      .then(payload => {
        if (!active) return;
        const rows = Array.isArray(payload.businesses) ? payload.businesses : [];
        setBusinesses(rows);
        setBusinessId(rows[0]?.id || "");
        setLoading(false);
        if (!rows.length) setError("Crée d'abord une entreprise dans ORIA Commerce.");
      })
      .catch(err => {
        if (active) {
          setError(err instanceof Error ? err.message : "Impossible de charger tes entreprises.");
          setLoading(false);
        }
      });
    return () => { active = false; };
  }, [api]);

  useEffect(() => {
    if (!businessId) return;
    let active = true;
    void Promise.resolve().then(() => loadEvents(businessId)).catch(err => {
      if (active) setError(err instanceof Error ? err.message : "Impossible de charger les événements.");
    });
    return () => { active = false; };
  }, [businessId, loadEvents]);

  const setDate = (key: "starts_at" | "ends_at" | "sales_open_at" | "sales_close_at", value: string) => {
    setForm(current => ({ ...current, [key]: value }));
  };

  const dateIso = (value: string) => value ? new Date(value).toISOString() : null;

  async function createEvent(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    if (!businessId) return;
    setSaving(true);
    setError("");
    setNotice("");
    try {
      const payload = await api<{ event: EventItem }>(`/commerce/businesses/${businessId}/events`, {
        method: "POST",
        body: JSON.stringify({
          ...form,
          starts_at: dateIso(form.starts_at),
          ends_at: dateIso(form.ends_at),
          sales_open_at: dateIso(form.sales_open_at),
          sales_close_at: dateIso(form.sales_close_at),
        }),
      });
      router.push(`/commerce/billetterie/${payload.event.id}`);
    } catch (err) {
      setError(err instanceof Error ? err.message : "Impossible de créer l'événement.");
    } finally {
      setSaving(false);
    }
  }

  return (
    <main className="min-h-screen bg-background px-4 py-6 text-foreground sm:px-6 lg:px-8">
      <div className="mx-auto max-w-6xl">
        <div className="mb-6 flex flex-wrap items-center justify-between gap-3">
          <Link href="/commerce" className="inline-flex items-center gap-2 text-sm text-muted hover:text-foreground">
            <ArrowLeft size={16} /> Retour à Commerce
          </Link>
          <span className="inline-flex items-center gap-2 rounded-full border border-border px-3 py-1.5 text-xs text-muted">
            <Ticket size={14} /> ORIA Commerce · Billetterie
          </span>
        </div>

        <header className="mb-8 flex flex-col justify-between gap-4 sm:flex-row sm:items-end">
          <div>
            <p className="text-xs font-semibold uppercase tracking-[0.18em] text-muted">Ventes et contrôle d&apos;accès</p>
            <h1 className="mt-2 text-3xl font-semibold tracking-tight sm:text-4xl">Billetterie</h1>
            <p className="mt-2 max-w-2xl text-sm leading-6 text-muted">
              Crée un événement, configure tes billets et partage un lien d&apos;achat. Les commandes utilisent le même moteur avec ou sans assistant IA.
            </p>
          </div>
          <button
            type="button"
            onClick={() => { setShowCreate(true); setError(""); setNotice(""); }}
            disabled={!businessId}
            className="inline-flex items-center justify-center gap-2 rounded-xl bg-foreground px-4 py-3 text-sm font-semibold text-background disabled:opacity-40"
          >
            <Plus size={17} /> Nouvel événement
          </button>
        </header>

        {businesses.length > 1 && (
          <div className="mb-5 flex flex-wrap items-center gap-3">
            <label htmlFor="business" className="text-xs font-medium text-muted">Entreprise</label>
            <select
              id="business"
              value={businessId}
              onChange={event => setBusinessId(event.target.value)}
              className="min-w-56 rounded-xl border border-border bg-surface px-3 py-2.5 text-sm"
            >
              {businesses.map(business => <option key={business.id} value={business.id}>{business.name}</option>)}
            </select>
          </div>
        )}

        {error && <div role="alert" className="mb-4 rounded-xl border border-red-300 bg-red-50 px-4 py-3 text-sm text-red-800">{error}</div>}
        {notice && <div className="mb-4 rounded-xl border border-border bg-surface-secondary px-4 py-3 text-sm">{notice}</div>}

        {loading ? (
          <div className="flex min-h-48 items-center justify-center text-muted"><LoaderCircle className="animate-spin" size={22} /></div>
        ) : events.length === 0 ? (
          <div className="rounded-2xl border border-dashed border-border bg-surface px-6 py-16 text-center">
            <div className="mx-auto grid size-12 place-items-center rounded-2xl bg-surface-secondary"><Ticket size={22} /></div>
            <h2 className="mt-4 text-lg font-semibold">Aucun événement pour le moment</h2>
            <p className="mx-auto mt-2 max-w-md text-sm leading-6 text-muted">Crée ton premier événement, ajoute tes catégories de billets et partage ton lien de vente.</p>
            <button onClick={() => setShowCreate(true)} className="mt-5 rounded-xl bg-foreground px-4 py-2.5 text-sm font-semibold text-background">Créer mon événement</button>
          </div>
        ) : (
          <div className="grid gap-4 md:grid-cols-2">
            {events.map(item => (
              <Link
                key={item.id}
                href={`/commerce/billetterie/${item.id}`}
                className="group rounded-2xl border border-border bg-surface p-5 transition hover:border-foreground/40 hover:shadow-sm"
              >
                <div className="flex items-start justify-between gap-3">
                  <div className="min-w-0">
                    <h2 className="truncate text-lg font-semibold">{item.title}</h2>
                    <p className="mt-1 inline-flex items-center gap-1.5 text-xs text-muted"><MapPin size={13} /> {item.venue}</p>
                  </div>
                  <span className={`shrink-0 rounded-full px-2.5 py-1 text-[11px] font-medium ${item.status === "published" ? "bg-emerald-50 text-emerald-800" : "bg-surface-secondary text-muted"}`}>
                    {statusLabel[item.status]}
                  </span>
                </div>
                <div className="mt-5 flex flex-wrap items-center gap-x-5 gap-y-2 border-t border-border pt-4 text-xs text-muted">
                  <span className="inline-flex items-center gap-1.5"><CalendarDays size={14} /> {dateLabel(item.starts_at)}</span>
                  <span className="inline-flex items-center gap-1.5"><Ticket size={14} /> {item.tickets_sold || 0} billets vendus</span>
                  <span className="inline-flex items-center gap-1.5"><Users size={14} /> {item.paid_orders || 0} commandes payées</span>
                </div>
                <p className="mt-4 text-xs font-semibold text-foreground opacity-70 group-hover:opacity-100">Gérer l&apos;événement →</p>
              </Link>
            ))}
          </div>
        )}

        {showCreate && (
          <div className="fixed inset-0 z-50 flex items-start justify-center overflow-y-auto bg-black/50 p-4">
            <form onSubmit={createEvent} className="my-5 w-full max-w-2xl rounded-2xl border border-border bg-surface p-5 shadow-2xl sm:p-7">
              <div className="mb-6 flex items-start justify-between gap-3">
                <div>
                  <h2 className="text-xl font-semibold">Créer un événement</h2>
                  <p className="mt-1 text-xs text-muted">Tu pourras ajouter les catégories de billets avant publication.</p>
                </div>
                <button type="button" onClick={() => setShowCreate(false)} className="rounded-lg border border-border px-3 py-1.5 text-xs">Fermer</button>
              </div>
              <div className="grid gap-4 sm:grid-cols-2">
                <label className="grid gap-1.5 text-xs font-semibold sm:col-span-2">Nom de l&apos;événement
                  <input required maxLength={180} value={form.title} onChange={e => setForm(v => ({ ...v, title: e.target.value }))} placeholder="Ex. After School Party" className="rounded-xl border border-border bg-background px-3 py-3 text-sm font-normal" />
                </label>
                <label className="grid gap-1.5 text-xs font-semibold sm:col-span-2">Description
                  <textarea rows={3} maxLength={5000} value={form.description} onChange={e => setForm(v => ({ ...v, description: e.target.value }))} placeholder="Présente ton événement aux acheteurs…" className="rounded-xl border border-border bg-background px-3 py-3 text-sm font-normal" />
                </label>
                <label className="grid gap-1.5 text-xs font-semibold sm:col-span-2">Lieu
                  <input required maxLength={220} value={form.venue} onChange={e => setForm(v => ({ ...v, venue: e.target.value }))} placeholder="Nom du lieu et adresse" className="rounded-xl border border-border bg-background px-3 py-3 text-sm font-normal" />
                </label>
                <label className="grid gap-1.5 text-xs font-semibold">Début de l&apos;événement
                  <input required type="datetime-local" value={form.starts_at} onChange={e => setDate("starts_at", e.target.value)} className="rounded-xl border border-border bg-background px-3 py-3 text-sm font-normal" />
                </label>
                <label className="grid gap-1.5 text-xs font-semibold">Fin (facultatif)
                  <input type="datetime-local" value={form.ends_at} onChange={e => setDate("ends_at", e.target.value)} className="rounded-xl border border-border bg-background px-3 py-3 text-sm font-normal" />
                </label>
                <label className="grid gap-1.5 text-xs font-semibold">Ouverture des ventes
                  <input type="datetime-local" value={form.sales_open_at} onChange={e => setDate("sales_open_at", e.target.value)} className="rounded-xl border border-border bg-background px-3 py-3 text-sm font-normal" />
                </label>
                <label className="grid gap-1.5 text-xs font-semibold">Clôture des ventes
                  <input type="datetime-local" value={form.sales_close_at} onChange={e => setDate("sales_close_at", e.target.value)} className="rounded-xl border border-border bg-background px-3 py-3 text-sm font-normal" />
                </label>
              </div>
              <div className="my-6 border-t border-border pt-5">
                <h3 className="text-sm font-semibold">Paiement mobile money</h3>
                <p className="mt-1 text-xs leading-5 text-muted">Les acheteurs transfèrent sur ces numéros. Tu vérifies l&apos;encaissement dans ton compte Airtel Money ou Moov Money avant de valider la commande.</p>
                <div className="mt-4 grid gap-3 sm:grid-cols-2">
                  <label className="grid gap-1.5 text-xs font-semibold">Numéro Airtel Money
                    <input maxLength={24} value={form.airtel_money_number} onChange={e => setForm(v => ({ ...v, airtel_money_number: e.target.value }))} placeholder="+241…" className="rounded-xl border border-border bg-background px-3 py-3 text-sm font-normal" />
                  </label>
                  <label className="grid gap-1.5 text-xs font-semibold">Numéro Moov Money
                    <input maxLength={24} value={form.moov_money_number} onChange={e => setForm(v => ({ ...v, moov_money_number: e.target.value }))} placeholder="+241…" className="rounded-xl border border-border bg-background px-3 py-3 text-sm font-normal" />
                  </label>
                  <label className="grid gap-1.5 text-xs font-semibold sm:col-span-2">Consignes de paiement
                    <textarea rows={2} maxLength={2000} value={form.payment_instructions} onChange={e => setForm(v => ({ ...v, payment_instructions: e.target.value }))} className="rounded-xl border border-border bg-background px-3 py-3 text-sm font-normal" />
                  </label>
                </div>
              </div>
              <div className="flex justify-end gap-2">
                <button type="button" onClick={() => setShowCreate(false)} className="rounded-xl border border-border px-4 py-2.5 text-xs font-semibold">Annuler</button>
                <button disabled={saving || !form.title.trim() || !form.venue.trim() || !form.starts_at} type="submit" className="inline-flex items-center gap-2 rounded-xl bg-foreground px-4 py-2.5 text-xs font-semibold text-background disabled:opacity-50">
                  {saving ? <LoaderCircle size={14} className="animate-spin" /> : <Plus size={14} />} Créer l&apos;événement
                </button>
              </div>
            </form>
          </div>
        )}
      </div>
    </main>
  );
}
