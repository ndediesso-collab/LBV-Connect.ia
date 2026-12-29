"use client";

import Link from "next/link";
import { useCallback, useEffect, useMemo, useState } from "react";
import type { FormEvent } from "react";
import { useParams, useRouter } from "next/navigation";
import { ArrowLeft, Check, Copy, ExternalLink, LoaderCircle, Plus, QrCode, Ticket, Wallet, Pencil, Save, X } from "lucide-react";
import { organiserApi } from "@/lib/organiser-api";
import { createClient } from "@/lib/supabase";

type EventRecord = {
  id: string;
  slug: string;
  title: string;
  description: string | null;
  venue: string;
  starts_at: string;
  ends_at?: string | null;
  sales_open_at?: string | null;
  sales_close_at?: string | null;
  airtel_money_number?: string | null;
  moov_money_number?: string | null;
  payment_instructions?: string | null;
  status: "draft" | "published" | "cancelled" | "completed";
  currency?: string;
};
type TicketType = {
  id: string;
  name: string;
  description: string | null;
  unit_price: number;
  quantity_total: number;
  sold: number;
  is_active: boolean;
};
type EventAnalytics = {
  event_id: string;
  event_title: string;
  views: number;
  checkout_starts: number;
  paid_orders: number;
  paid_tickets: number;
  checked_in_tickets: number;
  checkout_conversion_rate: number;
  purchase_conversion_rate: number;
  checkin_rate: number;
};

type Order = {
  id: string;
  reference: string;
  buyer_name: string;
  buyer_phone: string;
  quantity: number;
  total_amount: number;
  currency: string;
  payment_method: string;
  payment_status: string;
  ticket_type_name: string;
  created_at?: string;
};

const paymentLabel: Record<string, string> = {
  pending_payment: "En attente",
  payment_submitted: "Paiement à vérifier",
  paid: "Payée",
  rejected: "Refusée",
  cancelled: "Annulée",
  expired: "Expirée",
  refunded: "Remboursée"
};

function money(value: number, currency: string) {
  return new Intl.NumberFormat("fr-GA").format(value) + " " + (currency === "XAF" ? "FCFA" : currency);
}

export default function OrganiserEventManagePage() {
  const params = useParams<{ eventId: string }>();
  const eventId = params.eventId;
  const router = useRouter();
  const supabase = useMemo(() => createClient(), []);
  const [event, setEvent] = useState<EventRecord | null>(null);
  const [types, setTypes] = useState<TicketType[]>([]);
  const [orders, setOrders] = useState<Order[]>([]);
  const [analytics, setAnalytics] = useState<EventAnalytics | null>(null);
  const [loading, setLoading] = useState(true);
  const [saving, setSaving] = useState(false);
  const [error, setError] = useState("");
  const [notice, setNotice] = useState("");
  const [copied, setCopied] = useState(false);
  const [showEventEditor, setShowEventEditor] = useState(false);
  const [editingTypeId, setEditingTypeId] = useState("");
  const [eventForm, setEventForm] = useState({
    title: "", description: "", venue: "", starts_at: "", ends_at: "",
    sales_open_at: "", sales_close_at: "", airtel_money_number: "",
    moov_money_number: "", payment_instructions: ""
  });
  const [form, setForm] = useState({
    name: "", description: "", unit_price: "5000", quantity_total: "100", is_active: true
  });
  const [paymentReference, setPaymentReference] = useState<Record<string, string>>({});

  const load = useCallback(async () => {
    const [eventPayload, typePayload, orderPayload, analyticsPayload] = await Promise.all([
      organiserApi<{ event: EventRecord }>("/commerce/events/" + eventId),
      organiserApi<{ ticket_types: TicketType[] }>("/commerce/events/" + eventId + "/ticket-types"),
      organiserApi<{ orders: Order[] }>("/commerce/events/" + eventId + "/orders"),
      organiserApi<{ analytics: EventAnalytics }>("/commerce/events/" + eventId + "/analytics").catch(() => null)
    ]);
    setEvent(eventPayload.event);
    const localInput = (value?: string | null) => {
      if (!value) return "";
      const date = new Date(value);
      if (Number.isNaN(date.getTime())) return "";
      return new Date(date.getTime() - date.getTimezoneOffset() * 60000).toISOString().slice(0, 16);
    };
    setEventForm({
      title: eventPayload.event.title || "",
      description: eventPayload.event.description || "",
      venue: eventPayload.event.venue || "",
      starts_at: localInput(eventPayload.event.starts_at),
      ends_at: localInput(eventPayload.event.ends_at),
      sales_open_at: localInput(eventPayload.event.sales_open_at),
      sales_close_at: localInput(eventPayload.event.sales_close_at),
      airtel_money_number: eventPayload.event.airtel_money_number || "",
      moov_money_number: eventPayload.event.moov_money_number || "",
      payment_instructions: eventPayload.event.payment_instructions || ""
    });
    setTypes(typePayload.ticket_types || []);
    setOrders(orderPayload.orders || []);
    setAnalytics(analyticsPayload?.analytics || null);
  }, [eventId]);

  useEffect(() => {
    let active = true;
    async function boot() {
      try {
        const { data: { session } } = await supabase.auth.getSession();
        if (!session) {
          router.replace("/organiser/connexion");
          return;
        }
        await load();
      } catch (err) {
        if (active) setError(err instanceof Error ? err.message : "Impossible de charger cet événement.");
      } finally {
        if (active) setLoading(false);
      }
    }
    void boot();
    return () => { active = false; };
  }, [load, router, supabase]);

  // Keep live sales visible to organizers while a published event page is open.
  useEffect(() => {
    if (event?.status !== "published") return;

    let active = true;
    let interval: number;

    const refreshSales = async () => {
      try {
        const [orderPayload, analyticsPayload] = await Promise.all([
          organiserApi<{ orders: Order[] }>("/commerce/events/" + eventId + "/orders"),
          organiserApi<{ analytics: EventAnalytics }>("/commerce/events/" + eventId + "/analytics").catch(() => null)
        ]);
        if (!active) return;
        setOrders(orderPayload.orders || []);
        setAnalytics(analyticsPayload?.analytics || null);
      } catch {
        // A temporary network failure must not interrupt event management.
      }
    };

    interval = window.setInterval(() => { void refreshSales(); }, 20000);
    return () => {
      active = false;
      window.clearInterval(interval);
    };
  }, [event?.status, eventId]);

  async function createType(formEvent: FormEvent<HTMLFormElement>) {
    formEvent.preventDefault();
    const unitPrice = Number(form.unit_price);
    if (!Number.isSafeInteger(unitPrice) || unitPrice < 0 || (unitPrice > 0 && unitPrice < 250)) {
      setError("Un billet payant doit coûter au moins 250 FCFA. Indiquez 0 pour un billet gratuit.");
      return;
    }
    setSaving(true);
    setError("");
    setNotice("");
    try {
      if (editingTypeId) {
        await organiserApi("/commerce/events/" + eventId + "/ticket-types/" + editingTypeId, {
          method: "PATCH",
          body: JSON.stringify({
            name: form.name.trim(),
            description: form.description.trim() || null,
            unit_price: Number(form.unit_price),
            quantity_total: Number(form.quantity_total),
            is_active: form.is_active
          })
        });
        setNotice("Catégorie de billets modifiée.");
      } else {
        await organiserApi("/commerce/events/" + eventId + "/ticket-types", {
          method: "POST",
          body: JSON.stringify({
            name: form.name.trim(),
            description: form.description.trim() || null,
            unit_price: Number(form.unit_price),
            quantity_total: Number(form.quantity_total)
          })
        });
        setNotice("Catégorie de billets ajoutée.");
      }
      setEditingTypeId("");
      setForm({ name: "", description: "", unit_price: "5000", quantity_total: "100", is_active: true });
      await load();
    } catch (err) {
      setError(err instanceof Error ? err.message : "Impossible d'enregistrer cette catégorie.");
    } finally {
      setSaving(false);
    }
  }

  async function updateEvent(formEvent: FormEvent<HTMLFormElement>) {
    formEvent.preventDefault();
    setSaving(true);
    setError("");
    setNotice("");
    const toIso = (value: string) => value ? new Date(value).toISOString() : null;
    try {
      await organiserApi("/commerce/events/" + eventId, {
        method: "PATCH",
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
          payment_instructions: eventForm.payment_instructions.trim() || null
        })
      });
      setShowEventEditor(false);
      await load();
      setNotice("Les informations de l'événement ont été mises à jour.");
    } catch (err) {
      setError(err instanceof Error ? err.message : "Impossible de modifier l'événement.");
    } finally {
      setSaving(false);
    }
  }

  async function publishEvent() {
    if (!event) return;
    setSaving(true);
    setError("");
    setNotice("");
    try {
      await organiserApi("/commerce/events/" + eventId + "/status", {
        method: "POST",
        body: JSON.stringify({ status: "published" })
      });
      await load();
      setNotice("Événement publié. Sa page de réservation est accessible au public.");
    } catch (err) {
      setError(err instanceof Error ? err.message : "Publication impossible.");
    } finally {
      setSaving(false);
    }
  }

  async function validateOrder(orderId: string) {
    setSaving(true);
    setError("");
    setNotice("");
    try {
      await organiserApi("/commerce/events/" + eventId + "/orders/" + orderId + "/validate-payment", {
        method: "POST",
        body: JSON.stringify({
          payment_reference: paymentReference[orderId]?.trim() || null
        })
      });
      await load();
      setNotice("Paiement validé. La génération et la livraison des billets ont été lancées.");
    } catch (err) {
      setError(err instanceof Error ? err.message : "Validation impossible.");
    } finally {
      setSaving(false);
    }
  }

  async function copyPublicLink() {
    if (!event || typeof window === "undefined") return;
    const url = window.location.origin + "/e/" + event.slug;
    try {
      await navigator.clipboard.writeText(url);
      setCopied(true);
      setNotice("Lien de réservation copié.");
      window.setTimeout(() => setCopied(false), 1800);
    } catch {
      setError("Impossible de copier automatiquement le lien. Copiez-le depuis la barre d'adresse.");
    }
  }

  if (loading) return <main className="portal-loading"><LoaderCircle className="spin" size={25} /><span>Chargement de l'événement…</span></main>;
  if (!event) return <main className="portal-loading"><p>{error || "Événement introuvable."}</p><Link href="/organiser" className="text-link"><ArrowLeft size={15} /> Retour à vos événements</Link></main>;

  const totalTickets = types.reduce((sum, item) => sum + item.quantity_total, 0);
  const currency = event.currency || orders[0]?.currency || "XAF";
  const paidOrders = orders.filter((item) => item.payment_status === "paid");
  const revenue = paidOrders.reduce((sum, item) => sum + item.total_amount, 0);
  const publicUrl = typeof window !== "undefined" ? window.location.origin + "/e/" + event.slug : "";

  return (
    <main className="portal-shell">
      <header className="portal-header">
        <Link href="/organiser" className="brand"><span className="brand-mark"><Ticket size={19} /></span><span>ORIA<span className="brand-dot"> TICKET</span></span></Link>
        <Link href="/organiser" className="back-link"><ArrowLeft size={15} /> Mes événements</Link>
      </header>
      <div className="portal-content">
        <div className="portal-heading">
          <div><p className="eyebrow"><span className="eyebrow-line" /> Gestion de l'événement</p><h1>{event.title}</h1><p>{event.venue} · {new Intl.DateTimeFormat("fr-GA", { dateStyle: "medium", timeStyle: "short" }).format(new Date(event.starts_at))}</p></div>
          <span className={"event-status " + event.status}>{event.status === "published" ? "Publié" : event.status === "draft" ? "Brouillon" : event.status}</span>
        </div>

        {error && <div className="feedback error" role="alert">{error}</div>}
        {notice && <div className="feedback success" role="status">{notice}</div>}

        <section className="portal-panel share-panel">
          <div><p className="eyebrow">Page publique</p><h2>Partagez votre billetterie.</h2><p>Le lien permet aux participants de consulter les billets et de réserver sans créer de compte.</p><code>{publicUrl}</code></div>
          <div className="share-actions"><button type="button" className="button button-light" onClick={copyPublicLink}>{copied ? <Check size={16} /> : <Copy size={16} />} {copied ? "Copié" : "Copier le lien"}</button><a href={"/e/" + event.slug + "/affiche"} target="_blank" rel="noreferrer" className="button button-light"><Ticket size={16} /> Créer mon affiche QR</a><a href={"/e/" + event.slug} target="_blank" rel="noreferrer" className="button button-dark"><ExternalLink size={16} /> Voir la page</a></div>
        </section>

        <div className="event-edit-actions">
          <button type="button" className="button button-light" onClick={() => setShowEventEditor((value) => !value)}>
            {showEventEditor ? <X size={16} /> : <Pencil size={16} />}
            {showEventEditor ? "Fermer la modification" : "Modifier l'événement"}
          </button>
        </div>
        {showEventEditor && (
          <section className="portal-panel event-editor-panel">
            <div className="panel-heading"><div><p className="eyebrow">Édition</p><h2>Modifier les informations.</h2></div></div>
            <form className="portal-form-grid" onSubmit={updateEvent}>
              <label className="wide">Nom de l'événement<input required maxLength={180} value={eventForm.title} onChange={(e) => setEventForm((old) => ({ ...old, title: e.target.value }))} /></label>
              <label className="wide">Description<textarea rows={3} maxLength={5000} value={eventForm.description} onChange={(e) => setEventForm((old) => ({ ...old, description: e.target.value }))} /></label>
              <label className="wide">Lieu<input required maxLength={220} value={eventForm.venue} onChange={(e) => setEventForm((old) => ({ ...old, venue: e.target.value }))} /></label>
              <label>Date et heure<input type="datetime-local" required value={eventForm.starts_at} onChange={(e) => setEventForm((old) => ({ ...old, starts_at: e.target.value }))} /></label>
              <label>Fin (facultatif)<input type="datetime-local" value={eventForm.ends_at} onChange={(e) => setEventForm((old) => ({ ...old, ends_at: e.target.value }))} /></label>
              <label>Ouverture des ventes<input type="datetime-local" value={eventForm.sales_open_at} onChange={(e) => setEventForm((old) => ({ ...old, sales_open_at: e.target.value }))} /></label>
              <label>Clôture des ventes<input type="datetime-local" value={eventForm.sales_close_at} onChange={(e) => setEventForm((old) => ({ ...old, sales_close_at: e.target.value }))} /></label>
              <label>Numéro Airtel Money<input maxLength={24} value={eventForm.airtel_money_number} onChange={(e) => setEventForm((old) => ({ ...old, airtel_money_number: e.target.value }))} placeholder="+241…" /></label>
              <label>Numéro Moov Money<input maxLength={24} value={eventForm.moov_money_number} onChange={(e) => setEventForm((old) => ({ ...old, moov_money_number: e.target.value }))} placeholder="+241…" /></label>
              <label className="wide">Consignes de paiement<textarea rows={2} maxLength={2000} value={eventForm.payment_instructions} onChange={(e) => setEventForm((old) => ({ ...old, payment_instructions: e.target.value }))} /></label>
              <div className="wide editor-actions"><button type="button" className="button button-light" onClick={() => setShowEventEditor(false)}>Annuler</button><button type="submit" className="button button-dark" disabled={saving || !eventForm.title.trim() || !eventForm.venue.trim() || !eventForm.starts_at}>{saving ? <LoaderCircle className="spin" size={16} /> : <Save size={16} />} Enregistrer</button></div>
            </form>
          </section>
        )}

        <div className="portal-stats">
          <div><span>Catégories de billets</span><strong>{types.length}</strong></div>
          <div><span>Capacité totale</span><strong>{totalTickets}</strong></div>
          <div><span>Commandes payées</span><strong>{paidOrders.length}</strong></div>
          <div><span>Recettes confirmées</span><strong>{money(revenue, orders[0]?.currency || "XAF")}</strong></div>
        </div>

        {analytics && (
          <section className="portal-panel analytics-panel">
            <div className="panel-heading">
              <div><p className="eyebrow">Performance du lien</p><h2>Audience et conversion.</h2></div>
              <span className="event-count">MESURES AUTOMATIQUES</span>
            </div>
            <div className="portal-stats analytics-stats">
              <div><span>Vues uniques</span><strong>{analytics.views}</strong></div>
              <div><span>Réservations commencées</span><strong>{analytics.checkout_starts}</strong></div>
              <div><span>Commandes payées</span><strong>{analytics.paid_orders}</strong></div>
              <div><span>Billets payés</span><strong>{analytics.paid_tickets}</strong></div>
              <div><span>Entrées validées</span><strong>{analytics.checked_in_tickets}</strong></div>
              <div><span>Conversion visite → achat</span><strong>{analytics.purchase_conversion_rate.toFixed(1)} %</strong></div>
              <div><span>Conversion visite → réservation</span><strong>{analytics.checkout_conversion_rate.toFixed(1)} %</strong></div>
              <div><span>Taux de contrôle</span><strong>{analytics.checkin_rate.toFixed(1)} %</strong></div>
            </div>
            <p className="muted-copy">Une visite est comptée une fois par navigateur et par journée UTC. Les identifiants visiteurs sont hachés côté serveur ; aucune adresse IP n'est enregistrée pour ces statistiques.</p>
          </section>
        )}

        <div className="manage-grid">
          <section className="portal-panel">
            <div className="panel-heading"><div><p className="eyebrow">Configuration</p><h2>Vos catégories de billets</h2></div></div>
            {types.length === 0 ? <p className="muted-copy">Ajoutez au moins une catégorie pour pouvoir publier la vente.</p> : (
              <div className="ticket-type-list">
                {types.map((item) => <div className="ticket-type-row" key={item.id}><span className="portal-event-icon"><Ticket size={17} /></span><span className="ticket-type-copy"><strong>{item.name}</strong><small>{item.sold} vendu(s) / {item.quantity_total} au total · {item.is_active ? "Actif" : "Désactivé"}</small></span><b>{money(item.unit_price, currency)}</b><button type="button" className="icon-button" aria-label={"Modifier " + item.name} onClick={() => { setEditingTypeId(item.id); setForm({ name: item.name, description: item.description || "", unit_price: String(item.unit_price), quantity_total: String(item.quantity_total), is_active: item.is_active }); }}><Pencil size={15} /></button></div>)}
              </div>
            )}
            <form className="type-form" onSubmit={createType}>
              <h3>{editingTypeId ? "Modifier la catégorie" : "Ajouter une catégorie"}</h3>
              <label>Nom du billet<input required maxLength={100} value={form.name} onChange={(e) => setForm((old) => ({ ...old, name: e.target.value }))} placeholder="Standard, VIP, VVIP…" /></label>
              <label>Description (facultative)<textarea rows={2} maxLength={2000} value={form.description} onChange={(e) => setForm((old) => ({ ...old, description: e.target.value }))} /></label>
              <div className="portal-form-grid"><label>Prix (FCFA)<input required min="0" max="100000000" type="number" value={form.unit_price} onChange={(e) => setForm((old) => ({ ...old, unit_price: e.target.value }))} /></label><label>Quantité<input required min="1" max="1000000" type="number" value={form.quantity_total} onChange={(e) => setForm((old) => ({ ...old, quantity_total: e.target.value }))} /></label></div>
              {editingTypeId && <label className="toggle-row"><input type="checkbox" checked={form.is_active} onChange={(e) => setForm((old) => ({ ...old, is_active: e.target.checked }))} /> Catégorie disponible à la vente</label>}<div className="editor-actions">{editingTypeId && <button type="button" className="button button-light" onClick={() => { setEditingTypeId(""); setForm({ name: "", description: "", unit_price: "5000", quantity_total: "100", is_active: true }); }}>Annuler</button>}<button className="button button-dark" type="submit" disabled={saving || !form.name.trim()}>{saving ? <LoaderCircle className="spin" size={16} /> : editingTypeId ? <Save size={16} /> : <Plus size={16} />} {editingTypeId ? "Enregistrer" : "Ajouter le billet"}</button></div>
            </form>
            {event.status === "draft" && <button className="button button-dark full-button publish-button" type="button" disabled={saving || types.length === 0} onClick={publishEvent}>{saving ? <LoaderCircle className="spin" size={16} /> : <Check size={16} />} Publier l'événement</button>}
          </section>

          <section className="portal-panel">
            <div className="panel-heading"><div><p className="eyebrow">Suivi des commandes</p><h2>Réservations et paiements</h2></div><span className="event-count">{orders.length} COMMANDE(S)</span></div>
            {orders.length === 0 ? <div className="portal-empty compact"><span className="empty-icon"><Wallet size={22} /></span><h3>Aucune réservation reçue.</h3><p>Les commandes apparaîtront ici dès qu'un participant réservera.</p></div> : (
              <div className="orders-list">
                {orders.map((order) => (
                  <article className="order-row" key={order.id}>
                    <div className="order-row-head"><div><strong>{order.buyer_name}</strong><small>{order.reference} · {order.quantity} billet(s)</small></div><span className={"event-status " + order.payment_status}>{paymentLabel[order.payment_status] || order.payment_status}</span></div>
                    <div className="order-row-meta"><span>{order.payment_method === "airtel_money" ? "Airtel Money" : order.payment_method === "moov_money" ? "Moov Money" : order.payment_method}</span><b>{money(order.total_amount, order.currency)}</b></div>
                    {order.payment_status === "payment_submitted" && (
                      <div className="validate-box"><input value={paymentReference[order.id] || ""} onChange={(e) => setPaymentReference((old) => ({ ...old, [order.id]: e.target.value }))} placeholder="Référence transaction (facultatif)" /><button type="button" className="button button-dark" disabled={saving} onClick={() => validateOrder(order.id)}><Check size={15} /> Valider</button></div>
                    )}
                  </article>
                ))}
              </div>
            )}
            <Link href={"/organiser/evenement/" + eventId + "/controle"} className="button button-light full-button scanner-link"><QrCode size={16} /> Ouvrir le contrôle des billets</Link>
          </section>
        </div>
      </div>
    </main>
  );
}