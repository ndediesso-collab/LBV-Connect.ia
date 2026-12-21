"use client";

import Link from "next/link";
import { useCallback, useEffect, useMemo, useState } from "react";
import { ArrowLeft, CircleDollarSign, Copy, Download, ExternalLink, LoaderCircle, Mail, Plus, RefreshCw, Wallet } from "lucide-react";
import { createClient } from "@/lib/supabase/client";
import styles from "../../mobile-responsive.module.css";

const API_URL = (process.env.NEXT_PUBLIC_API_URL || "https://lbv-connect-api.onrender.com").replace(/\/$/, "");

type Business = { id: string; name: string; currency: string; member_role?: string };
type Customer = { id: string; display_name: string; company_name?: string | null; status: string };
type Operation = {
  id: string; business_id: string; customer_id: string; reference: string;
  operation_type: string; title: string; description?: string | null; status: string;
  currency: string; total_amount: number; amount_paid: number; balance_due: number;
  payment_status?: string; occurred_at: string; created_at: string;
  source?: string; source_reference?: string; metadata?: Record<string, unknown>;
  customer?: { id: string; display_name: string; company_name?: string | null } | null;
};
type Payment = {
  id: string; operation_id: string; direction: string; amount: number;
  currency: string; payment_method: string; status: string;
  payment_reference?: string | null; note?: string | null; confirmed_at?: string | null;
  rejected_at?: string | null; rejection_reason?: string | null; created_at: string;
  source?: string; source_reference?: string | null;
};
type TicketOrder = {
  id: string; reference: string; buyer_name: string; buyer_phone: string;
  buyer_email?: string | null; payer_name?: string | null; payer_phone?: string | null;
  payment_method: string; payment_status: string; total_amount: number; currency: string;
};
type Document = {
  id: string; document_type: string; document_number: string; title: string;
  status: string; amount: number; currency: string; created_at: string;
};

function money(amount: number | string | null | undefined, currency: string) {
  const numeric = Number(amount || 0);
  return new Intl.NumberFormat("fr-GA", { maximumFractionDigits: 0 }).format(Number.isFinite(numeric) ? numeric : 0) + " " + currency;
}
function dateLabel(value?: string | null) {
  if (!value) return "—";
  const date = new Date(value);
  return Number.isNaN(date.getTime()) ? value : new Intl.DateTimeFormat("fr-GA", { dateStyle: "medium", timeStyle: "short" }).format(date);
}
const operationLabels: Record<string, string> = {
  sale: "Vente", rental: "Location", service: "Prestation", reservation: "Réservation", ticketing: "Billetterie", other: "Autre",
};
const statusLabels: Record<string, string> = {
  draft: "Brouillon", confirmed: "Confirmée", in_progress: "En cours", completed: "Terminée", cancelled: "Annulée",
};
const paymentStatusLabels: Record<string, string> = {
  unpaid: "Non réglée", partially_paid: "Partiellement réglée", paid: "Payée", refunded: "Remboursée", cancelled: "Annulée",
};
const methodLabels: Record<string, string> = {
  airtel_money: "Airtel Money", moov_money: "Moov Money", cash: "Espèces",
  bank_transfer: "Virement", card: "Carte bancaire", cheque: "Chèque", other: "Autre",
};

export default function OriaActivityOperationsPage() {
  const supabase = useMemo(() => createClient(), []);
  const [businesses, setBusinesses] = useState<Business[]>([]);
  const [businessId, setBusinessId] = useState("");
  const [customers, setCustomers] = useState<Customer[]>([]);
  const [operations, setOperations] = useState<Operation[]>([]);
  const [selected, setSelected] = useState<Operation | null>(null);
  const [payments, setPayments] = useState<Payment[]>([]);
  const [documents, setDocuments] = useState<Document[]>([]);
  const [ticketOrder, setTicketOrder] = useState<TicketOrder | null>(null);
  const [loading, setLoading] = useState(true);
  const [saving, setSaving] = useState(false);
  const [error, setError] = useState("");
  const [notice, setNotice] = useState("");
  const [showCreate, setShowCreate] = useState(false);
  const [filter, setFilter] = useState("all");
  const [search, setSearch] = useState("");
  const [operationForm, setOperationForm] = useState({
    customer_id: "", operation_type: "sale", title: "", description: "",
    item_type: "product", item_name: "", quantity: "1", unit_price: "",
  });
  const [paymentForm, setPaymentForm] = useState({
    amount: "", payment_method: "airtel_money", payment_reference: "", note: "",
  });
  const [confirmingPayment, setConfirmingPayment] = useState("");
  const [confirmFields, setConfirmFields] = useState({ payment_reference: "", note: "" });
  const [documentAccessUrl, setDocumentAccessUrl] = useState("");

  const api = useCallback(async <T,>(path: string, init: RequestInit = {}): Promise<T> => {
    const result = await supabase.auth.getSession();
    const session = result.data.session;
    if (!session || !session.access_token) throw new Error("Session ORIA expirée. Reconnecte-toi.");
    const headers = new Headers(init.headers);
    headers.set("Authorization", "Bearer " + session.access_token);
    if (init.body && !headers.has("Content-Type")) headers.set("Content-Type", "application/json");
    const response = await fetch(API_URL + path, { ...init, headers, cache: "no-store" });
    const payload = await response.json().catch(() => ({}));
    if (!response.ok) throw new Error(typeof payload.detail === "string" ? payload.detail : "Une erreur est survenue.");
    return payload as T;
  }, [supabase]);

  const loadOperations = useCallback(async (id: string, status = filter) => {
    if (!id) { setOperations([]); return; }
    const query = status === "all" ? "" : "?status=" + encodeURIComponent(status);
    const payload = await api<{ operations: Operation[] }>("/commerce/businesses/" + id + "/operations" + query);
    setOperations(Array.isArray(payload.operations) ? payload.operations : []);
  }, [api, filter]);

  const loadCustomers = useCallback(async (id: string) => {
    if (!id) { setCustomers([]); return; }
    const payload = await api<{ customers: Customer[] }>("/commerce/businesses/" + id + "/customers?limit=100&offset=0&status=customer");
    const customersPayload = Array.isArray(payload.customers) ? payload.customers : [];
    const prospectPayload = await api<{ customers: Customer[] }>("/commerce/businesses/" + id + "/customers?limit=100&offset=0&status=lead");
    const prospects = Array.isArray(prospectPayload.customers) ? prospectPayload.customers : [];
    setCustomers(customersPayload.concat(prospects));
  }, [api]);

  const loadDetails = useCallback(async (id: string, operationId: string) => {
    const [detail, paymentPayload, documentPayload] = await Promise.all([
      api<{ operation: Operation }>("/commerce/businesses/" + id + "/operations/" + operationId),
      api<{ payments: Payment[] }>("/commerce/businesses/" + id + "/operations/" + operationId + "/payments"),
      api<{ documents: Document[] }>("/commerce/businesses/" + id + "/operations/" + operationId + "/documents"),
    ]);
    const operation = detail.operation;
    setSelected(operation);
    setPayments(Array.isArray(paymentPayload.payments) ? paymentPayload.payments : []);
    setDocuments(Array.isArray(documentPayload.documents) ? documentPayload.documents : []);

    const metadata = operation.metadata || {};
    const eventId = typeof metadata.event_id === "string" ? metadata.event_id : "";
    const metadataOrderId = typeof metadata.ticket_order_id === "string" ? metadata.ticket_order_id : "";
    const sourceOrderId = (operation.source_reference || "").startsWith("ticket_order:")
      ? (operation.source_reference || "").slice("ticket_order:".length)
      : "";
    const orderId = metadataOrderId || sourceOrderId;
    if (operation.operation_type === "ticketing" && eventId && orderId) {
      try {
        const orderPayload = await api<{ orders: TicketOrder[] }>(`/commerce/events/${eventId}/orders`);
        setTicketOrder((orderPayload.orders || []).find(order => order.id === orderId) || null);
      } catch {
        setTicketOrder(null);
      }
    } else {
      setTicketOrder(null);
    }
  }, [api]);

  const reload = useCallback(async (id = businessId) => {
    if (!id) return;
    setError("");
    setLoading(true);
    try {
      await Promise.all([loadCustomers(id), loadOperations(id)]);
      if (selected && selected.business_id === id) await loadDetails(id, selected.id);
    } catch (err) {
      setError(err instanceof Error ? err.message : "Impossible de charger les opérations.");
    } finally {
      setLoading(false);
    }
  }, [businessId, selected, loadCustomers, loadOperations, loadDetails]);

  useEffect(() => {
    let active = true;
    void api<{ businesses: Business[] }>("/commerce/businesses").then(payload => {
      if (!active) return;
      const rows = Array.isArray(payload.businesses) ? payload.businesses : [];
      setBusinesses(rows);
      setBusinessId(rows[0] ? rows[0].id : "");
    }).catch(err => {
      if (active) setError(err instanceof Error ? err.message : "Impossible de charger les activités.");
    }).finally(() => { if (active) setLoading(false); });
    return () => { active = false; };
  }, [api]);

  useEffect(() => {
    if (!businessId) return;
    let active = true;
    Promise.resolve().then(() => Promise.all([
      loadCustomers(businessId),
      loadOperations(businessId, filter),
    ])).catch(err => {
      if (active) setError(err instanceof Error ? err.message : "Impossible de charger les opérations.");
    }).finally(() => {
      if (active) setLoading(false);
    });
    return () => { active = false; };
  }, [businessId, filter, loadCustomers, loadOperations]);

  const business = businesses.find(row => row.id === businessId);
  const canWrite = Boolean(business && business.member_role !== "reader");
  const filtered = operations.filter(row => {
    const term = search.trim().toLowerCase();
    if (!term) return true;
    return [row.reference, row.title, row.operation_type].some(value => String(value || "").toLowerCase().includes(term));
  });

  const createOperation = async () => {
    if (!businessId || !operationForm.customer_id || !operationForm.title.trim() || !operationForm.item_name.trim()) {
      setError("Sélectionne un client et renseigne l'objet de l'opération et sa première ligne.");
      return;
    }
    const quantity = Number(operationForm.quantity);
    const unitPrice = Number(operationForm.unit_price);
    if (!Number.isFinite(quantity) || quantity <= 0 || !Number.isSafeInteger(unitPrice) || unitPrice < 0) {
      setError("Vérifie la quantité et le prix unitaire.");
      return;
    }
    setSaving(true);
    setError("");
    try {
      const payload = await api<{ operation: Operation }>("/commerce/businesses/" + businessId + "/operations", {
        method: "POST",
        body: JSON.stringify({
          customer_id: operationForm.customer_id,
          operation_type: operationForm.operation_type,
          title: operationForm.title.trim(),
          description: operationForm.description.trim() || null,
          status: "confirmed",
          source: "manual",
          items: [{
            item_type: operationForm.item_type,
            name: operationForm.item_name.trim(),
            quantity,
            unit_price: unitPrice,
          }],
        }),
      });
      setShowCreate(false);
      setOperationForm({ customer_id: "", operation_type: "sale", title: "", description: "", item_type: "product", item_name: "", quantity: "1", unit_price: "" });
      await loadOperations(businessId);
      await loadDetails(businessId, payload.operation.id);
      setNotice("Opération enregistrée. Aucun encaissement n'est comptabilisé tant qu'un paiement n'a pas été confirmé.");
    } catch (err) {
      setError(err instanceof Error ? err.message : "Impossible d'enregistrer l'opération.");
    } finally {
      setSaving(false);
    }
  };

  const createPayment = async () => {
    if (!businessId || !selected) return;
    const amount = Number(paymentForm.amount);
    if (!Number.isSafeInteger(amount) || amount <= 0 || amount > Number(selected.balance_due)) {
      setError("Le montant doit être positif et ne pas dépasser le solde restant.");
      return;
    }
    setSaving(true);
    setError("");
    try {
      const mobile = paymentForm.payment_method === "airtel_money" || paymentForm.payment_method === "moov_money";
      await api("/commerce/businesses/" + businessId + "/operations/" + selected.id + "/payments", {
        method: "POST",
        body: JSON.stringify({
          direction: "payment",
          amount,
          payment_method: paymentForm.payment_method,
          status: mobile ? "submitted" : "pending",
          payment_reference: paymentForm.payment_reference.trim() || null,
          note: paymentForm.note.trim() || null,
          source: "manual",
        }),
      });
      setPaymentForm({ amount: "", payment_method: "airtel_money", payment_reference: "", note: "" });
      await loadDetails(businessId, selected.id);
      await loadOperations(businessId);
      setNotice("Versement enregistré en attente de vérification. Il n'est pas encore compté comme encaissé.");
    } catch (err) {
      setError(err instanceof Error ? err.message : "Impossible d'enregistrer le versement.");
    } finally {
      setSaving(false);
    }
  };

  const getTicketingOrderRoute = () => {
    if (!selected || selected.operation_type !== "ticketing") return null;
    const metadata = selected.metadata || {};
    const eventId = typeof metadata.event_id === "string" ? metadata.event_id : "";
    const metadataOrderId = typeof metadata.ticket_order_id === "string" ? metadata.ticket_order_id : "";
    const sourceOrderId = (selected.source_reference || "").startsWith("ticket_order:")
      ? (selected.source_reference || "").slice("ticket_order:".length)
      : "";
    const orderId = metadataOrderId || sourceOrderId;
    return eventId && orderId ? { eventId, orderId } : null;
  };

  const retryTicketDelivery = async () => {
    const route = getTicketingOrderRoute();
    if (!route || !selected) {
      setError("Lien entre cette opération et la commande de billetterie introuvable.");
      return;
    }
    setSaving(true);
    setError("");
    setNotice("");
    try {
      const result = await api<{ email_delivery?: { status: string; detail?: string } }>(
        `/commerce/events/${route.eventId}/orders/${route.orderId}/deliver-ticket`,
        { method: "POST" },
      );
      await loadDetails(businessId, selected.id);
      const status = result.email_delivery?.status;
      setNotice(status === "sent"
        ? "Billets QR et reçu renvoyés par e-mail au client."
        : status === "already_sent"
          ? "Les documents avaient déjà été envoyés par e-mail."
          : status === "no_recipient"
            ? "Aucun e-mail client n'est renseigné. Le client peut télécharger ses documents depuis son lien sécurisé."
            : status === "not_configured"
              ? "Le service e-mail Commerce n'est pas configuré. Les documents restent téléchargeables depuis le lien sécurisé."
              : "La relance e-mail a échoué. La commande reste payée et les documents sont téléchargeables.");
    } catch (err) {
      setError(err instanceof Error ? err.message : "Impossible de relancer les billets et le reçu.");
    } finally {
      setSaving(false);
    }
  };

  const confirmPayment = async (paymentId: string) => {
    if (!businessId || !selected) return;
    setSaving(true);
    setError("");
    try {
      if (selected.operation_type === "ticketing") {
        const metadata = selected.metadata || {};
        const eventId = typeof metadata.event_id === "string" ? metadata.event_id : "";
        const metadataOrderId = typeof metadata.ticket_order_id === "string" ? metadata.ticket_order_id : "";
        const sourceOrderId = (selected.source_reference || "").startsWith("ticket_order:")
          ? (selected.source_reference || "").slice("ticket_order:".length)
          : "";
        const orderId = metadataOrderId || sourceOrderId;
        if (!eventId || !orderId) {
          throw new Error("Lien entre cette opération et la commande de billetterie introuvable.");
        }
        const result = await api<{ email_delivery?: { status: string; detail?: string } }>(
          `/commerce/events/${eventId}/orders/${orderId}/validate-payment`,
          {
            method: "POST",
            body: JSON.stringify({
              payment_reference: confirmFields.payment_reference.trim() || null,
              note: confirmFields.note.trim() || "Paiement vérifié sur le compte marchand.",
            }),
          },
        );
        setConfirmingPayment("");
        setConfirmFields({ payment_reference: "", note: "" });
        setDocumentAccessUrl("");
        await loadDetails(businessId, selected.id);
        await loadOperations(businessId);
        const deliveryStatus = result.email_delivery?.status;
        setNotice(deliveryStatus === "sent"
          ? "Paiement confirmé : billets QR et reçu envoyés par e-mail au client."
          : deliveryStatus === "no_recipient"
            ? "Paiement confirmé : billets et reçu sont disponibles via le lien sécurisé de commande. Aucun e-mail client n'est renseigné."
            : deliveryStatus === "not_configured"
              ? "Paiement confirmé : billets et reçu sont disponibles via le lien sécurisé. L'e-mail Commerce n'est pas configuré."
              : "Paiement confirmé et billets émis. L'e-mail n'a pas abouti ; le client peut télécharger ses documents depuis son lien.");
        return;
      }

      const payload = await api<{ payment: { document?: { document_number?: string }; document_generation_pending?: boolean; document_access_url?: string } }>(
        "/commerce/businesses/" + businessId + "/payments/" + paymentId + "/confirm",
        {
          method: "POST",
          body: JSON.stringify({
            payment_reference: confirmFields.payment_reference.trim() || null,
            note: confirmFields.note.trim() || null,
          }),
        },
      );
      setConfirmingPayment("");
      setConfirmFields({ payment_reference: "", note: "" });
      if (payload.payment.document_access_url) {
        const path = payload.payment.document_access_url;
        const absoluteUrl = path.startsWith("https://") || path.startsWith("http://");
        setDocumentAccessUrl(absoluteUrl ? path : API_URL + (path.startsWith("/") ? path : "/" + path));
      } else {
        setDocumentAccessUrl("");
      }
      await loadDetails(businessId, selected.id);
      await loadOperations(businessId);
      setNotice(payload.payment.document_generation_pending
        ? "Paiement confirmé. Le reçu est enregistré, mais son PDF doit être généré lors du téléchargement."
        : "Paiement confirmé. Le reçu correspondant est disponible dans les documents.");
    } catch (err) {
      setError(err instanceof Error ? err.message : "Impossible de confirmer le paiement.");
    } finally {
      setSaving(false);
    }
  };

  const copyDocumentAccessUrl = async () => {
    if (!documentAccessUrl) return;
    try {
      if (!navigator.clipboard?.writeText) throw new Error("clipboard_unavailable");
      await navigator.clipboard.writeText(documentAccessUrl);
      setNotice("Lien sécurisé copié. Tu peux le transmettre au client.");
    } catch {
      setError("La copie automatique n'est pas disponible ici. Sélectionne le lien affiché puis copie-le manuellement.");
    }
  };

  const downloadDocument = async (documentId: string, filename: string) => {
    if (!businessId) return;
    setError("");
    try {
      const result = await supabase.auth.getSession();
      const token = result.data.session?.access_token;
      if (!token) throw new Error("Session ORIA expirée.");
      const response = await fetch(API_URL + "/commerce/businesses/" + businessId + "/documents/" + documentId + "/pdf", {
        headers: { Authorization: "Bearer " + token },
        cache: "no-store",
      });
      if (!response.ok) throw new Error("Le PDF n'est pas disponible.");
      const blob = await response.blob();
      const url = URL.createObjectURL(blob);
      const anchor = document.createElement("a");
      anchor.href = url;
      anchor.download = filename + ".pdf";
      document.body.appendChild(anchor);
      anchor.click();
      anchor.remove();
      URL.revokeObjectURL(url);
    } catch (err) {
      setError(err instanceof Error ? err.message : "Téléchargement indisponible.");
    }
  };

  const sendReceiptEmail = async (documentId: string) => {
    if (!businessId) return;
    setSaving(true);
    setError("");
    try {
      const payload = await api<{ delivery: { status: string; detail?: string; recipient?: string } }>(
        "/commerce/businesses/" + businessId + "/documents/" + documentId + "/send-email",
        { method: "POST", body: JSON.stringify({ recipient_email: null }) },
      );
      setNotice(payload.delivery.status === "sent" || payload.delivery.status === "already_sent"
        ? "E-mail envoyé ou déjà transmis au destinataire."
        : (payload.delivery.detail || "État de la livraison : " + payload.delivery.status));
    } catch (err) {
      setError(err instanceof Error ? err.message : "Échec de l'envoi du reçu.");
    } finally {
      setSaving(false);
    }
  };

  return (
    <main className={`${styles.operationsPage} min-h-screen bg-background text-foreground`}>
      <header className="operationsHeader sticky top-0 z-30 border-b border-border bg-background/90 backdrop-blur-xl">
        <div className="operationsHeaderInner mx-auto flex max-w-[1440px] items-center justify-between gap-3 px-4 py-3 sm:px-6">
          <div className="flex min-w-0 items-center gap-3">
            <Link href="/commerce" aria-label="Retour à ORIA Activité" className="grid size-9 shrink-0 place-items-center rounded-xl border border-border hover:bg-surface-secondary"><ArrowLeft size={17} /></Link>
            <div className="grid size-9 shrink-0 place-items-center rounded-xl bg-foreground text-background"><Wallet size={18} /></div>
            <div><p className="text-sm font-semibold">ORIA <span className="font-normal text-muted">/ Activité</span></p><p className="text-[11px] text-muted">Opérations commerciales et paiements</p></div>
          </div>
          <div className="flex items-center gap-2">
            <select aria-label="Activité sélectionnée" value={businessId} onChange={event => { setSelected(null); setPayments([]); setDocuments([]); setDocumentAccessUrl(""); setBusinessId(event.target.value); }} className="operationsBusinessSelect max-w-[180px] rounded-xl border border-border bg-surface px-3 py-2 text-xs font-semibold">
              {businesses.map(row => <option key={row.id} value={row.id}>{row.name}</option>)}
            </select>
          </div>
        </div>
      </header>

      <div className="mx-auto max-w-[1440px] px-4 py-6 sm:px-6 lg:py-8">
        {documentAccessUrl && <section className="mb-5 rounded-2xl border border-border bg-surface p-4 sm:p-5">
          <div className="flex items-start gap-3">
            <span className="grid size-9 shrink-0 place-items-center rounded-xl bg-surface-secondary"><ExternalLink size={17} /></span>
            <div className="min-w-0 flex-1">
              <h2 className="text-sm font-semibold">Lien sécurisé du reçu client</h2>
              <p className="mt-1 text-xs leading-5 text-muted">Le versement vient d’être confirmé. Tu peux transmettre ce lien au client pour qu’il consulte ou télécharge son reçu sans passer par l’Assistant.</p>
              <a href={documentAccessUrl} target="_blank" rel="noopener noreferrer" className="mt-2 block break-all text-xs underline underline-offset-2">{documentAccessUrl}</a>
              <div className="mt-3 flex flex-wrap gap-2">
                <button type="button" onClick={() => void copyDocumentAccessUrl()} className="inline-flex items-center gap-2 rounded-xl bg-foreground px-3 py-2 text-xs font-semibold text-background"><Copy size={14} /> Copier le lien</button>
                <a href={documentAccessUrl} target="_blank" rel="noopener noreferrer" className="inline-flex items-center gap-2 rounded-xl border border-border px-3 py-2 text-xs font-semibold"><ExternalLink size={14} /> Ouvrir le reçu</a>
                <button type="button" onClick={() => setDocumentAccessUrl("")} className="rounded-xl border border-border px-3 py-2 text-xs text-muted">Masquer</button>
              </div>
              <p className="mt-2 text-[10px] text-muted">Ce lien est privé : transmets-le uniquement au client concerné.</p>
            </div>
          </div>
        </section>}
        <div className="operationsPageActions mb-6 flex flex-wrap items-end justify-between gap-4">
          <div><p className="text-[11px] font-semibold uppercase tracking-[0.2em] text-muted">GESTION MANUELLE DISPONIBLE</p><h1 className="mt-2 text-2xl font-semibold tracking-tight sm:text-3xl">Opérations</h1><p className="mt-1 text-sm text-muted">Enregistre les ventes, locations, prestations et réservations. Les encaissements ne sont comptés qu&apos;après confirmation.</p></div>
          <div className="operationsPageActionButtons flex gap-2">
            <button type="button" onClick={() => void reload()} disabled={loading || !businessId} className="inline-flex items-center gap-2 rounded-xl border border-border px-3 py-2.5 text-xs font-semibold hover:bg-surface-secondary disabled:opacity-50"><RefreshCw size={14} /> Actualiser</button>
            {canWrite && <button type="button" onClick={() => setShowCreate(value => !value)} disabled={!customers.length} className="inline-flex items-center gap-2 rounded-xl bg-foreground px-3 py-2.5 text-xs font-semibold text-background disabled:opacity-50"><Plus size={15} /> Nouvelle opération</button>}
          </div>
        </div>

        {error && <div role="alert" className="mb-4 rounded-xl border border-red-300 bg-red-50 px-4 py-3 text-sm text-red-800">{error}</div>}
        {notice && <div role="status" className="mb-4 rounded-xl border border-border bg-surface px-4 py-3 text-sm text-muted-strong">{notice}</div>}

        {showCreate && <section className="mb-5 rounded-2xl border border-border bg-surface p-4 sm:p-5">
          <div className="mb-4 flex items-center justify-between"><h2 className="font-semibold">Créer une opération</h2><button type="button" onClick={() => setShowCreate(false)} className="text-xs text-muted">Fermer</button></div>
          <div className="grid gap-3 sm:grid-cols-2 xl:grid-cols-3">
            <label className="grid gap-1 text-xs font-medium">Client
              <select value={operationForm.customer_id} onChange={event => setOperationForm(prev => ({ ...prev, customer_id: event.target.value }))} className="rounded-xl border border-border bg-background px-3 py-2.5 text-sm">
                <option value="">Sélectionner un client</option>{customers.map(row => <option key={row.id} value={row.id}>{row.display_name}</option>)}
              </select>
            </label>
            <label className="grid gap-1 text-xs font-medium">Type d&apos;opération
              <select value={operationForm.operation_type} onChange={event => setOperationForm(prev => ({ ...prev, operation_type: event.target.value }))} className="rounded-xl border border-border bg-background px-3 py-2.5 text-sm">
                <option value="sale">Vente</option><option value="rental">Location</option><option value="service">Prestation</option><option value="reservation">Réservation</option><option value="other">Autre</option>
              </select>
            </label>
            <label className="grid gap-1 text-xs font-medium">Intitulé
              <input value={operationForm.title} onChange={event => setOperationForm(prev => ({ ...prev, title: event.target.value }))} maxLength={180} className="rounded-xl border border-border bg-background px-3 py-2.5 text-sm" placeholder="Ex. Location Toyota Corolla" />
            </label>
            <label className="grid gap-1 text-xs font-medium">Ligne catalogue / prestation
              <input value={operationForm.item_name} onChange={event => setOperationForm(prev => ({ ...prev, item_name: event.target.value }))} maxLength={180} className="rounded-xl border border-border bg-background px-3 py-2.5 text-sm" placeholder="Ex. Toyota Corolla — 3 jours" />
            </label>
            <label className="grid gap-1 text-xs font-medium">Type de ligne
              <select value={operationForm.item_type} onChange={event => setOperationForm(prev => ({ ...prev, item_type: event.target.value }))} className="rounded-xl border border-border bg-background px-3 py-2.5 text-sm">
                <option value="product">Produit</option><option value="service">Service</option><option value="rental">Location</option><option value="other">Autre</option>
              </select>
            </label>
            <label className="grid gap-1 text-xs font-medium">Description (facultatif)
              <input value={operationForm.description} onChange={event => setOperationForm(prev => ({ ...prev, description: event.target.value }))} maxLength={5000} className="rounded-xl border border-border bg-background px-3 py-2.5 text-sm" placeholder="Informations complémentaires" />
            </label>
            <label className="grid gap-1 text-xs font-medium">Quantité
              <input type="number" min="0.001" step="0.001" value={operationForm.quantity} onChange={event => setOperationForm(prev => ({ ...prev, quantity: event.target.value }))} className="rounded-xl border border-border bg-background px-3 py-2.5 text-sm" />
            </label>
            <label className="grid gap-1 text-xs font-medium">Prix unitaire ({business?.currency || "XAF"})
              <input type="number" min="0" step="1" value={operationForm.unit_price} onChange={event => setOperationForm(prev => ({ ...prev, unit_price: event.target.value }))} className="rounded-xl border border-border bg-background px-3 py-2.5 text-sm" />
            </label>
          </div>
          <div className="mt-4 flex justify-end"><button type="button" disabled={saving} onClick={() => void createOperation()} className="rounded-xl bg-foreground px-4 py-2.5 text-xs font-semibold text-background disabled:opacity-50">{saving ? "Enregistrement…" : "Enregistrer l'opération"}</button></div>
        </section>}

        <div className="grid gap-5 xl:grid-cols-[minmax(0,1.05fr)_minmax(0,1fr)]">
          <section className="rounded-2xl border border-border bg-surface p-4 sm:p-5">
            <div className="operationsFilters mb-4 flex flex-wrap gap-3">
              <input value={search} onChange={event => setSearch(event.target.value)} placeholder="Rechercher une opération" className="min-w-[160px] flex-1 rounded-xl border border-border bg-background px-3 py-2 text-sm" />
              <select value={filter} onChange={event => setFilter(event.target.value)} className="rounded-xl border border-border bg-background px-3 py-2 text-xs">
                <option value="all">Tous les statuts</option><option value="draft">Brouillon</option><option value="confirmed">Confirmées</option><option value="in_progress">En cours</option><option value="completed">Terminées</option><option value="cancelled">Annulées</option>
              </select>
            </div>
            {loading ? <div className="flex min-h-40 items-center justify-center gap-2 text-sm text-muted"><LoaderCircle size={16} className="animate-spin" /> Chargement…</div> :
              <div className="space-y-2">
                {filtered.map(row => <button key={row.id} type="button" onClick={() => void loadDetails(businessId, row.id).catch(err => setError(err instanceof Error ? err.message : "Impossible d'ouvrir l'opération."))} className={"w-full rounded-xl border p-3 text-left transition hover:bg-surface-secondary " + (selected?.id === row.id ? "border-foreground" : "border-border")}>
                  <div className="flex items-start justify-between gap-3"><div className="min-w-0"><p className="truncate text-sm font-semibold">{row.title}</p><p className="mt-1 text-[11px] text-muted">{row.reference} · {operationLabels[row.operation_type] || "Opération"} · {statusLabels[row.status] || row.status}</p></div><span className="shrink-0 text-sm font-semibold tabular-nums">{money(row.total_amount, row.currency)}</span></div>
                  <div className="mt-3 flex flex-wrap gap-3 text-[10px] text-muted"><span>{money(row.amount_paid, row.currency)} encaissés</span><span>{money(row.balance_due, row.currency)} restants</span><span>{paymentStatusLabels[row.payment_status || "unpaid"] || row.payment_status}</span></div>
                </button>)}
                {!filtered.length && <div className="rounded-xl bg-surface-secondary p-5 text-center text-sm text-muted">Aucune opération. Crée ta première opération pour commencer.</div>}
              </div>}
          </section>

          <section className="rounded-2xl border border-border bg-surface p-4 sm:p-5">
            {!selected ? <div className="grid min-h-64 place-items-center text-center text-sm text-muted"><div><CircleDollarSign size={28} className="mx-auto mb-3 opacity-60" /><p>Sélectionne une opération pour voir les paiements et les reçus.</p></div></div> : <>
              <div className="border-b border-border pb-4">
                <p className="text-[10px] font-semibold uppercase tracking-[0.16em] text-muted">{selected.reference}</p>
                <h2 className="mt-1 text-lg font-semibold">{selected.title}</h2>
                <p className="mt-1 text-xs text-muted">{operationLabels[selected.operation_type] || "Opération"} · {statusLabels[selected.status] || selected.status} · {dateLabel(selected.occurred_at)}</p>
                <div className="operationsSummaryGrid mt-4 grid grid-cols-3 gap-2">
                  <Mini label="Total" value={money(selected.total_amount, selected.currency)} />
                  <Mini label="Encaissé" value={money(selected.amount_paid, selected.currency)} />
                  <Mini label="Solde" value={money(selected.balance_due, selected.currency)} />
                </div>
              </div>

              {selected.operation_type === "ticketing" && <div className="mt-4 rounded-xl border border-amber-200 bg-amber-50 p-3 text-amber-950">
                <h3 className="text-xs font-bold">Identité du client et du payeur</h3>
                {ticketOrder ? <>
                  <p className="mt-3 text-[10px] font-semibold uppercase tracking-wide text-amber-900/70">Acheteur du billet</p>
                  <p className="mt-1 text-sm font-semibold">{ticketOrder.buyer_name}</p>
                  <p className="text-xs">{ticketOrder.buyer_phone}</p>
                  {ticketOrder.buyer_email && <p className="text-xs">{ticketOrder.buyer_email}</p>}
                  <div className="my-3 border-t border-amber-300/70" />
                  <p className="text-[10px] font-semibold uppercase tracking-wide text-amber-900/70">Titulaire du compte {methodLabels[ticketOrder.payment_method] || "Mobile Money"}</p>
                  <p className="mt-1 text-sm font-semibold">{ticketOrder.payer_name || "Non renseigné"}</p>
                  <p className="text-xs">{ticketOrder.payer_phone || "Non renseigné"}</p>
                  <p className="mt-2 text-xs font-semibold">Commande {ticketOrder.reference} · {paymentStatusLabels[ticketOrder.payment_status] || ticketOrder.payment_status}</p>
                </> : <p className="mt-2 text-xs">Chargement des coordonnées de commande ou commande introuvable.</p>}
              </div>}

              {selected.operation_type === "ticketing" && canWrite && ticketOrder?.payment_status === "paid" && (
                <button type="button" disabled={saving} onClick={() => void retryTicketDelivery()} className="mt-4 inline-flex w-full items-center justify-center gap-2 rounded-xl border border-border px-3 py-2.5 text-xs font-semibold disabled:opacity-50">
                  <Mail size={14} /> Renvoyer les billets et le reçu
                </button>
              )}

              {canWrite && selected.status !== "cancelled" && Number(selected.balance_due) > 0 && <div className="mt-4 rounded-xl border border-border p-3">
                <h3 className="text-sm font-semibold">Enregistrer un versement</h3>
                <p className="mt-1 text-[11px] text-muted">Le montant sera compté uniquement après confirmation par un membre autorisé.</p>
                <div className="mt-3 grid gap-2 sm:grid-cols-2">
                  <input type="number" min="1" max={selected.balance_due} value={paymentForm.amount} onChange={event => setPaymentForm(prev => ({ ...prev, amount: event.target.value }))} placeholder="Montant" className="rounded-xl border border-border bg-background px-3 py-2.5 text-sm" />
                  <select value={paymentForm.payment_method} onChange={event => setPaymentForm(prev => ({ ...prev, payment_method: event.target.value }))} className="rounded-xl border border-border bg-background px-3 py-2.5 text-sm">
                    <option value="airtel_money">Airtel Money</option><option value="moov_money">Moov Money</option><option value="cash">Espèces</option><option value="bank_transfer">Virement</option><option value="card">Carte</option><option value="cheque">Chèque</option><option value="other">Autre</option>
                  </select>
                  <input value={paymentForm.payment_reference} onChange={event => setPaymentForm(prev => ({ ...prev, payment_reference: event.target.value }))} placeholder="Référence (facultatif)" className="rounded-xl border border-border bg-background px-3 py-2.5 text-sm sm:col-span-2" />
                  <input value={paymentForm.note} onChange={event => setPaymentForm(prev => ({ ...prev, note: event.target.value }))} placeholder="Note (facultatif)" className="rounded-xl border border-border bg-background px-3 py-2.5 text-sm sm:col-span-2" />
                </div>
                <button type="button" disabled={saving} onClick={() => void createPayment()} className="mt-3 rounded-xl bg-foreground px-4 py-2.5 text-xs font-semibold text-background disabled:opacity-50">Enregistrer le versement</button>
              </div>}

              <div className="mt-5">
                <h3 className="text-sm font-semibold">Historique des paiements</h3>
                <div className="mt-2 space-y-2">
                  {payments.map(payment => <div key={payment.id} className="rounded-xl border border-border p-3">
                    <div className="flex flex-wrap items-center justify-between gap-2"><div><p className="text-sm font-semibold">{money(payment.amount, payment.currency)} · {methodLabels[payment.payment_method] || payment.payment_method}</p><p className="mt-1 text-[10px] text-muted">{payment.direction === "refund" ? "Remboursement" : payment.status === "confirmed" ? "Confirmé" : payment.status === "submitted" ? "Soumis" : payment.status === "rejected" ? "Rejeté" : "En attente"} · {dateLabel(payment.created_at)}</p></div>
                      {canWrite && payment.direction === "payment" && ["pending", "submitted"].includes(payment.status) && <button type="button" onClick={() => { setConfirmingPayment(payment.id); setConfirmFields({ payment_reference: payment.payment_reference || "", note: "" }); }} className="rounded-lg border border-border px-3 py-2 text-[11px] font-semibold hover:bg-surface-secondary">Confirmer</button>}
                    </div>
                    {payment.payment_reference && <p className="mt-2 text-[11px] text-muted">Référence : {payment.payment_reference}</p>}
                    {confirmingPayment === payment.id && <div className="mt-3 grid gap-2 border-t border-border pt-3">
                      <input value={confirmFields.payment_reference} onChange={event => setConfirmFields(prev => ({ ...prev, payment_reference: event.target.value }))} placeholder="Référence vérifiée" className="rounded-lg border border-border bg-background px-3 py-2 text-xs" />
                      <input value={confirmFields.note} onChange={event => setConfirmFields(prev => ({ ...prev, note: event.target.value }))} placeholder="Note de confirmation (facultatif)" className="rounded-lg border border-border bg-background px-3 py-2 text-xs" />
                      <div className="flex justify-end gap-2"><button type="button" onClick={() => setConfirmingPayment("")} className="rounded-lg border border-border px-3 py-2 text-xs">Annuler</button><button type="button" disabled={saving} onClick={() => void confirmPayment(payment.id)} className="rounded-lg bg-foreground px-3 py-2 text-xs font-semibold text-background disabled:opacity-50">Valider l&apos;encaissement</button></div>
                    </div>}
                  </div>)}
                  {!payments.length && <p className="text-xs text-muted">Aucun versement enregistré.</p>}
                </div>
              </div>

              <div className="mt-5 border-t border-border pt-4">
                <h3 className="text-sm font-semibold">Reçus et documents</h3>
                <div className="mt-2 space-y-2">
                  {documents.map(doc => <div key={doc.id} className="flex flex-wrap items-center justify-between gap-3 rounded-xl border border-border p-3">
                    <div className="min-w-0"><p className="truncate text-xs font-semibold">{doc.document_number}</p><p className="mt-1 text-[10px] text-muted">{doc.title} · {money(doc.amount, doc.currency)}</p></div>
                    <div className="flex flex-wrap gap-2">
                      <button type="button" onClick={() => void downloadDocument(doc.id, doc.document_number)} className="inline-flex items-center gap-1 rounded-lg border border-border px-2.5 py-2 text-[10px] font-semibold"><Download size={13} /> PDF</button>
                      {canWrite && <button type="button" disabled={saving} onClick={() => void sendReceiptEmail(doc.id)} className="inline-flex items-center gap-1 rounded-lg border border-border px-2.5 py-2 text-[10px] font-semibold disabled:opacity-50"><Mail size={13} /> E-mail</button>}
                    </div>
                  </div>)}
                  {!documents.length && <p className="text-xs text-muted">Le reçu sera créé lorsqu&apos;un versement sera confirmé.</p>}
                </div>
              </div>
            </>}
          </section>
        </div>
      </div>
    </main>
  );
}

function Mini({ label, value }: { label: string; value: string }) {
  return <div className="rounded-xl bg-surface-secondary p-3"><p className="text-[10px] text-muted">{label}</p><p className="mt-1 text-sm font-semibold tabular-nums">{value}</p></div>;
}
