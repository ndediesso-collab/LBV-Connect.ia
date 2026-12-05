"use client";

import Link from "next/link";
import { useCallback, useEffect, useMemo, useState, type FormEvent } from "react";
import { useRouter } from "next/navigation";
import {
  ArrowLeft, CheckCircle2, Download, FileText, LoaderCircle, Plus, RefreshCw,
  Wallet, XCircle,
} from "lucide-react";
import { createClient } from "@/lib/supabase/client";

const API_URL = (process.env.NEXT_PUBLIC_API_URL || "https://lbv-connect-api.onrender.com").replace(/\/$/, "");

type Business = { id: string; name: string; currency: string; member_role?: string };
type Customer = { id: string; display_name: string; status: string };
type Operation = {
  id: string;
  reference: string;
  customer_id: string;
  customer_name?: string;
  operation_type: string;
  title: string;
  status: string;
  currency: string;
  total_amount: number;
  occurred_at: string;
  amount_paid?: number;
  balance_due?: number;
};
type Payment = {
  id: string;
  direction: "payment" | "refund";
  amount: number;
  currency: string;
  payment_method: string;
  status: string;
  payment_reference?: string | null;
  created_at?: string;
  confirmed_at?: string | null;
  note?: string | null;
};
type Document = {
  id: string;
  document_type: string;
  document_number: string;
  status: string;
  payment_id?: string | null;
  created_at?: string;
};
type OperationDetail = Operation & { items?: Array<{ name: string; quantity: number; unit_price: number; line_total: number }> };

const TYPE_LABELS: Record<string, string> = {
  sale: "Vente", rental: "Location", service: "Prestation",
  reservation: "Réservation", ticketing: "Billetterie", other: "Autre",
};
const STATUS_LABELS: Record<string, string> = {
  draft: "Brouillon", confirmed: "Confirmée", in_progress: "En cours",
  completed: "Terminée", cancelled: "Annulée",
};
const PAYMENT_LABELS: Record<string, string> = {
  airtel_money: "Airtel Money", moov_money: "Moov Money", cash: "Espèces",
  bank_transfer: "Virement", card: "Carte", cheque: "Chèque", other: "Autre",
};

function money(value: number | string | null | undefined, currency: string) {
  const amount = Number(value ?? 0);
  return Number.isFinite(amount)
    ? new Intl.NumberFormat("fr-GA", { maximumFractionDigits: 0 }).format(amount) + " " + currency
    : "—";
}
function dateLabel(value?: string | null) {
  if (!value) return "—";
  const parsed = new Date(value);
  return Number.isNaN(parsed.getTime())
    ? value
    : new Intl.DateTimeFormat("fr-GA", { dateStyle: "medium", timeStyle: "short" }).format(parsed);
}

export default function ActivityOperationsPage() {
  const router = useRouter();
  const supabase = useMemo(() => createClient(), []);
  const [businesses, setBusinesses] = useState<Business[]>([]);
  const [businessId, setBusinessId] = useState("");
  const [customers, setCustomers] = useState<Customer[]>([]);
  const [operations, setOperations] = useState<Operation[]>([]);
  const [selectedId, setSelectedId] = useState("");
  const [detail, setDetail] = useState<OperationDetail | null>(null);
  const [payments, setPayments] = useState<Payment[]>([]);
  const [documents, setDocuments] = useState<Document[]>([]);
  const [loading, setLoading] = useState(true);
  const [busy, setBusy] = useState(false);
  const [showCreate, setShowCreate] = useState(false);
  const [error, setError] = useState("");
  const [notice, setNotice] = useState("");
  const [operationForm, setOperationForm] = useState({
    customer_id: "", operation_type: "sale", title: "", description: "",
    item_name: "", quantity: "1", unit_price: "0",
  });
  const [paymentForm, setPaymentForm] = useState({
    amount: "", payment_method: "airtel_money", payment_reference: "", note: "",
  });

  const api = useCallback(async <T,>(path: string, init: RequestInit = {}): Promise<T> => {
    const { data: { session } } = await supabase.auth.getSession();
    if (!session?.access_token) throw new Error("Session ORIA expirée. Reconnecte-toi.");
    const headers = new Headers(init.headers);
    headers.set("Content-Type", "application/json");
    headers.set("Authorization", `Bearer ${session.access_token}`);
    const response = await fetch(API_URL + path, { ...init, headers, cache: "no-store" });
    const payload = await response.json().catch(() => ({}));
    if (!response.ok) throw new Error(typeof payload.detail === "string" ? payload.detail : "Une erreur est survenue.");
    return payload as T;
  }, [supabase]);

  const loadBusinesses = useCallback(async () => {
    const payload = await api<{ businesses: Business[] }>("/commerce/activities");
    const rows = Array.isArray(payload.businesses) ? payload.businesses : [];
    setBusinesses(rows);
    setBusinessId(current => rows.some(item => item.id === current) ? current : rows[0]?.id || "");
  }, [api]);

  const loadOperations = useCallback(async () => {
    if (!businessId) { setOperations([]); setSelectedId(""); return; }
    const payload = await api<{ operations: Operation[] }>(
      `/commerce/businesses/${businessId}/operations?limit=100&offset=0`,
    );
    const rows = Array.isArray(payload.operations) ? payload.operations : [];
    setOperations(rows);
    setSelectedId(current => rows.some(item => item.id === current) ? current : rows[0]?.id || "");
  }, [api, businessId]);

  const loadCustomers = useCallback(async () => {
    if (!businessId) { setCustomers([]); return; }
    const payload = await api<{ customers: Customer[] }>(
      `/commerce/businesses/${businessId}/customers?limit=100&offset=0&status=customer`,
    );
    const rows = Array.isArray(payload.customers) ? payload.customers : [];
    setCustomers(rows);
    setOperationForm(current => ({
      ...current,
      customer_id: rows.some(item => item.id === current.customer_id) ? current.customer_id : rows[0]?.id || "",
    }));
  }, [api, businessId]);

  const loadDetail = useCallback(async (operationId: string) => {
    if (!businessId || !operationId) {
      setDetail(null); setPayments([]); setDocuments([]);
      return;
    }
    const [operationPayload, paymentPayload, documentPayload] = await Promise.all([
      api<{ operation: OperationDetail }>(`/commerce/businesses/${businessId}/operations/${operationId}`),
      api<{ payments: Payment[] }>(`/commerce/businesses/${businessId}/operations/${operationId}/payments`),
      api<{ documents: Document[] }>(`/commerce/businesses/${businessId}/operations/${operationId}/documents`),
    ]);
    setDetail(operationPayload.operation);
    setPayments(Array.isArray(paymentPayload.payments) ? paymentPayload.payments : []);
    setDocuments(Array.isArray(documentPayload.documents) ? documentPayload.documents : []);
  }, [api, businessId]);

  const refresh = useCallback(async () => {
    if (!businessId) return;
    setError("");
    await Promise.all([loadOperations(), loadCustomers()]);
  }, [businessId, loadCustomers, loadOperations]);

  useEffect(() => {
    let active = true;
    void Promise.resolve().then(loadBusinesses)
      .catch(err => { if (active) setError(err instanceof Error ? err.message : "Impossible de charger les activités."); })
      .finally(() => { if (active) setLoading(false); });
    return () => { active = false; };
  }, [loadBusinesses]);

  useEffect(() => {
    if (!businessId) return;
    let active = true;
    void Promise.resolve().then(refresh).catch(err => {
      if (active) setError(err instanceof Error ? err.message : "Impossible de charger les opérations.");
    });
    return () => { active = false; };
  }, [businessId, refresh]);

  useEffect(() => {
    if (!selectedId) { setDetail(null); setPayments([]); setDocuments([]); return; }
    let active = true;
    void Promise.resolve().then(() => loadDetail(selectedId)).catch(err => {
      if (active) setError(err instanceof Error ? err.message : "Impossible de charger le détail de l'opération.");
    });
    return () => { active = false; };
  }, [loadDetail, selectedId]);

  const selectedBusiness = businesses.find(item => item.id === businessId) || null;
  const canWrite = Boolean(selectedBusiness?.member_role && selectedBusiness.member_role !== "reader");
  const balance = detail?.balance_due ?? Math.max(
    0,
    Number(detail?.total_amount || 0) - payments
      .filter(item => item.status === "confirmed")
      .reduce((sum, item) => sum + (item.direction === "refund" ? -Number(item.amount) : Number(item.amount)), 0),
  );

  async function createOperation(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    if (!businessId || !canWrite) return;
    setBusy(true); setError(""); setNotice("");
    try {
      if (!operationForm.customer_id) throw new Error("Ajoute d'abord une fiche client.");
      await api(`/commerce/businesses/${businessId}/operations`, {
        method: "POST",
        body: JSON.stringify({
          customer_id: operationForm.customer_id,
          operation_type: operationForm.operation_type,
          title: operationForm.title.trim(),
          description: operationForm.description.trim() || null,
          status: "confirmed",
          source: "manual",
          occurred_at: new Date().toISOString(),
          items: [{
            item_type: operationForm.operation_type === "rental" ? "rental" : operationForm.operation_type === "service" ? "service" : "product",
            name: operationForm.item_name.trim() || operationForm.title.trim(),
            quantity: Number(operationForm.quantity),
            unit_price: Number(operationForm.unit_price),
          }],
        }),
      });
      setShowCreate(false);
      setOperationForm(current => ({
        ...current, title: "", description: "", item_name: "", quantity: "1", unit_price: "0",
      }));
      setNotice("Opération créée. Aucun encaissement n'est comptabilisé avant confirmation d'un paiement.");
      await loadOperations();
    } catch (err) {
      setError(err instanceof Error ? err.message : "Impossible de créer l'opération.");
    } finally { setBusy(false); }
  }

  async function createPayment(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    if (!businessId || !detail || !canWrite) return;
    setBusy(true); setError(""); setNotice("");
    try {
      await api(`/commerce/businesses/${businessId}/operations/${detail.id}/payments`, {
        method: "POST",
        body: JSON.stringify({
          amount: Number(paymentForm.amount),
          payment_method: paymentForm.payment_method,
          status: "pending",
          payment_reference: paymentForm.payment_reference.trim() || null,
          note: paymentForm.note.trim() || null,
          direction: "payment",
          source: "manual",
        }),
      });
      setPaymentForm({ amount: "", payment_method: "airtel_money", payment_reference: "", note: "" });
      setNotice("Versement enregistré en attente. Confirme-le uniquement après avoir vérifié la réception réelle.");
      await loadDetail(detail.id);
      await loadOperations();
    } catch (err) {
      setError(err instanceof Error ? err.message : "Impossible d'enregistrer le versement.");
    } finally { setBusy(false); }
  }

  async function confirmPayment(payment: Payment) {
    if (!businessId || !canWrite) return;
    if (!window.confirm("Confirmer cet encaissement après vérification réelle du transfert ?")) return;
    setBusy(true); setError(""); setNotice("");
    try {
      const note = window.prompt("Note de vérification (facultatif) :") || "";
      await api(`/commerce/businesses/${businessId}/payments/${payment.id}/confirm`, {
        method: "POST",
        body: JSON.stringify({ payment_reference: payment.payment_reference || null, note: note.trim() || null }),
      });
      setNotice("Encaissement confirmé. Le reçu correspondant est maintenant disponible.");
      await loadDetail(detail!.id);
      await loadOperations();
    } catch (err) {
      setError(err instanceof Error ? err.message : "Impossible de confirmer l'encaissement.");
    } finally { setBusy(false); }
  }

  async function rejectPayment(payment: Payment) {
    if (!businessId || !canWrite) return;
    const reason = window.prompt("Motif du rejet :") || "";
    if (!reason.trim()) return;
    setBusy(true); setError(""); setNotice("");
    try {
      await api(`/commerce/businesses/${businessId}/payments/${payment.id}/reject`, {
        method: "POST", body: JSON.stringify({ reason: reason.trim() }),
      });
      setNotice("Versement rejeté. Il ne compte pas dans les encaissements.");
      await loadDetail(detail!.id);
      await loadOperations();
    } catch (err) {
      setError(err instanceof Error ? err.message : "Impossible de rejeter ce versement.");
    } finally { setBusy(false); }
  }

  async function downloadDocument(document: Document) {
    if (!businessId) return;
    setBusy(true); setError("");
    try {
      const { data: { session } } = await supabase.auth.getSession();
      if (!session?.access_token) throw new Error("Session ORIA expirée.");
      const response = await fetch(
        `${API_URL}/commerce/businesses/${businessId}/documents/${document.id}/pdf`,
        { headers: { Authorization: `Bearer ${session.access_token}` }, cache: "no-store" },
      );
      if (!response.ok) {
        const payload = await response.json().catch(() => ({}));
        throw new Error(payload.detail || "Téléchargement impossible.");
      }
      const blob = await response.blob();
      const url = URL.createObjectURL(blob);
      const anchor = window.document.createElement("a");
      anchor.href = url;
      anchor.download = (document.document_number || "recu-oria") + ".pdf";
      window.document.body.appendChild(anchor);
      anchor.click();
      anchor.remove();
      URL.revokeObjectURL(url);
    } catch (err) {
      setError(err instanceof Error ? err.message : "Impossible de télécharger ce document.");
    } finally { setBusy(false); }
  }

  async function emailDocument(document: Document) {
    if (!businessId) return;
    const recipient_email = window.prompt("Adresse e-mail du client (laisser vide pour utiliser celle de sa fiche) :") || null;
    setBusy(true); setError(""); setNotice("");
    try {
      const result = await api<{ delivery: { status: string; detail?: string } }>(
        `/commerce/businesses/${businessId}/documents/${document.id}/send-email`,
        { method: "POST", body: JSON.stringify({ recipient_email }) },
      );
      setNotice(result.delivery?.status === "sent" ? "Reçu envoyé par e-mail." : result.delivery?.detail || "L'envoi e-mail n'a pas abouti.");
    } catch (err) {
      setError(err instanceof Error ? err.message : "Impossible d'envoyer le reçu.");
    } finally { setBusy(false); }
  }

  if (loading) {
    return <main className="grid min-h-screen place-items-center text-muted"><LoaderCircle className="animate-spin" size={24} /></main>;
  }

  return (
    <main className="min-h-screen bg-background px-4 py-6 text-foreground sm:px-6 lg:px-8">
      <div className="mx-auto max-w-7xl">
        <Link href="/commerce" className="inline-flex items-center gap-2 text-sm text-muted hover:text-foreground"><ArrowLeft size={16} /> Retour à l&apos;activité</Link>
        <header className="mt-5 flex flex-wrap items-end justify-between gap-4">
          <div>
            <p className="text-xs font-semibold uppercase tracking-[0.15em] text-muted">ORIA Activité</p>
            <h1 className="mt-1 text-2xl font-semibold tracking-tight sm:text-3xl">Opérations, paiements et reçus</h1>
            <p className="mt-2 max-w-2xl text-sm leading-6 text-muted">Enregistre les ventes, locations et prestations. Chaque encaissement reste en attente jusqu&apos;à sa confirmation réelle.</p>
          </div>
          <div className="flex flex-wrap gap-2">
            <button type="button" onClick={() => void refresh()} disabled={!businessId || busy} className="inline-flex items-center gap-2 rounded-xl border border-border px-3 py-2.5 text-xs font-semibold"><RefreshCw size={14} /> Actualiser</button>
            <button type="button" onClick={() => setShowCreate(true)} disabled={!businessId || !canWrite || busy} className="inline-flex items-center gap-2 rounded-xl bg-foreground px-3 py-2.5 text-xs font-semibold text-background disabled:opacity-40"><Plus size={14} /> Nouvelle opération</button>
          </div>
        </header>

        <div className="mt-5 flex flex-wrap items-center gap-3 rounded-2xl border border-border bg-surface p-4">
          <label className="grid min-w-[220px] flex-1 gap-1 text-[10px] font-semibold text-muted">Activité sélectionnée
            <select value={businessId} onChange={event => { setBusinessId(event.target.value); setSelectedId(""); }} className="rounded-xl border border-border bg-background px-3 py-2.5 text-sm text-foreground">
              {businesses.map(item => <option key={item.id} value={item.id}>{item.name}</option>)}
            </select>
          </label>
          {selectedBusiness && <span className="rounded-full border border-border px-3 py-2 text-[10px] text-muted">{selectedBusiness.currency} · {selectedBusiness.member_role || "membre"}</span>}
        </div>

        {error && <div role="alert" className="mt-4 rounded-xl border border-red-300 bg-red-50 px-4 py-3 text-sm text-red-800">{error}</div>}
        {notice && <div role="status" className="mt-4 rounded-xl border border-border bg-surface-secondary px-4 py-3 text-sm">{notice}</div>}

        {!businessId ? (
          <section className="mt-6 rounded-2xl border border-dashed border-border bg-surface p-8 text-center">
            <h2 className="font-semibold">Aucune activité enregistrée</h2>
            <p className="mt-2 text-sm text-muted">Crée d&apos;abord ton activité et ajoute au moins un client.</p>
            <Link href="/commerce" className="mt-4 inline-flex rounded-xl bg-foreground px-4 py-2.5 text-xs font-semibold text-background">Créer mon activité</Link>
          </section>
        ) : (
          <div className="mt-5 grid gap-4 xl:grid-cols-[minmax(0,0.9fr)_minmax(0,1.1fr)]">
            <section className="overflow-hidden rounded-2xl border border-border bg-surface">
              <div className="flex items-center justify-between border-b border-border px-4 py-3">
                <div><h2 className="text-sm font-semibold">Registre des opérations</h2><p className="mt-1 text-[10px] text-muted">{operations.length} opération(s) chargée(s)</p></div>
                <Wallet size={17} className="text-muted" />
              </div>
              <div className="max-h-[720px] divide-y divide-border overflow-y-auto">
                {operations.map(operation => (
                  <button type="button" key={operation.id} onClick={() => setSelectedId(operation.id)} className={`w-full p-4 text-left transition hover:bg-surface-secondary ${selectedId === operation.id ? "bg-surface-secondary" : ""}`}>
                    <div className="flex items-start justify-between gap-3">
                      <div className="min-w-0"><p className="truncate text-sm font-semibold">{operation.title}</p><p className="mt-1 truncate text-[11px] text-muted">{operation.reference} · {TYPE_LABELS[operation.operation_type] || operation.operation_type}</p></div>
                      <span className="shrink-0 rounded-full border border-border px-2 py-1 text-[9px] text-muted">{STATUS_LABELS[operation.status] || operation.status}</span>
                    </div>
                    <div className="mt-3 flex items-center justify-between gap-2"><span className="text-[10px] text-muted">{dateLabel(operation.occurred_at)}</span><strong className="text-sm tabular-nums">{money(operation.total_amount, operation.currency || selectedBusiness?.currency || "XAF")}</strong></div>
                    {operation.balance_due !== undefined && <p className="mt-1 text-[10px] text-muted">Reste : {money(operation.balance_due, operation.currency || "XAF")}</p>}
                  </button>
                ))}
                {operations.length === 0 && <div className="px-5 py-12 text-center"><p className="text-sm font-medium">Aucune opération</p><p className="mt-2 text-xs text-muted">Crée ta première vente, location ou prestation.</p></div>}
              </div>
            </section>

            <section className="min-w-0 rounded-2xl border border-border bg-surface p-4 sm:p-5">
              {!detail ? (
                <div className="grid min-h-[300px] place-items-center text-center text-sm text-muted">Sélectionne une opération pour consulter ses paiements et documents.</div>
              ) : (
                <>
                  <div className="flex flex-wrap items-start justify-between gap-3 border-b border-border pb-4">
                    <div><p className="text-[10px] font-semibold uppercase tracking-[0.12em] text-muted">Dossier commercial</p><h2 className="mt-1 text-xl font-semibold">{detail.title}</h2><p className="mt-1 text-xs text-muted">{detail.reference} · {TYPE_LABELS[detail.operation_type] || detail.operation_type}</p></div>
                    <span className="rounded-full border border-border px-3 py-1.5 text-[10px] font-semibold">{STATUS_LABELS[detail.status] || detail.status}</span>
                  </div>
                  <div className="mt-4 grid grid-cols-2 gap-2 sm:grid-cols-3">
                    <div className="rounded-xl bg-surface-secondary p-3"><p className="text-[10px] text-muted">Montant total</p><p className="mt-1 text-lg font-semibold tabular-nums">{money(detail.total_amount, detail.currency)}</p></div>
                    <div className="rounded-xl bg-surface-secondary p-3"><p className="text-[10px] text-muted">Encaissements nets confirmés</p><p className="mt-1 text-lg font-semibold tabular-nums">{money(Number(detail.total_amount || 0) - balance, detail.currency)}</p></div>
                    <div className="rounded-xl bg-surface-secondary p-3 col-span-2 sm:col-span-1"><p className="text-[10px] text-muted">Solde restant</p><p className="mt-1 text-lg font-semibold tabular-nums">{money(balance, detail.currency)}</p></div>
                  </div>

                  {detail.items && detail.items.length > 0 && <div className="mt-4"><h3 className="text-xs font-semibold">Détail de l&apos;opération</h3><div className="mt-2 divide-y divide-border rounded-xl border border-border">{detail.items.map((item, index) => <div key={index} className="flex justify-between gap-3 p-3 text-xs"><span>{item.name} · {item.quantity} × {money(item.unit_price, detail.currency)}</span><strong>{money(item.line_total, detail.currency)}</strong></div>)}</div></div>}

                  <div className="mt-6">
                    <div className="flex items-center justify-between gap-3"><h3 className="text-sm font-semibold">Versements</h3><span className="text-[10px] text-muted">Confirmation manuelle</span></div>
                    <div className="mt-3 divide-y divide-border rounded-xl border border-border">
                      {payments.map(payment => (
                        <div key={payment.id} className="p-3">
                          <div className="flex flex-wrap items-center justify-between gap-2"><div><p className="text-sm font-semibold">{money(payment.amount, payment.currency)} · {PAYMENT_LABELS[payment.payment_method] || payment.payment_method}</p><p className="mt-1 text-[10px] text-muted">{payment.direction === "refund" ? "Remboursement" : "Versement"} · {dateLabel(payment.confirmed_at || payment.created_at)}</p></div><span className="rounded-full border border-border px-2 py-1 text-[9px]">{payment.status === "confirmed" ? "Confirmé" : payment.status === "rejected" ? "Rejeté" : "À vérifier"}</span></div>
                          {payment.status !== "confirmed" && payment.status !== "rejected" && payment.direction === "payment" && canWrite && <div className="mt-3 flex flex-wrap gap-2"><button type="button" disabled={busy} onClick={() => void confirmPayment(payment)} className="inline-flex items-center gap-1 rounded-lg bg-foreground px-3 py-2 text-[10px] font-semibold text-background disabled:opacity-40"><CheckCircle2 size={13} /> Confirmer encaissé</button><button type="button" disabled={busy} onClick={() => void rejectPayment(payment)} className="inline-flex items-center gap-1 rounded-lg border border-border px-3 py-2 text-[10px] disabled:opacity-40"><XCircle size={13} /> Rejeter</button></div>}
                        </div>
                      ))}
                      {payments.length === 0 && <p className="p-4 text-xs text-muted">Aucun versement enregistré.</p>}
                    </div>
                    {canWrite && <form onSubmit={createPayment} className="mt-3 grid gap-3 rounded-xl border border-border p-3 sm:grid-cols-2">
                      <label className="grid gap-1 text-[10px] font-semibold text-muted">Montant versé
                        <input required type="number" min="1" step="1" value={paymentForm.amount} onChange={event => setPaymentForm(value => ({ ...value, amount: event.target.value }))} className="rounded-lg border border-border bg-background px-3 py-2.5 text-sm text-foreground" placeholder="Ex. 30000" />
                      </label>
                      <label className="grid gap-1 text-[10px] font-semibold text-muted">Moyen de paiement
                        <select value={paymentForm.payment_method} onChange={event => setPaymentForm(value => ({ ...value, payment_method: event.target.value }))} className="rounded-lg border border-border bg-background px-3 py-2.5 text-sm text-foreground">{Object.entries(PAYMENT_LABELS).map(([value,label]) => <option key={value} value={value}>{label}</option>)}</select>
                      </label>
                      <label className="grid gap-1 text-[10px] font-semibold text-muted">Référence de paiement (facultatif)
                        <input maxLength={120} value={paymentForm.payment_reference} onChange={event => setPaymentForm(value => ({ ...value, payment_reference: event.target.value }))} className="rounded-lg border border-border bg-background px-3 py-2.5 text-sm text-foreground" />
                      </label>
                      <label className="grid gap-1 text-[10px] font-semibold text-muted">Note (facultatif)
                        <input maxLength={2000} value={paymentForm.note} onChange={event => setPaymentForm(value => ({ ...value, note: event.target.value }))} className="rounded-lg border border-border bg-background px-3 py-2.5 text-sm text-foreground" />
                      </label>
                      <button disabled={busy || !paymentForm.amount} className="rounded-xl bg-foreground px-4 py-2.5 text-xs font-semibold text-background disabled:opacity-40 sm:col-span-2">Ajouter un versement en attente</button>
                    </form>}
                  </div>

                  <div className="mt-6">
                    <h3 className="text-sm font-semibold">Reçus et documents</h3>
                    <div className="mt-3 divide-y divide-border rounded-xl border border-border">
                      {documents.filter(document => document.status !== "revoked").map(document => (
                        <div key={document.id} className="flex flex-wrap items-center justify-between gap-3 p-3">
                          <div><p className="text-xs font-semibold">{document.document_type === "receipt" ? "Reçu de paiement" : document.document_type}</p><p className="mt-1 text-[10px] text-muted">{document.document_number} · {dateLabel(document.created_at)}</p></div>
                          <div className="flex gap-2"><button type="button" disabled={busy} onClick={() => void downloadDocument(document)} className="inline-flex items-center gap-1 rounded-lg border border-border px-3 py-2 text-[10px] font-semibold"><Download size={13} /> PDF</button>{document.document_type === "receipt" && <button type="button" disabled={busy} onClick={() => void emailDocument(document)} className="rounded-lg border border-border px-3 py-2 text-[10px] font-semibold disabled:opacity-40">E-mail</button>}</div>
                        </div>
                      ))}
                      {documents.filter(document => document.status !== "revoked").length === 0 && <p className="p-4 text-xs text-muted">Aucun reçu pour le moment. Un reçu apparaît après confirmation d&apos;un versement.</p>}
                    </div>
                  </div>
                </>
              )}
            </section>
          </div>
        )}

        {showCreate && <div className="fixed inset-0 z-50 flex items-center justify-center overflow-y-auto bg-black/50 p-4">
          <form onSubmit={createOperation} className="w-full max-w-xl rounded-2xl border border-border bg-surface p-5 shadow-2xl">
            <div className="flex items-start justify-between gap-3"><div><h2 className="text-lg font-semibold">Nouvelle opération</h2><p className="mt-1 text-xs text-muted">La création enregistre une opération commerciale, pas un encaissement.</p></div><button type="button" onClick={() => setShowCreate(false)} className="rounded-lg border border-border px-3 py-1.5 text-xs">Fermer</button></div>
            <div className="mt-4 grid gap-3 sm:grid-cols-2">
              <label className="grid gap-1 text-[10px] font-semibold text-muted sm:col-span-2">Client
                <select required value={operationForm.customer_id} onChange={event => setOperationForm(value => ({ ...value, customer_id: event.target.value }))} className="rounded-xl border border-border bg-background px-3 py-3 text-sm text-foreground"><option value="">Choisir un client</option>{customers.map(customer => <option key={customer.id} value={customer.id}>{customer.display_name}</option>)}</select>
              </label>
              <label className="grid gap-1 text-[10px] font-semibold text-muted">Type d&apos;opération
                <select value={operationForm.operation_type} onChange={event => setOperationForm(value => ({ ...value, operation_type: event.target.value }))} className="rounded-xl border border-border bg-background px-3 py-3 text-sm text-foreground">{Object.entries(TYPE_LABELS).filter(([key]) => key !== "ticketing").map(([value,label]) => <option key={value} value={value}>{label}</option>)}</select>
              </label>
              <label className="grid gap-1 text-[10px] font-semibold text-muted">Intitulé
                <input required maxLength={180} value={operationForm.title} onChange={event => setOperationForm(value => ({ ...value, title: event.target.value }))} className="rounded-xl border border-border bg-background px-3 py-3 text-sm text-foreground" placeholder="Ex. Location Toyota Corolla" />
              </label>
              <label className="grid gap-1 text-[10px] font-semibold text-muted sm:col-span-2">Article ou prestation
                <input maxLength={180} value={operationForm.item_name} onChange={event => setOperationForm(value => ({ ...value, item_name: event.target.value }))} className="rounded-xl border border-border bg-background px-3 py-3 text-sm text-foreground" placeholder="Ex. Location pour 3 jours" />
              </label>
              <label className="grid gap-1 text-[10px] font-semibold text-muted">Quantité
                <input required type="number" min="0.001" step="0.001" value={operationForm.quantity} onChange={event => setOperationForm(value => ({ ...value, quantity: event.target.value }))} className="rounded-xl border border-border bg-background px-3 py-3 text-sm text-foreground" />
              </label>
              <label className="grid gap-1 text-[10px] font-semibold text-muted">Prix unitaire ({selectedBusiness?.currency || "XAF"})
                <input required type="number" min="0" step="1" value={operationForm.unit_price} onChange={event => setOperationForm(value => ({ ...value, unit_price: event.target.value }))} className="rounded-xl border border-border bg-background px-3 py-3 text-sm text-foreground" />
              </label>
              <label className="grid gap-1 text-[10px] font-semibold text-muted sm:col-span-2">Description (facultatif)
                <textarea maxLength={5000} rows={2} value={operationForm.description} onChange={event => setOperationForm(value => ({ ...value, description: event.target.value }))} className="rounded-xl border border-border bg-background px-3 py-3 text-sm text-foreground" />
              </label>
            </div>
            <div className="mt-5 flex flex-wrap items-center justify-between gap-3"><p className="text-[10px] text-muted">Total estimé : {money(Number(operationForm.quantity || 0) * Number(operationForm.unit_price || 0), selectedBusiness?.currency || "XAF")}</p><button disabled={busy || !customers.length} className="rounded-xl bg-foreground px-4 py-2.5 text-xs font-semibold text-background disabled:opacity-40">{busy ? "Enregistrement…" : "Créer l'opération"}</button></div>
            {!customers.length && <p className="mt-3 text-xs text-muted">Aucun client n&apos;est disponible. <Link href="/commerce" className="underline">Créer une fiche client</Link> avant de poursuivre.</p>}
          </form>
        </div>}
      </div>
    </main>
  );
}
