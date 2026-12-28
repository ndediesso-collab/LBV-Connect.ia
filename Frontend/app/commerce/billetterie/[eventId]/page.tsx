"use client";

import Link from "next/link";
import { useRouter } from "next/navigation";
import { useCallback, useEffect, useMemo, useState, type FormEvent } from "react";
import { useParams } from "next/navigation";
import {
  Archive, ArrowLeft, Check, Clipboard, Download, ExternalLink, LoaderCircle, Pencil, Plus,
  ScanLine, XCircle,
} from "lucide-react";
import { createClient } from "@/lib/supabase/client";
import styles from "../../../mobile-responsive.module.css";

const API_URL = (process.env.NEXT_PUBLIC_API_URL || "https://lbv-connect-api.onrender.com").replace(/\/$/, "");

type EventItem = {
  id: string; slug: string; title: string; description: string | null; venue: string;
  starts_at: string; ends_at: string | null; sales_open_at?: string | null; sales_close_at?: string | null;
  status: string; currency: string; archived_at?: string | null;
  airtel_money_number: string | null; moov_money_number: string | null;
  payment_instructions: string | null;
  banner_url?: string | null;
};
type TicketType = { id: string; name: string; description: string | null; unit_price: number; quantity_total: number; sold: number; order_count?: number; is_active: boolean };
type EventAssistantLink = { id: string; name: string; slug: string; is_public: boolean; business_linked?: boolean; linked: boolean };
type Order = {
  id: string; reference: string; buyer_name: string; buyer_phone: string; buyer_email?: string | null; ticket_access_url?: string | null; quantity: number;
  total_amount: number; currency: string; payment_method: string; payment_status: string;
  payment_reference: string | null; payer_name: string | null; payer_phone: string | null;
  payment_note: string | null; ticket_type_name: string;
  payment_provider?: "manual" | "marzpay" | null;
  provider_status?: string | null;
  provider_reference?: string | null;
  provider_transaction_uuid?: string | null;
  source: "web" | "assistant" | "manual";
  tickets: number; created_at: string;
};

const paymentLabels: Record<string, string> = {
  airtel_money: "Airtel Money", moov_money: "Moov Money", cash: "Espèces", other: "Autre",
};
const statusLabels: Record<string, string> = {
  pending_payment: "En attente", payment_submitted: "Coordonnées payeur reçues",
  paid: "Payée", rejected: "Refusée", cancelled: "Annulée",
  refunded: "Remboursée", expired: "Expirée",
};
const marzPayStatusLabels: Record<string, string> = {
  initiating: "Initialisation MarzPay",
  pending: "En attente Airtel",
  processing: "Demande Airtel envoyée",
  completed: "Confirmé par MarzPay",
  failed: "Échec MarzPay",
  cancelled: "Annulé par le payeur",
  sandbox: "Mode test — pas d'encaissement",
  initiation_unknown: "Confirmation à vérifier",
  review_required: "Contrôle support requis",
};

function formatDate(value: string) {
  const date = new Date(value);
  return Number.isNaN(date.getTime())
    ? value
    : new Intl.DateTimeFormat("fr-GA", { dateStyle: "medium", timeStyle: "short" }).format(date);
}
function money(value: number, currency: string) {
  return new Intl.NumberFormat("fr-GA").format(value) + " " + currency;
}
function dateTimeLocal(value?: string | null) {
  if (!value) return "";
  const date = new Date(value);
  if (Number.isNaN(date.getTime())) return "";
  const pad = (part: number) => String(part).padStart(2, "0");
  return `${date.getFullYear()}-${pad(date.getMonth() + 1)}-${pad(date.getDate())}T${pad(date.getHours())}:${pad(date.getMinutes())}`;
}
function toIso(value: string) {
  return value ? new Date(value).toISOString() : null;
}

export default function TicketingEventPage() {
  const params = useParams<{ eventId: string }>();
  const eventId = params.eventId;
  const router = useRouter();
  const supabase = useMemo(() => createClient(), []);
  const [event, setEvent] = useState<EventItem | null>(null);
  const [types, setTypes] = useState<TicketType[]>([]);
  const [orders, setOrders] = useState<Order[]>([]);
  const [assistantLinks, setAssistantLinks] = useState<EventAssistantLink[]>([]);
  const [loading, setLoading] = useState(true);
  const [busy, setBusy] = useState(false);
  const [bannerBusy, setBannerBusy] = useState(false);
  const [error, setError] = useState("");
  const [notice, setNotice] = useState("");
  const [ticketAccessUrl, setTicketAccessUrl] = useState("");
  const [showTypeForm, setShowTypeForm] = useState(false);
  const [editingTicketTypeId, setEditingTicketTypeId] = useState<string | null>(null);
  const [editingTicketTypeOrderCount, setEditingTicketTypeOrderCount] = useState(0);
  const [showEventForm, setShowEventForm] = useState(false);
  const [eventForm, setEventForm] = useState({
    title: "", description: "", venue: "", starts_at: "", ends_at: "",
    sales_open_at: "", sales_close_at: "", airtel_money_number: "",
    moov_money_number: "", payment_instructions: "",
  });
  const [showManualForm, setShowManualForm] = useState(false);
  const [typeForm, setTypeForm] = useState({ name: "", description: "", unit_price: "4000", quantity_total: "100" });
  const [saleForm, setSaleForm] = useState({
    ticket_type_id: "", quantity: "1", buyer_name: "", buyer_phone: "", buyer_email: "",
    payment_method: "cash" as "airtel_money" | "moov_money" | "cash" | "other",
    payer_name: "", payer_phone: "",
    payment_note: "",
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

  const load = useCallback(async () => {
    if (!eventId) return;
    setLoading(true);
    setError("");
    try {
      const [eventPayload, typePayload, orderPayload, assistantLinkPayload] = await Promise.all([
        api<{ event: EventItem }>(`/commerce/events/${eventId}`),
        api<{ ticket_types: TicketType[] }>(`/commerce/events/${eventId}/ticket-types`),
        api<{ orders: Order[] }>(`/commerce/events/${eventId}/orders`),
        api<{ assistants: EventAssistantLink[] }>(`/commerce/events/${eventId}/assistant-links`),
      ]);
      setEvent(eventPayload.event);
      setTypes(typePayload.ticket_types || []);
      setOrders(orderPayload.orders || []);
      setAssistantLinks(assistantLinkPayload.assistants || []);
    } catch (err) {
      setError(err instanceof Error ? err.message : "Impossible de charger l'événement.");
    } finally {
      setLoading(false);
    }
  }, [api, eventId]);

  useEffect(() => { void Promise.resolve().then(load); }, [load]);

  async function uploadTicketBanner(file: File | undefined) {
    if (!file) return;
    setBannerBusy(true); setError(""); setNotice("");
    try {
      const { data: { session } } = await supabase.auth.getSession();
      if (!session?.access_token) throw new Error("Session ORIA expirée. Reconnecte-toi.");
      const response = await fetch(API_URL + "/commerce/events/" + eventId + "/banner", {
        method: "PUT",
        headers: { Authorization: "Bearer " + session.access_token, "Content-Type": file.type },
        body: file, cache: "no-store",
      });
      const payload = await response.json().catch(() => ({}));
      if (!response.ok) throw new Error(typeof payload.detail === "string" ? payload.detail : "Envoi de la bannière impossible.");
      setEvent(current => current ? { ...current, banner_url: payload.banner_url || null } : current);
      setNotice("La bannière de la page de billetterie a été mise à jour.");
    } catch (err) {
      setError(err instanceof Error ? err.message : "Envoi de la bannière impossible.");
    } finally { setBannerBusy(false); }
  }

  async function removeTicketBanner() {
    if (!event?.banner_url) return;
    setBannerBusy(true); setError(""); setNotice("");
    try {
      const { data: { session } } = await supabase.auth.getSession();
      if (!session?.access_token) throw new Error("Session ORIA expirée. Reconnecte-toi.");
      const response = await fetch(API_URL + "/commerce/events/" + eventId + "/banner", {
        method: "DELETE", headers: { Authorization: "Bearer " + session.access_token }, cache: "no-store",
      });
      const payload = await response.json().catch(() => ({}));
      if (!response.ok) throw new Error(typeof payload.detail === "string" ? payload.detail : "Retrait de la bannière impossible.");
      setEvent(current => current ? { ...current, banner_url: null } : current);
      setNotice("La bannière a été retirée de la page de billetterie.");
    } catch (err) {
      setError(err instanceof Error ? err.message : "Retrait de la bannière impossible.");
    } finally { setBannerBusy(false); }
  }

  function openEventEditor() {
    if (!event || event.archived_at) return;
    setEventForm({
      title: event.title || "",
      description: event.description || "",
      venue: event.venue || "",
      starts_at: dateTimeLocal(event.starts_at),
      ends_at: dateTimeLocal(event.ends_at),
      sales_open_at: dateTimeLocal(event.sales_open_at),
      sales_close_at: dateTimeLocal(event.sales_close_at),
      airtel_money_number: event.airtel_money_number || "",
      moov_money_number: event.moov_money_number || "",
      payment_instructions: event.payment_instructions || "",
    });
    setError("");
    setNotice("");
    setShowEventForm(true);
  }

  async function saveEvent(formEvent: FormEvent<HTMLFormElement>) {
    formEvent.preventDefault();
    if (!event || event.archived_at) return;
    setBusy(true); setError(""); setNotice("");
    try {
      await api(`/commerce/events/${eventId}`, {
        method: "PATCH",
        body: JSON.stringify({
          ...eventForm,
          starts_at: toIso(eventForm.starts_at),
          ends_at: toIso(eventForm.ends_at),
          sales_open_at: toIso(eventForm.sales_open_at),
          sales_close_at: toIso(eventForm.sales_close_at),
        }),
      });
      setShowEventForm(false);
      setNotice("Les informations de l'événement ont été mises à jour.");
      await load();
    } catch (err) {
      setError(err instanceof Error ? err.message : "Impossible de modifier l'événement.");
    } finally { setBusy(false); }
  }

  function openTicketTypeEditor(type: TicketType) {
    setEditingTicketTypeId(type.id);
    setEditingTicketTypeOrderCount(type.order_count || 0);
    setTypeForm({
      name: type.name,
      description: type.description || "",
      unit_price: String(type.unit_price),
      quantity_total: String(type.quantity_total),
    });
    setShowTypeForm(true);
    setError("");
    setNotice("");
  }

  async function toggleTicketType(type: TicketType) {
    if (!event || event.archived_at) return;
    const nextActive = !type.is_active;
    const confirmed = window.confirm(nextActive
      ? `Réactiver la catégorie « ${type.name} » pour les nouvelles ventes ?`
      : `Désactiver « ${type.name} » ? Les commandes et billets déjà créés seront conservés.`);
    if (!confirmed) return;
    setBusy(true); setError(""); setNotice("");
    try {
      await api(`/commerce/events/${eventId}/ticket-types/${type.id}`, {
        method: "PATCH",
        body: JSON.stringify({
          name: type.name,
          description: type.description,
          unit_price: type.unit_price,
          quantity_total: type.quantity_total,
          is_active: nextActive,
        }),
      });
      setNotice(nextActive ? "Catégorie réactivée." : "Catégorie désactivée : elle ne sera plus proposée aux acheteurs.");
      await load();
    } catch (err) {
      setError(err instanceof Error ? err.message : "Impossible de modifier cette catégorie.");
    } finally { setBusy(false); }
  }

  async function archiveEvent() {
    if (!event || event.archived_at) return;
    const confirmed = window.confirm(
      "Archiver cette billetterie ? La page publique sera désactivée et les réservations non payées seront annulées. Les billets déjà émis et l'historique des commandes seront conservés. Les paiements soumis doivent d'abord être traités."
    );
    if (!confirmed) return;
    setBusy(true); setError(""); setNotice("");
    try {
      await api(`/commerce/events/${eventId}`, { method: "DELETE" });
      router.push("/commerce/billetterie");
    } catch (err) {
      setError(err instanceof Error ? err.message : "Impossible d'archiver cette billetterie.");
    } finally { setBusy(false); }
  }

  async function createTicketType(formEvent: React.FormEvent<HTMLFormElement>) {
    formEvent.preventDefault();
    setBusy(true); setError(""); setNotice("");
    try {
      await api(
        editingTicketTypeId
          ? `/commerce/events/${eventId}/ticket-types/${editingTicketTypeId}`
          : `/commerce/events/${eventId}/ticket-types`,
        {
          method: editingTicketTypeId ? "PATCH" : "POST",
          body: JSON.stringify({
            ...typeForm,
            unit_price: Number(typeForm.unit_price),
            quantity_total: Number(typeForm.quantity_total),
            ...(editingTicketTypeId ? { is_active: types.find(type => type.id === editingTicketTypeId)?.is_active ?? true } : {}),
          }),
        },
      );
      setShowTypeForm(false);
      setEditingTicketTypeId(null);
      setEditingTicketTypeOrderCount(0);
      setTypeForm({ name: "", description: "", unit_price: "4000", quantity_total: "100" });
      setNotice(editingTicketTypeId ? "Catégorie mise à jour. Le nouveau tarif s'applique aux prochaines commandes." : "Catégorie de billet ajoutée.");
      await load();
    } catch (err) {
      setError(err instanceof Error ? err.message : "Impossible d'ajouter la catégorie.");
    } finally { setBusy(false); }
  }

  async function createManualSale(formEvent: FormEvent<HTMLFormElement>) {
    formEvent.preventDefault();
    setBusy(true); setError(""); setNotice(""); setTicketAccessUrl("");
    try {
      const result = await api<{
        order: Order;
        ticket_access_url?: string | null;
        email_delivery?: { status: string; detail?: string };
      }>("/commerce/events/" + eventId + "/orders/manual", {
        method: "POST",
        body: JSON.stringify({
          ...saleForm,
          quantity: Number(saleForm.quantity),
        }),
      });
      setShowManualForm(false);
      setTicketAccessUrl(result.ticket_access_url || result.order.ticket_access_url || "");
      setSaleForm({
        ticket_type_id: types[0]?.id || "", quantity: "1", buyer_name: "", buyer_phone: "",
        buyer_email: "", payment_method: "cash", payer_name: "", payer_phone: "", payment_note: "",
      });
      const deliveryStatus = result.email_delivery?.status;
      setNotice(result.order.payment_status !== "paid"
        ? "Commande enregistrée. Elle reste en attente de vérification. Le lien sécurisé permet au client de suivre son dossier."
        : deliveryStatus === "sent"
          ? "Vente enregistrée. Paiement confirmé, billets émis et e-mail envoyé au client."
          : deliveryStatus === "no_recipient"
            ? "Vente enregistrée et billets émis. Aucun e-mail n'a été fourni ; partage le lien sécurisé au client."
            : deliveryStatus === "not_configured"
              ? "Vente enregistrée et billets émis. Le service e-mail Commerce n'est pas encore configuré ; partage le lien sécurisé au client."
              : "Vente enregistrée et billets émis. L'e-mail n'a pas pu être envoyé ; partage le lien sécurisé au client.");
      await load();
    } catch (err) {
      setError(err instanceof Error ? err.message : "Impossible d'enregistrer la vente.");
    } finally { setBusy(false); }
  }

  async function setStatus(status: "published" | "draft" | "cancelled" | "completed") {
    setBusy(true); setError(""); setNotice("");
    try {
      await api(`/commerce/events/${eventId}/status`, { method: "POST", body: JSON.stringify({ status }) });
      setNotice(status === "published" ? "Événement publié. Le lien public est prêt." : "Statut de l'événement mis à jour.");
      await load();
    } catch (err) {
      setError(err instanceof Error ? err.message : "Impossible de modifier le statut.");
    } finally { setBusy(false); }
  }

  async function validatePayment(order: Order) {
    setBusy(true); setError(""); setNotice("");
    try {
      const result = await api<{
        order: Order;
        email_delivery?: { status: string; detail?: string };
        assistant_delivery?: { status: string; detail?: string };
      }>("/commerce/events/" + eventId + "/orders/" + order.id + "/validate-payment", {
        method: "POST",
        body: JSON.stringify({
          note: "Nom et numéro du compte Mobile Money vérifiés sur le compte marchand.",
        }),
      });
      const deliveryStatus = result.email_delivery?.status;
      setNotice(deliveryStatus === "sent"
        ? "Paiement confirmé. Les billets QR et le reçu sont envoyés par e-mail."
        : deliveryStatus === "already_sent"
          ? "Paiement confirmé. Les billets avaient déjà été envoyés par e-mail."
          : deliveryStatus === "no_recipient"
            ? "Paiement confirmé et billets émis. Aucun e-mail n'a été fourni ; le client peut utiliser son lien sécurisé."
            : deliveryStatus === "not_configured"
              ? "Paiement confirmé et billets émis. Le service e-mail Commerce n'est pas configuré ; le client peut utiliser son lien sécurisé."
              : "Paiement confirmé et billets émis. L'e-mail a échoué ; tu peux relancer la livraison depuis la commande.");
      await load();
    } catch (err) {
      setError(err instanceof Error ? err.message : "Impossible de confirmer le paiement.");
    } finally { setBusy(false); }
  }

  async function rejectPayment(orderId: string) {
    const note = window.prompt("Motif du refus (facultatif) :") || "";
    setBusy(true); setError(""); setNotice("");
    try {
      await api(`/commerce/events/${eventId}/orders/${orderId}/reject-payment`, {
        method: "POST", body: JSON.stringify({ note }),
      });
      setNotice("Paiement refusé. Le client peut vérifier le nom et le numéro du compte payeur puis soumettre à nouveau.");
      await load();
    } catch (err) {
      setError(err instanceof Error ? err.message : "Impossible de refuser le paiement.");
    } finally { setBusy(false); }
  }

  async function retryEmailDelivery(order: Order) {
    setBusy(true); setError(""); setNotice("");
    try {
      const result = await api<{
        email_delivery?: { status: string; detail?: string };
        assistant_delivery?: { status: string; detail?: string };
      }>("/commerce/events/" + eventId + "/orders/" + order.id + "/deliver-ticket", {
        method: "POST",
      });
      const status = result.email_delivery?.status;
      setNotice(status === "sent"
        ? "Documents renvoyés par e-mail."
        : status === "already_sent"
          ? "Les documents avaient déjà été envoyés."
          : status === "no_recipient"
            ? "Aucune adresse e-mail n'est enregistrée pour cette commande."
            : status === "not_configured"
              ? "Le service e-mail Commerce n'est pas encore configuré."
              : "La relance e-mail a échoué. Les billets restent disponibles au téléchargement.");
    } catch (err) {
      setError(err instanceof Error ? err.message : "Impossible de relancer l'e-mail.");
    } finally { setBusy(false); }
  }
  async function refundOrder(order: Order) {
    const reason = window.prompt("Motif du remboursement intégral :") || "";
    if (!reason.trim()) return;
    setBusy(true); setError(""); setNotice("");
    try {
      await api("/commerce/events/" + eventId + "/orders/" + order.id + "/refund", {
        method: "POST",
        body: JSON.stringify({ reason }),
      });
      setNotice("Remboursement enregistré. Le paiement net, le solde et les billets ont été mis à jour.");
      await load();
    } catch (err) {
      setError(err instanceof Error ? err.message : "Impossible d'enregistrer le remboursement.");
    } finally { setBusy(false); }
  }

  async function copyTicketAccessLink() {
    if (!ticketAccessUrl) return;
    const url = ticketAccessUrl.startsWith("http")
      ? ticketAccessUrl
      : "https://myoriaai.com" + (ticketAccessUrl.startsWith("/") ? "" : "/") + ticketAccessUrl;
    try {
      await navigator.clipboard.writeText(url);
      setNotice("Lien sécurisé client copié.");
    } catch {
      setNotice(url);
    }
  }

  async function toggleAssistantEventLink(assistant: EventAssistantLink) {
    setBusy(true); setError(""); setNotice("");
    try {
      await api(`/commerce/events/${eventId}/assistant-links`, {
        method: "PUT",
        body: JSON.stringify({ assistant_id: assistant.id, enabled: !assistant.linked }),
      });
      setNotice(!assistant.linked
        ? `Événement associé à la boutique de ${assistant.name}.`
        : `Événement retiré de la boutique de ${assistant.name}.`);
      await load();
    } catch (err) {
      setError(err instanceof Error ? err.message : "Impossible de modifier l'association avec l'assistant.");
    } finally { setBusy(false); }
  }

  async function downloadTickets(orderId: string) {
    setBusy(true); setError("");
    try {
      const { data: { session } } = await supabase.auth.getSession();
      if (!session?.access_token) throw new Error("Session ORIA expirée.");
      const response = await fetch(`${API_URL}/commerce/events/${eventId}/orders/${orderId}/tickets.pdf`, {
        headers: { Authorization: `Bearer ${session.access_token}` },
        cache: "no-store",
      });
      if (!response.ok) {
        const payload = await response.json().catch(() => ({}));
        throw new Error(payload.detail || "Téléchargement impossible.");
      }
      const blob = await response.blob();
      const disposition = response.headers.get("Content-Disposition") || "";
      const filenameMatch = disposition.match(/filename="([^"]+)"/i);
      const filename = filenameMatch?.[1] || "billets-oria.pdf";
      const url = URL.createObjectURL(blob);
      const anchor = document.createElement("a");
      anchor.href = url;
      anchor.download = filename;
      document.body.appendChild(anchor);
      anchor.click();
      anchor.remove();
      URL.revokeObjectURL(url);
    } catch (err) {
      setError(err instanceof Error ? err.message : "Impossible de télécharger les billets.");
    } finally { setBusy(false); }
  }

  async function copyPublicLink() {
    if (!event) return;
    const url = `https://myoriaai.com/e/${event.slug}`;
    try {
      await navigator.clipboard.writeText(url);
      setNotice("Lien public copié.");
    } catch {
      setNotice(url);
    }
  }

  if (loading) {
    return <main className="grid min-h-screen place-items-center bg-background text-muted"><LoaderCircle className="animate-spin" size={24} /></main>;
  }

  return (
    <main className={`${styles.ticketingPage} min-h-screen bg-background px-4 py-6 text-foreground sm:px-6 lg:px-8`}>
      <div className="mx-auto max-w-6xl">
        <Link href="/commerce/billetterie" className="inline-flex items-center gap-2 text-sm text-muted hover:text-foreground"><ArrowLeft size={16} /> Tous les événements</Link>

        {!event ? (
          <div className="mt-8 rounded-xl border border-border bg-surface p-6 text-sm">Événement introuvable.</div>
        ) : (
          <>
            <header className="mt-6 rounded-2xl border border-border bg-surface p-5 sm:p-7">
              <div className="flex flex-col justify-between gap-4 lg:flex-row lg:items-start">
                <div>
                  <span className={`rounded-full px-2.5 py-1 text-[11px] font-semibold ${event.archived_at ? "bg-neutral-200 text-neutral-700" : event.status === "published" ? "bg-emerald-50 text-emerald-800" : "bg-surface-secondary text-muted"}`}>{event.archived_at ? "Archivé" : event.status === "published" ? "Publié" : event.status === "draft" ? "Brouillon" : event.status}</span>
                  <h1 className="mt-3 text-2xl font-semibold sm:text-3xl">{event.title}</h1>
                  <p className="mt-2 text-sm text-muted">{event.venue} · {formatDate(event.starts_at)}</p>
                  {event.description && <p className="mt-3 max-w-2xl whitespace-pre-wrap text-sm leading-6 text-muted">{event.description}</p>}
                </div>
                <div className="ticketingEventActions flex flex-wrap gap-2">
                  {!event.archived_at && (
                    <button disabled={busy} onClick={openEventEditor} className="inline-flex items-center gap-2 rounded-xl border border-border px-3 py-2.5 text-xs font-semibold"><Pencil size={14} /> Modifier</button>
                  )}
                  {event.status === "draft" && !event.archived_at && (
                    <button disabled={busy || types.filter(type => type.is_active).length === 0} onClick={() => void setStatus("published")} className="rounded-xl bg-foreground px-4 py-2.5 text-xs font-semibold text-background disabled:opacity-40">Publier l&apos;événement</button>
                  )}
                  {event.status === "published" && !event.archived_at && (
                    <>
                      <button onClick={() => void copyPublicLink()} className="inline-flex items-center gap-2 rounded-xl border border-border px-3 py-2.5 text-xs font-semibold"><Clipboard size={14} /> Copier le lien</button>
                      <a href={`https://myoriaai.com/e/${event.slug}`} target="_blank" rel="noreferrer" className="inline-flex items-center gap-2 rounded-xl border border-border px-3 py-2.5 text-xs font-semibold"><ExternalLink size={14} /> Voir la page publique</a>
                    </>
                  )}
                  <Link href={`/commerce/billetterie/${eventId}/controle`} className="inline-flex items-center gap-2 rounded-xl border border-border px-3 py-2.5 text-xs font-semibold"><ScanLine size={14} /> Contrôle des entrées</Link>
                  {!event.archived_at && (
                    <button disabled={busy} onClick={() => void archiveEvent()} className="inline-flex items-center gap-2 rounded-xl border border-red-200 px-3 py-2.5 text-xs font-semibold text-red-700 hover:bg-red-50 disabled:opacity-40"><Archive size={14} /> Archiver la billetterie</button>
                  )}
                </div>
              </div>
              {event.archived_at && <p className="mt-4 rounded-xl border border-neutral-200 bg-neutral-50 px-3 py-2 text-xs text-neutral-700">Billetterie archivée : la page publique est désactivée. Les commandes et billets déjà émis restent consultables.</p>}
              {!event.archived_at && event.status === "draft" && <p className="mt-4 text-xs text-muted">Ajoute au moins une catégorie active avant de publier.</p>}
            </header>

            <section className="mt-4 rounded-2xl border border-border bg-surface p-4 sm:p-5">
              <div className="flex flex-col gap-3 sm:flex-row sm:items-center sm:justify-between">
                <div className="min-w-0">
                  <h2 className="text-sm font-bold">Bannière de la billetterie</h2>
                  <p className="mt-1 max-w-2xl text-xs leading-5 text-muted">Cette image s’affichera uniquement sur la page publique d’achat de cet événement. Elle est indépendante de la bannière de ton assistant.</p>
                </div>
                <div className="flex shrink-0 flex-wrap gap-2">
                  <label className="inline-flex cursor-pointer items-center justify-center rounded-xl bg-foreground px-3.5 py-2.5 text-xs font-semibold text-background transition hover:opacity-90">
                    {bannerBusy ? <LoaderCircle size={14} className="mr-2 animate-spin" /> : <Plus size={14} className="mr-2" />}
                    {bannerBusy ? "Envoi…" : event.banner_url ? "Changer la bannière" : "Ajouter une bannière"}
                    <input type="file" accept="image/jpeg,image/png,image/webp" className="sr-only" disabled={bannerBusy} onChange={event => { const file = event.currentTarget.files?.[0]; void uploadTicketBanner(file); event.currentTarget.value = ""; }} />
                  </label>
                  {event.banner_url && <button type="button" onClick={() => void removeTicketBanner()} disabled={bannerBusy} className="rounded-xl border border-border px-3 py-2.5 text-xs font-semibold text-muted disabled:opacity-50">Retirer</button>}
                </div>
              </div>
              {event.banner_url ? (
                <div className="mt-4 overflow-hidden rounded-xl border border-border bg-surface-secondary">
                  <img src={event.banner_url} alt={"Bannière de " + event.title} className="h-32 w-full object-cover sm:h-40" />
                </div>
              ) : (
                <div className="mt-4 grid min-h-24 place-items-center rounded-xl border border-dashed border-border bg-surface-secondary px-4 py-5 text-center">
                  <p className="text-xs font-medium text-muted">Aucune bannière configurée pour le moment.</p>
                </div>
              )}
              <p className="mt-2 text-[10px] leading-4 text-muted">Formats JPG, PNG ou WebP · 5 Mo maximum · dimensions minimales : 320 × 80 px.</p>
            </section>

            {error && <div role="alert" className="mt-4 rounded-xl border border-red-300 bg-red-50 px-4 py-3 text-sm text-red-800">{error}</div>}
            {notice && <div className="mt-4 rounded-xl border border-border bg-surface-secondary px-4 py-3 text-sm">{notice}</div>}
            {ticketAccessUrl && (
              <div className="mt-3 flex flex-col gap-2 rounded-xl border border-border bg-surface p-4 sm:flex-row sm:items-center sm:justify-between">
                <div>
                  <p className="text-sm font-semibold">Lien sécurisé de consultation client</p>
                  <p className="mt-1 text-xs text-muted">Le client pourra suivre sa commande et télécharger ses billets et son reçu après validation du paiement.</p>
                </div>
                <div className="flex shrink-0 flex-wrap gap-2">
                  <button type="button" onClick={() => void copyTicketAccessLink()} className="inline-flex items-center justify-center gap-2 rounded-lg border border-border px-3 py-2 text-xs font-semibold">
                    <Clipboard size={14} /> Copier le lien
                  </button>
                  <a href={ticketAccessUrl} target="_blank" rel="noreferrer" className="inline-flex items-center justify-center rounded-lg bg-foreground px-3 py-2 text-xs font-semibold text-background">
                    Ouvrir
                  </a>
                </div>
              </div>
            )}

            <section className="mt-6">
              <div className="mb-3 flex flex-wrap items-center justify-between gap-3">
                <div><h2 className="text-lg font-semibold">Catégories de billets</h2><p className="text-xs text-muted">Prix et quantités disponibles pour cet événement.</p></div>
                {!event.archived_at && !["cancelled", "completed"].includes(event.status) && <button onClick={() => { setEditingTicketTypeId(null); setEditingTicketTypeOrderCount(0); setTypeForm({ name: "", description: "", unit_price: "4000", quantity_total: "100" }); setShowTypeForm(true); }} className="inline-flex items-center gap-2 rounded-xl border border-border px-3 py-2.5 text-xs font-semibold"><Plus size={14} /> Ajouter une catégorie</button>}
              </div>
              {types.length === 0 ? (
                <div className="rounded-xl border border-dashed border-border bg-surface px-5 py-8 text-center text-sm text-muted">Aucune catégorie définie.</div>
              ) : (
                <div className="grid gap-3 sm:grid-cols-2 lg:grid-cols-3">
                  {types.map(type => (
                    <div key={type.id} className="rounded-xl border border-border bg-surface p-4">
                      <div className="flex items-start justify-between gap-2">
                        <h3 className="font-semibold">{type.name}</h3>
                        <span className={`shrink-0 rounded-full px-2 py-1 text-[10px] font-semibold ${type.is_active ? "bg-emerald-50 text-emerald-800" : "bg-neutral-100 text-neutral-600"}`}>{type.is_active ? "Active" : "Désactivée"}</span>
                      </div>
                      {type.description && <p className="mt-1 text-xs text-muted">{type.description}</p>}
                      <p className="mt-3 text-xl font-semibold">{money(type.unit_price, event.currency)}</p>
                      <p className="mt-2 text-xs text-muted">{type.sold || 0} vendus sur {type.quantity_total}</p>
                      <div className="mt-2 h-1.5 overflow-hidden rounded-full bg-surface-secondary"><div className="h-full rounded-full bg-foreground" style={{ width: `${Math.min(100, ((type.sold || 0) / type.quantity_total) * 100)}%` }} /></div>
                      {!event.archived_at && !["cancelled", "completed"].includes(event.status) && (
                        <div className="mt-4 flex flex-wrap gap-2">
                          <button type="button" onClick={() => openTicketTypeEditor(type)} disabled={busy} className="inline-flex items-center gap-1.5 rounded-lg border border-border px-2.5 py-2 text-[11px] font-semibold"><Pencil size={12} /> Modifier</button>
                          <button type="button" onClick={() => void toggleTicketType(type)} disabled={busy} className="rounded-lg border border-border px-2.5 py-2 text-[11px] font-semibold text-muted disabled:opacity-50">{type.is_active ? "Désactiver" : "Réactiver"}</button>
                        </div>
                      )}
                    </div>
                  ))}
                </div>
              )}
            </section>

            <section className="mt-8 rounded-2xl border border-border bg-surface p-4 sm:p-5">
              <div className="flex flex-wrap items-start justify-between gap-3">
                <div>
                  <h2 className="text-lg font-semibold">Boutiques ORIA Assistant</h2>
                  <p className="mt-1 max-w-2xl text-xs leading-5 text-muted">
                    Coche l&apos;assistant qui présente le même service. Oria le rattachera automatiquement à cette entreprise Commerce et affichera cet événement dans sa boutique publique. La visibilité publique exige un pack Pro ou Business éligible ; la billetterie autonome Oria Commerce reste indépendante du pack Assistant.
                  </p>
                </div>
                <span className="rounded-full border border-border px-3 py-1 text-[10px] font-semibold text-muted">{assistantLinks.filter(item => item.linked).length} association(s)</span>
              </div>
              {assistantLinks.length === 0 ? (
                <p className="mt-4 rounded-xl bg-surface-secondary p-3 text-xs text-muted">
                  Aucun assistant public appartenant au propriétaire de cette entreprise n&apos;est disponible. Crée ou publie l&apos;assistant concerné pour pouvoir l&apos;associer.
                </p>
              ) : (
                <div className="mt-4 grid gap-2 sm:grid-cols-2">
                  {assistantLinks.map(assistant => (
                    <label key={assistant.id} className="flex items-start gap-3 rounded-xl border border-border p-3">
                      <input
                        type="checkbox"
                        checked={assistant.linked}
                        disabled={busy || !assistant.is_public}
                        onChange={() => void toggleAssistantEventLink(assistant)}
                        className="mt-0.5 size-4 accent-black"
                      />
                      <span className="min-w-0 flex-1">
                        <span className="block text-sm font-semibold">{assistant.name}</span>
                        <span className="mt-0.5 block text-[10px] text-muted">{assistant.is_public ? `myoriaai.com/a/${assistant.slug}` : "Assistant non public — publie-le pour l'associer"}</span>
                        {assistant.linked
                          ? <span className="mt-1 block text-[10px] font-semibold text-emerald-700">Événement associé à cette boutique (pack éligible requis pour l&apos;affichage public).</span>
                          : assistant.business_linked
                            ? <span className="mt-1 block text-[10px] text-muted">Assistant déjà relié à cette entreprise ; coche pour afficher cet événement.</span>
                            : <span className="mt-1 block text-[10px] text-muted">Cocher relie aussi cet assistant à cette entreprise Commerce.</span>}
                      </span>
                    </label>
                  ))}
                </div>
              )}
            </section>

            <section className="mt-8">
              <div className="mb-3 flex flex-wrap items-center justify-between gap-3">
                <div><h2 className="text-lg font-semibold">Commandes</h2><p className="text-xs text-muted">Les paiements Airtel via MarzPay sont confirmés automatiquement ; les transferts Moov restent vérifiés manuellement.</p></div>
                <button onClick={() => { const activeTypes = types.filter(type => type.is_active); setSaleForm(v => ({ ...v, ticket_type_id: activeTypes[0]?.id || "" })); setShowManualForm(true); }} disabled={!types.some(type => type.is_active) || !!event.archived_at || ["cancelled", "completed"].includes(event.status)} className="inline-flex items-center gap-2 rounded-xl bg-foreground px-3 py-2.5 text-xs font-semibold text-background disabled:opacity-40"><Plus size={14} /> Vente manuelle</button>
              </div>
              {orders.length === 0 ? (
                <div className="rounded-xl border border-dashed border-border bg-surface px-5 py-10 text-center text-sm text-muted">Aucune commande pour le moment.</div>
              ) : (
                <div className="overflow-hidden rounded-xl border border-border bg-surface">
                  <div className="ticketingOrdersScroll overflow-x-auto">
                    <table className="ticketingOrdersTable w-full min-w-[820px] text-left text-xs">
                      <thead className="bg-surface-secondary text-muted"><tr><th className="px-4 py-3 font-medium">Commande / Client</th><th className="px-4 py-3 font-medium">Billets</th><th className="px-4 py-3 font-medium">Montant</th><th className="px-4 py-3 font-medium">Paiement</th><th className="px-4 py-3 font-medium">Statut</th><th className="px-4 py-3 font-medium">Actions</th></tr></thead>
                      <tbody>
                        {orders.map(order => (
                          <tr key={order.id} className="border-t border-border align-top">
                            <td data-label="Commande / Client" className="px-4 py-3">
                              <p className="font-semibold">{order.reference}</p>
                              <p className="mt-1">{order.buyer_name}</p>
                              <p className="mt-0.5 text-muted">{order.buyer_phone}</p>
                              {order.buyer_email && <p className="mt-0.5 text-muted">{order.buyer_email}</p>}
                            </td>
                            <td data-label="Billets" className="px-4 py-3">{order.ticket_type_name} × {order.quantity}</td>
                            <td data-label="Montant" className="px-4 py-3 font-semibold">{money(order.total_amount, order.currency)}</td>
                            <td data-label="Paiement" className="px-4 py-3">
                              <p>{paymentLabels[order.payment_method] || order.payment_method}</p>
                              {order.payer_name && <p className="mt-1 text-muted">Titulaire : {order.payer_name}</p>}
                              {order.payer_phone && <p className="mt-0.5 text-muted">Compte payeur : {order.payer_phone}</p>}
                              {order.payment_reference && <p className="mt-1 text-muted">Ancienne référence : {order.payment_reference}</p>}
                              {order.payment_provider === "marzpay" && <p className="mt-1 font-semibold text-sky-700">MarzPay · {marzPayStatusLabels[order.provider_status || ""] || "Suivi automatique"}</p>}
                              {order.payment_provider === "marzpay" && order.provider_reference && <p className="mt-0.5 text-muted">Référence MarzPay : {order.provider_reference}</p>}
                              {order.payment_note && <p className="mt-1 text-muted">{order.payment_note}</p>}
                            </td>
                            <td data-label="Statut" className="px-4 py-3"><span className={`rounded-full px-2 py-1 ${order.payment_status === "paid" ? "bg-emerald-50 text-emerald-800" : order.payment_status === "payment_submitted" ? "bg-amber-50 text-amber-800" : "bg-surface-secondary text-muted"}`}>{order.payment_provider === "marzpay" && order.payment_status !== "paid"
                                ? (marzPayStatusLabels[order.provider_status || ""] || "Suivi MarzPay")
                                : (statusLabels[order.payment_status] || order.payment_status)}</span></td>
                            <td data-label="Actions" className="px-4 py-3">
                              <div className="flex flex-wrap gap-2">
                                {order.payment_provider !== "marzpay" && (order.payment_status === "payment_submitted" || (order.source === "manual" && order.payment_status === "pending_payment")) && (
                                  <>
                                    <button disabled={busy} onClick={() => void validatePayment(order)} className="inline-flex items-center gap-1 rounded-lg bg-foreground px-2.5 py-2 font-semibold text-background disabled:opacity-40"><Check size={13} /> Valider</button>
                                    <button disabled={busy} onClick={() => void rejectPayment(order.id)} className="inline-flex items-center gap-1 rounded-lg border border-border px-2.5 py-2 disabled:opacity-40"><XCircle size={13} /> Refuser</button>
                                  </>
                                )}
                                {order.payment_status === "paid" && (
                                  <>
                                    <button disabled={busy} onClick={() => void downloadTickets(order.id)} className="inline-flex items-center gap-1 rounded-lg border border-border px-2.5 py-2 disabled:opacity-40"><Download size={13} /> PDF billets</button>
                                    {order.buyer_email && (
                                      <button disabled={busy} onClick={() => void retryEmailDelivery(order)} className="inline-flex items-center gap-1 rounded-lg border border-border px-2.5 py-2 disabled:opacity-40">Renvoyer e-mail</button>
                                    )}
                                    {order.payment_provider !== "marzpay" ? (
                                      <button disabled={busy} onClick={() => void refundOrder(order)} className="inline-flex items-center gap-1 rounded-lg border border-border px-2.5 py-2 disabled:opacity-40">Rembourser</button>
                                    ) : (
                                      <span className="rounded-lg border border-amber-200 bg-amber-50 px-2.5 py-2 text-[10px] text-amber-900">Remboursement MarzPay à traiter hors plateforme</span>
                                    )}
                                  </>
                                )}
                              </div>
                            </td>
                          </tr>
                        ))}
                      </tbody>
                    </table>
                  </div>
                </div>
              )}
            </section>
          </>
        )}

        {showEventForm && event && (
          <div className="ticketingModalOverlay fixed inset-0 z-50 flex items-start justify-center overflow-y-auto bg-black/50 p-4">
            <form onSubmit={saveEvent} className="ticketingModalForm my-5 w-full max-w-2xl rounded-2xl border border-border bg-surface p-5 shadow-2xl sm:p-7">
              <div className="mb-6 flex items-start justify-between gap-3">
                <div>
                  <h2 className="text-xl font-semibold">Modifier l&apos;événement</h2>
                  <p className="mt-1 text-xs text-muted">Les modifications sont appliquées à la page publique. Les commandes déjà créées conservent leur montant initial.</p>
                </div>
                <button type="button" onClick={() => setShowEventForm(false)} className="rounded-lg border border-border px-3 py-1.5 text-xs">Fermer</button>
              </div>
              <div className="grid gap-4 sm:grid-cols-2">
                <label className="grid gap-1.5 text-xs font-semibold sm:col-span-2">Nom de l&apos;événement
                  <input required maxLength={180} value={eventForm.title} onChange={e => setEventForm(v => ({ ...v, title: e.target.value }))} className="rounded-xl border border-border bg-background px-3 py-3 text-sm font-normal" />
                </label>
                <label className="grid gap-1.5 text-xs font-semibold sm:col-span-2">Description
                  <textarea rows={3} maxLength={5000} value={eventForm.description} onChange={e => setEventForm(v => ({ ...v, description: e.target.value }))} className="rounded-xl border border-border bg-background px-3 py-3 text-sm font-normal" />
                </label>
                <label className="grid gap-1.5 text-xs font-semibold sm:col-span-2">Lieu
                  <input required maxLength={220} value={eventForm.venue} onChange={e => setEventForm(v => ({ ...v, venue: e.target.value }))} className="rounded-xl border border-border bg-background px-3 py-3 text-sm font-normal" />
                </label>
                <label className="grid gap-1.5 text-xs font-semibold">Début de l&apos;événement
                  <input required type="datetime-local" value={eventForm.starts_at} onChange={e => setEventForm(v => ({ ...v, starts_at: e.target.value }))} className="rounded-xl border border-border bg-background px-3 py-3 text-sm font-normal" />
                </label>
                <label className="grid gap-1.5 text-xs font-semibold">Fin (facultatif)
                  <input type="datetime-local" value={eventForm.ends_at} onChange={e => setEventForm(v => ({ ...v, ends_at: e.target.value }))} className="rounded-xl border border-border bg-background px-3 py-3 text-sm font-normal" />
                </label>
                <label className="grid gap-1.5 text-xs font-semibold">Ouverture des ventes
                  <input type="datetime-local" value={eventForm.sales_open_at} onChange={e => setEventForm(v => ({ ...v, sales_open_at: e.target.value }))} className="rounded-xl border border-border bg-background px-3 py-3 text-sm font-normal" />
                </label>
                <label className="grid gap-1.5 text-xs font-semibold">Clôture des ventes
                  <input type="datetime-local" value={eventForm.sales_close_at} onChange={e => setEventForm(v => ({ ...v, sales_close_at: e.target.value }))} className="rounded-xl border border-border bg-background px-3 py-3 text-sm font-normal" />
                </label>
                <label className="grid gap-1.5 text-xs font-semibold">Numéro Airtel Money
                  <input maxLength={24} value={eventForm.airtel_money_number} onChange={e => setEventForm(v => ({ ...v, airtel_money_number: e.target.value }))} className="rounded-xl border border-border bg-background px-3 py-3 text-sm font-normal" />
                </label>
                <label className="grid gap-1.5 text-xs font-semibold">Numéro Moov Money
                  <input maxLength={24} value={eventForm.moov_money_number} onChange={e => setEventForm(v => ({ ...v, moov_money_number: e.target.value }))} className="rounded-xl border border-border bg-background px-3 py-3 text-sm font-normal" />
                </label>
                <label className="grid gap-1.5 text-xs font-semibold sm:col-span-2">Consignes de paiement
                  <textarea rows={2} maxLength={2000} value={eventForm.payment_instructions} onChange={e => setEventForm(v => ({ ...v, payment_instructions: e.target.value }))} className="rounded-xl border border-border bg-background px-3 py-3 text-sm font-normal" />
                </label>
              </div>
              <div className="mt-6 flex justify-end gap-2">
                <button type="button" onClick={() => setShowEventForm(false)} className="rounded-xl border border-border px-4 py-2.5 text-xs font-semibold">Annuler</button>
                <button disabled={busy || !eventForm.title.trim() || !eventForm.venue.trim() || !eventForm.starts_at} className="inline-flex items-center gap-2 rounded-xl bg-foreground px-4 py-2.5 text-xs font-semibold text-background disabled:opacity-40">
                  {busy ? <LoaderCircle size={14} className="animate-spin" /> : <Check size={14} />} Enregistrer
                </button>
              </div>
            </form>
          </div>
        )}

        {showTypeForm && (
          <div className="ticketingModalOverlay fixed inset-0 z-50 flex items-center justify-center overflow-y-auto bg-black/50 p-4">
            <form onSubmit={createTicketType} className="ticketingModalForm w-full max-w-md rounded-2xl border border-border bg-surface p-5 shadow-2xl">
              <h2 className="text-lg font-semibold">{editingTicketTypeId ? "Modifier la catégorie" : "Nouvelle catégorie"}</h2>
              <div className="mt-4 grid gap-3">
                <label className="grid gap-1 text-xs font-semibold">Nom
                  <input required maxLength={100} disabled={!!editingTicketTypeId && editingTicketTypeOrderCount > 0} value={typeForm.name} onChange={e => setTypeForm(v => ({ ...v, name: e.target.value }))} placeholder="Standard, VIP…" className="rounded-xl border border-border bg-background px-3 py-3 text-sm font-normal disabled:opacity-60" />
                  {editingTicketTypeId && editingTicketTypeOrderCount > 0 && <span className="text-[10px] font-normal text-muted">Nom verrouillé : des commandes utilisent déjà cette catégorie.</span>}
                </label>
                <label className="grid gap-1 text-xs font-semibold">Description
                  <input maxLength={2000} value={typeForm.description} onChange={e => setTypeForm(v => ({ ...v, description: e.target.value }))} className="rounded-xl border border-border bg-background px-3 py-3 text-sm font-normal" />
                </label>
                <div className="grid grid-cols-2 gap-3">
                  <label className="grid gap-1 text-xs font-semibold">Prix (FCFA)
                    <input required type="number" min="0" value={typeForm.unit_price} onChange={e => setTypeForm(v => ({ ...v, unit_price: e.target.value }))} className="rounded-xl border border-border bg-background px-3 py-3 text-sm font-normal" />
                  </label>
                  <label className="grid gap-1 text-xs font-semibold">Quantité
                    <input required type="number" min="1" max="1000000" value={typeForm.quantity_total} onChange={e => setTypeForm(v => ({ ...v, quantity_total: e.target.value }))} className="rounded-xl border border-border bg-background px-3 py-3 text-sm font-normal" />
                  </label>
                </div>
              </div>
              <div className="mt-5 flex justify-end gap-2">
                <button type="button" onClick={() => { setShowTypeForm(false); setEditingTicketTypeId(null); setEditingTicketTypeOrderCount(0); }} className="rounded-xl border border-border px-4 py-2.5 text-xs font-semibold">Annuler</button>
                <button disabled={busy} className="rounded-xl bg-foreground px-4 py-2.5 text-xs font-semibold text-background disabled:opacity-40">{editingTicketTypeId ? "Enregistrer" : "Ajouter"}</button>
              </div>
            </form>
          </div>
        )}

        {showManualForm && (
          <div className="ticketingModalOverlay fixed inset-0 z-50 flex items-center justify-center overflow-y-auto bg-black/50 p-4">
            <form onSubmit={createManualSale} className="ticketingModalForm w-full max-w-md rounded-2xl border border-border bg-surface p-5 shadow-2xl">
              <h2 className="text-lg font-semibold">Enregistrer une vente</h2>
              <p className="mt-1 text-xs text-muted">Pour Airtel Money ou Moov Money, renseigne obligatoirement le nom du titulaire et le numéro du compte qui a payé. La vente reste à vérifier avant l&apos;émission des billets.</p>
              <div className="mt-4 grid gap-3">
                <label className="grid gap-1 text-xs font-semibold">Catégorie
                  <select required value={saleForm.ticket_type_id} onChange={e => setSaleForm(v => ({ ...v, ticket_type_id: e.target.value }))} className="rounded-xl border border-border bg-background px-3 py-3 text-sm font-normal">
                    {types.filter(type => type.is_active).map(type => <option key={type.id} value={type.id}>{type.name} — {money(type.unit_price, event?.currency || "XAF")}</option>)}
                  </select>
                </label>
                <div className="grid grid-cols-2 gap-3">
                  <label className="grid gap-1 text-xs font-semibold">Quantité
                    <input required type="number" min="1" max="8" value={saleForm.quantity} onChange={e => setSaleForm(v => ({ ...v, quantity: e.target.value }))} className="rounded-xl border border-border bg-background px-3 py-3 text-sm font-normal" />
                  </label>
                  <label className="grid gap-1 text-xs font-semibold">Paiement
                    <select value={saleForm.payment_method} onChange={e => setSaleForm(v => ({ ...v, payment_method: e.target.value as typeof v.payment_method }))} className="rounded-xl border border-border bg-background px-3 py-3 text-sm font-normal">
                      <option value="cash">Espèces</option><option value="airtel_money">Airtel Money</option><option value="moov_money">Moov Money</option><option value="other">Autre</option>
                    </select>
                  </label>
                </div>
                <label className="grid gap-1 text-xs font-semibold">Nom complet
                  <input required maxLength={160} value={saleForm.buyer_name} onChange={e => setSaleForm(v => ({ ...v, buyer_name: e.target.value }))} className="rounded-xl border border-border bg-background px-3 py-3 text-sm font-normal" />
                </label>
                <label className="grid gap-1 text-xs font-semibold">Téléphone du client (format +241…)
                  <input required type="tel" maxLength={16} pattern="\+[1-9][0-9]{7,14}" value={saleForm.buyer_phone} onChange={e => setSaleForm(v => ({ ...v, buyer_phone: e.target.value }))} placeholder="+24106000000" className="rounded-xl border border-border bg-background px-3 py-3 text-sm font-normal" />
                </label>
                <label className="grid gap-1 text-xs font-semibold">E-mail du client (facultatif)
                  <input type="email" maxLength={320} value={saleForm.buyer_email} onChange={e => setSaleForm(v => ({ ...v, buyer_email: e.target.value }))} placeholder="nom@exemple.com" className="rounded-xl border border-border bg-background px-3 py-3 text-sm font-normal" />
                </label>
                {(saleForm.payment_method === "airtel_money" || saleForm.payment_method === "moov_money") && (
                  <div className="grid gap-3 rounded-xl border border-border bg-surface-secondary p-3">
                    <p className="text-xs font-semibold">Coordonnées du compte qui a effectué le paiement</p>
                    <label className="grid gap-1 text-xs font-semibold">Nom du titulaire du compte
                      <input required minLength={2} maxLength={160} value={saleForm.payer_name} onChange={e => setSaleForm(v => ({ ...v, payer_name: e.target.value }))} placeholder="Nom associé au compte Mobile Money" className="rounded-xl border border-border bg-background px-3 py-3 text-sm font-normal" />
                    </label>
                    <label className="grid gap-1 text-xs font-semibold">Numéro du compte payeur
                      <input required type="tel" minLength={9} maxLength={16} pattern="\+[1-9][0-9]{7,14}" value={saleForm.payer_phone} onChange={e => setSaleForm(v => ({ ...v, payer_phone: e.target.value }))} placeholder="+24106000000" className="rounded-xl border border-border bg-background px-3 py-3 text-sm font-normal" />
                    </label>
                  </div>
                )}
                <label className="grid gap-1 text-xs font-semibold">Note interne (facultative)
                  <input maxLength={1000} value={saleForm.payment_note} onChange={e => setSaleForm(v => ({ ...v, payment_note: e.target.value }))} placeholder="Information utile pour l'équipe" className="rounded-xl border border-border bg-background px-3 py-3 text-sm font-normal" />
                </label>
              </div>
              <div className="mt-5 flex justify-end gap-2">
                <button type="button" onClick={() => setShowManualForm(false)} className="rounded-xl border border-border px-4 py-2.5 text-xs font-semibold">Annuler</button>
                <button disabled={busy} className="rounded-xl bg-foreground px-4 py-2.5 text-xs font-semibold text-background disabled:opacity-40">Enregistrer la vente</button>
              </div>
            </form>
          </div>
        )}
      </div>
    </main>
  );
}
