"use client";

import Link from "next/link";
import { useCallback, useEffect, useMemo, useState } from "react";
import type { FormEvent } from "react";
import { useParams, useRouter } from "next/navigation";
import { ArrowLeft, Check, Copy, ExternalLink, LoaderCircle, Plus, QrCode, Ticket, Wallet } from "lucide-react";
import { organiserApi } from "@/lib/organiser-api";
import { createClient } from "@/lib/supabase";

type EventRecord = {
  id: string;
  slug: string;
  title: string;
  description: string | null;
  venue: string;
  starts_at: string;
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
  const [form, setForm] = useState({ name: "", description: "", unit_price: "5000", quantity_total: "100" });
  const [paymentReference, setPaymentReference] = useState<Record<string, string>>({});

  const load = useCallback(async () => {
    const [eventPayload, typePayload, orderPayload, analyticsPayload] = await Promise.all([
      organiserApi<{ event: EventRecord }>("/commerce/events/" + eventId),
      organiserApi<{ ticket_types: TicketType[] }>("/commerce/events/" + eventId + "/ticket-types"),
      organiserApi<{ orders: Order[] }>("/commerce/events/" + eventId + "/orders"),
      organiserApi<{ analytics: EventAnalytics }>("/commerce/events/" + eventId + "/analytics").catch(() => null)
    ]);
    setEvent(eventPayload.event);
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

  async function createType(formEvent: FormEvent<HTMLFormElement>) {
    formEvent.preventDefault();
    setSaving(true);
    setError("");
    setNotice("");
    try {
      await organiserApi("/commerce/events/" + eventId + "/ticket-types", {
        method: "POST",
        body: JSON.stringify({
          name: form.name.trim(),
          description: form.description.trim() || null,
          unit_price: Number(form.unit_price),
          quantity_total: Number(form.quantity_total)
        })
      });
      setForm({ name: "", description: "", unit_price: "5000", quantity_total: "100" });
      await load();
      setNotice("Catégorie de billets ajoutée.");
    } catch (err) {
      setError(err instanceof Error ? err.message : "Impossible d'ajouter cette catégorie.");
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
        <Link href="/organiser" className="brand"><span className="brand-mark"><Ticket size={19} /></span><span>BILLETS<span className="brand-dot">.</span></span></Link>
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
                {types.map((item) => <div className="ticket-type-row" key={item.id}><span className="portal-event-icon"><Ticket size={17} /></span><span><strong>{item.name}</strong><small>{item.sold} vendu(s) / {item.quantity_total} au total</small></span><b>{money(item.unit_price, currency)}</b></div>)}
              </div>
            )}
            <form className="type-form" onSubmit={createType}>
              <h3>Ajouter une catégorie</h3>
              <label>Nom du billet<input required maxLength={100} value={form.name} onChange={(e) => setForm((old) => ({ ...old, name: e.target.value }))} placeholder="Standard, VIP, VVIP…" /></label>
              <label>Description (facultative)<textarea rows={2} maxLength={2000} value={form.description} onChange={(e) => setForm((old) => ({ ...old, description: e.target.value }))} /></label>
              <div className="portal-form-grid"><label>Prix (FCFA)<input required min="0" max="100000000" type="number" value={form.unit_price} onChange={(e) => setForm((old) => ({ ...old, unit_price: e.target.value }))} /></label><label>Quantité<input required min="1" max="1000000" type="number" value={form.quantity_total} onChange={(e) => setForm((old) => ({ ...old, quantity_total: e.target.value }))} /></label></div>
              <button className="button button-dark full-button" type="submit" disabled={saving || !form.name.trim()}>{saving ? <LoaderCircle className="spin" size={16} /> : <Plus size={16} />} Ajouter le billet</button>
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