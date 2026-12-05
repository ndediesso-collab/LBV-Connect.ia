"use client";

import Link from "next/link";
import { useCallback, useEffect, useMemo, useState, type FormEvent } from "react";
import { Bot, Check, Clock3, CreditCard, LoaderCircle, Mail, RefreshCw, Search, UserRound } from "lucide-react";
import { createClient } from "@/lib/supabase/client";

const API_URL = (process.env.NEXT_PUBLIC_API_URL || "https://lbv-connect-api.onrender.com").replace(/\/$/, "");

type Business = { id: string; name: string; currency: string; member_role?: "owner" | "admin" | "operator" | "reader" };
type AssistantOption = { id: string; name: string; commerce_business_id?: string | null };
const PAGE_SIZE = 25;
type WorkflowStatus = "new" | "in_verification" | "information_requested" | "accepted" | "payment_pending" | "paid" | "rejected" | "expired" | "cancelled";
type RequestWorkflow = {
  workflow_status: WorkflowStatus;
  owner_message?: string | null;
  rejection_reason?: string | null;
  payment_amount?: number | null;
  currency?: string | null;
  payment_instructions?: string | null;
  payment_due_at?: string | null;
  payment_method?: string | null;
  payment_reference?: string | null;
  payer_name?: string | null;
  payer_phone?: string | null;
  payment_submitted_at?: string | null;
  payment_confirmed_at?: string | null;
  payment_confirmed_by_user_id?: string | null;
};
type RequestRow = {
  id: string;
  assistant_id: string;
  conversation_id: string;
  request_type: string;
  summary: string;
  customer_name: string;
  customer_phone: string;
  customer_email?: string | null;
  customer_details?: Record<string, unknown> | null;
  access_code?: string | null;
  access_validated_at?: string | null;
  email_delivery?: { status: string; attempt_count: number; sent_at?: string | null; last_error?: string | null } | null;
  status: string;
  workflow?: RequestWorkflow;
  workflow_events?: Array<{ id: string; actor_type: string; event_type: string; previous_status?: string | null; new_status: string; message?: string | null; created_at: string }>;
  merchant_validated_at?: string | null;
  merchant_validated_by_user_id?: string | null;
  assistant_name?: string;
  commerce_customer_id?: string;
  commerce_customer_name?: string;
  created_at: string;
  messages?: Array<{ id: string; role: string; content: string; created_at?: string }>;
};

const WORKFLOW_LABELS: Record<WorkflowStatus, string> = {
  new: "Nouvelle",
  in_verification: "En vérification",
  information_requested: "Informations demandées",
  accepted: "Acceptée · paiement attendu",
  payment_pending: "Paiement déclaré · à vérifier",
  paid: "Payée · encaissement confirmé",
  rejected: "Refusée",
  expired: "Expirée",
  cancelled: "Annulée",
};

function workflowLabel(value?: string) {
  return value && value in WORKFLOW_LABELS ? WORKFLOW_LABELS[value as WorkflowStatus] : "En attente de mise à jour";
}

function emailLabel(status?: string): string {
  if (status === "sent") return "E-mail envoyé";
  if (status === "pending" || status === "retry" || status === "sending") return "E-mail en attente";
  if (status === "failed") return "Échec e-mail";
  return "Pas d'e-mail configuré";
}

function dateLabel(value?: string | null) {
  if (!value) return "Date indisponible";
  const date = new Date(value);
  if (Number.isNaN(date.getTime())) return "Date indisponible";
  return new Intl.DateTimeFormat("fr-GA", {
    day: "2-digit", month: "short", year: "numeric", hour: "2-digit", minute: "2-digit",
  }).format(date);
}

export default function CommerceAssistantRequestsPage() {
  const supabase = useMemo(() => createClient(), []);
  const [businesses, setBusinesses] = useState<Business[]>([]);
  const [businessId, setBusinessId] = useState("");
  const [assistants, setAssistants] = useState<AssistantOption[]>([]);
  const [assistantFilter, setAssistantFilter] = useState("all");
  const [searchInput, setSearchInput] = useState("");
  const [searchQuery, setSearchQuery] = useState("");
  const [offset, setOffset] = useState(0);
  const [rows, setRows] = useState<RequestRow[]>([]);
  const [selected, setSelected] = useState<RequestRow | null>(null);
  const [statusFilter, setStatusFilter] = useState("pending");
  const [loading, setLoading] = useState(true);
  const [detailLoading, setDetailLoading] = useState(false);
  const [saving, setSaving] = useState(false);
  const [workflowAction, setWorkflowAction] = useState<"information_requested" | "accepted" | "rejected" | "">("");
  const [workflowMessage, setWorkflowMessage] = useState("");
  const [rejectionReason, setRejectionReason] = useState("");
  const [paymentAmount, setPaymentAmount] = useState("");
  const [paymentCurrency, setPaymentCurrency] = useState("XAF");
  const [paymentInstructions, setPaymentInstructions] = useState("");
  const [paymentDueLocal, setPaymentDueLocal] = useState("");
  const [error, setError] = useState("");
  const [notice, setNotice] = useState("");
  const [documentType, setDocumentType] = useState<"ticket" | "receipt" | "other">("ticket");
  const [documentTitle, setDocumentTitle] = useState("");
  const [documentFile, setDocumentFile] = useState<File | null>(null);
  const [accessCodeInput, setAccessCodeInput] = useState("");
  const [savingAccessCode, setSavingAccessCode] = useState(false);
  const [validatingEntry, setValidatingEntry] = useState(false);
  const selectedBusiness = businesses.find(item => item.id === businessId) || null;
  const canManageRequests = ["owner", "admin", "operator"].includes(selectedBusiness?.member_role || "");


  const api = useCallback(async <T,>(path: string, init: RequestInit = {}): Promise<T> => {
    const { data: { session } } = await supabase.auth.getSession();
    if (!session?.user?.id || !session.access_token) {
      throw new Error("Session ORIA expirée. Reconnecte-toi pour accéder à Commerce.");
    }
    const headers = new Headers(init.headers);
    if (init.body instanceof Blob) {
      if (!headers.has("Content-Type")) headers.set("Content-Type", "application/pdf");
    } else if (!headers.has("Content-Type")) {
      headers.set("Content-Type", "application/json");
    }
    headers.set("user-id", session.user.id);
    headers.set("authorization", `Bearer ${session.access_token}`);
    const response = await fetch(`${API_URL}${path}`, { ...init, headers, cache: "no-store" });
    const payload = await response.json().catch(() => ({}));
    if (!response.ok) {
      throw new Error(typeof payload.detail === "string" ? payload.detail : "Une erreur est survenue.");
    }
    return payload as T;
  }, [supabase]);

  const loadBusinesses = useCallback(async () => {
    const payload = await api<{ businesses: Business[] }>("/commerce/businesses");
    const list = Array.isArray(payload.businesses) ? payload.businesses : [];
    setBusinesses(list);
    setBusinessId(current => current && list.some(item => item.id === current) ? current : list[0]?.id || "");
  }, [api]);

  const loadRequests = useCallback(async () => {
    if (!businessId) {
      setRows([]);
      return;
    }
    setLoading(true);
    setError("");
    try {
      const params = new URLSearchParams({ limit: String(PAGE_SIZE), offset: String(offset) });
      if (statusFilter !== "all") params.set("status", statusFilter);
      if (searchQuery) params.set("q", searchQuery);
      if (assistantFilter !== "all") params.set("assistant_id", assistantFilter);
      const payload = await api<{ requests: RequestRow[] }>(
        `/commerce/businesses/${encodeURIComponent(businessId)}/assistant-requests?${params.toString()}`,
      );
      setRows(Array.isArray(payload.requests) ? payload.requests : []);
    } catch (err) {
      setError(err instanceof Error ? err.message : "Impossible de charger les demandes.");
    } finally {
      setLoading(false);
    }
  }, [api, assistantFilter, businessId, offset, searchQuery, statusFilter]);

  useEffect(() => {
    let active = true;
    void Promise.resolve()
      .then(() => loadBusinesses())
      .catch(err => { if (active) setError(err instanceof Error ? err.message : "Impossible de charger les entreprises."); })
      .finally(() => { if (active) setLoading(false); });
    return () => { active = false; };
  }, [loadBusinesses]);

  useEffect(() => {
    void Promise.resolve().then(() => loadRequests());
  }, [loadRequests]);

  useEffect(() => {
    const timer = window.setTimeout(() => {
      setSearchQuery(searchInput.trim());
      setOffset(0);
    }, 300);
    return () => window.clearTimeout(timer);
  }, [searchInput]);

  useEffect(() => {
    let active = true;
    void api<{ assistants?: AssistantOption[] }>("/assistant/assistants")
      .then(payload => {
        if (active) setAssistants(Array.isArray(payload.assistants) ? payload.assistants : []);
      })
      .catch(() => {
        if (active) setAssistants([]);
      });
    return () => { active = false; };
  }, [api]);

  const openDetail = async (row: RequestRow) => {
    setSelected(row);
    setDetailLoading(true);
    setError("");
    try {
      const payload = await api<{ request: RequestRow }>(`/assistant/requests/${encodeURIComponent(row.id)}`);
      setSelected({ ...row, ...payload.request });
      setAccessCodeInput(String(payload.request.access_code || ""));
      setDocumentTitle(`${row.request_type || "Document"} - ${row.customer_name}`.slice(0, 160));
      setDocumentFile(null);
      setWorkflowAction("");
      setNotice("");
    } catch (err) {
      setError(err instanceof Error ? err.message : "Impossible de charger le détail.");
    } finally {
      setDetailLoading(false);
    }
  };

  const updateWorkflow = async (action: WorkflowStatus) => {
    if (!canManageRequests || !selected || saving) return;
    setSaving(true);
    setError("");
    setNotice("");
    try {
      const body: Record<string, unknown> = { action };
      if (action === "information_requested") {
        if (workflowMessage.trim().length < 2) throw new Error("Indique les informations à demander au client.");
        body.message = workflowMessage.trim();
      }
      if (action === "rejected") {
        if (rejectionReason.trim().length < 2) throw new Error("Indique le motif du refus.");
        body.rejection_reason = rejectionReason.trim();
      }
      if (action === "accepted") {
        if (paymentInstructions.trim().length < 2) throw new Error("Les instructions de paiement sont obligatoires.");
        body.payment_amount = paymentAmount.trim() ? Number(paymentAmount) : null;
        body.currency = paymentCurrency.trim().toUpperCase() || "XAF";
        body.payment_instructions = paymentInstructions.trim();
        body.payment_due_at = paymentDueLocal ? new Date(paymentDueLocal).toISOString() : null;
      }
      if (action === "paid") body.confirm_payment = true;

      const payload = await api<{ workflow: RequestWorkflow; visitor_email_queued?: boolean }>(
        `/assistant/requests/${encodeURIComponent(selected.id)}/workflow`,
        { method: "PATCH", body: JSON.stringify(body) },
      );
      setSelected(current => current ? { ...current, workflow: payload.workflow } : current);
      setRows(current => current.map(row => row.id === selected.id ? { ...row, workflow: payload.workflow } : row));
      setWorkflowAction("");
      setWorkflowMessage("");
      setRejectionReason("");
      setPaymentInstructions("");
      setPaymentDueLocal("");
      setPaymentAmount("");
      setNotice(action === "paid"
        ? "Encaissement confirmé. La demande est maintenant marquée comme payée."
        : action === "accepted"
          ? (payload.visitor_email_queued ? "Demande acceptée. La notification et les instructions de paiement ont été mises en file e-mail." : "Demande acceptée. Aucune notification e-mail n'a pu être mise en file ; vérifie l'adresse du client.")
          : action === "rejected"
            ? "Demande refusée. Le client est notifié dans sa conversation."
            : action === "information_requested"
              ? "Demande d'informations transmise au client."
              : "La demande est maintenant en vérification.");
      await loadRequests();
    } catch (err) {
      setError(err instanceof Error ? err.message : "Impossible de mettre à jour le traitement commercial.");
    } finally {
      setSaving(false);
    }
  };



  const saveAccessCode = async () => {
    if (!canManageRequests || !selected || savingAccessCode || selected.access_validated_at) return;
    setSavingAccessCode(true);
    setError("");
    try {
      const payload = await api<{ request: RequestRow }>(`/assistant/requests/${encodeURIComponent(selected.id)}/access-code`, {
        method: "PATCH",
        body: JSON.stringify({ access_code: accessCodeInput }),
      });
      const updated = { ...selected, ...payload.request };
      setSelected(updated);
      setAccessCodeInput(String(updated.access_code || ""));
      setRows(current => current.map(item => item.id === updated.id ? { ...item, ...updated } : item));
      await loadRequests();
    } catch (err) {
      setError(err instanceof Error ? err.message : "Enregistrement du code impossible.");
    } finally {
      setSavingAccessCode(false);
    }
  };

  const validateEntry = async () => {
    if (!canManageRequests || !selected?.access_code || selected.access_validated_at || validatingEntry) return;
    setValidatingEntry(true);
    setError("");
    try {
      const payload = await api<{ request: RequestRow }>(`/assistant/requests/${encodeURIComponent(selected.id)}/entry/validate`, { method: "POST" });
      const updated = { ...selected, ...payload.request };
      setSelected(updated);
      setRows(current => current.map(item => item.id === updated.id ? { ...item, ...updated } : item));
      await loadRequests();
    } catch (err) {
      setError(err instanceof Error ? err.message : "Validation de l'entrée impossible.");
    } finally {
      setValidatingEntry(false);
    }
  };

  const validateRequest = async () => {
    if (!canManageRequests || !selected || !businessId || saving) return;
    setSaving(true);
    setError("");
    setNotice("");
    try {
      const payload = await api<{ validation: { merchant_validated_at: string; merchant_validated_by_user_id: string } }>(
        `/commerce/businesses/${encodeURIComponent(businessId)}/assistant-requests/${encodeURIComponent(selected.id)}/validate`,
        { method: "POST", body: JSON.stringify({}) },
      );
      setSelected(current => current ? {
        ...current,
        merchant_validated_at: payload.validation.merchant_validated_at,
        merchant_validated_by_user_id: payload.validation.merchant_validated_by_user_id,
      } : current);
      setNotice("Validation manuelle enregistrée. Tu peux maintenant publier un PDF dans la boutique du client.");
      await loadRequests();
    } catch (err) {
      setError(err instanceof Error ? err.message : "Impossible de valider la demande.");
    } finally {
      setSaving(false);
    }
  };

  const publishDocument = async (event: FormEvent<HTMLFormElement>) => {
    event.preventDefault();
    if (!canManageRequests || !selected || !businessId || !selected.merchant_validated_at || !documentFile || saving) return;
    setSaving(true);
    setError("");
    setNotice("");
    try {
      const params = new URLSearchParams({
        document_type: documentType,
        title: documentTitle.trim(),
        file_name: documentFile.name,
      });
      await api(
        `/commerce/businesses/${encodeURIComponent(businessId)}/assistant-requests/${encodeURIComponent(selected.id)}/documents?${params.toString()}`,
        { method: "POST", headers: { "Content-Type": "application/pdf" }, body: documentFile },
      );
      setDocumentFile(null);
      setNotice("PDF publié dans la conversation du client. Il recevra une notification dans sa boutique et pourra consulter ou télécharger le document.");
      await loadRequests();
    } catch (err) {
      setError(err instanceof Error ? err.message : "Impossible de publier le PDF.");
    } finally {
      setSaving(false);
    }
  };

  return (
    <main className="min-h-screen bg-background text-foreground">
      <header className="sticky top-0 z-20 border-b border-border bg-background/90 backdrop-blur-xl">
        <div className="mx-auto flex max-w-7xl items-center justify-between gap-3 px-4 py-3 sm:px-6">
          <Link href="/commerce" className="flex min-w-0 items-center gap-3 font-semibold tracking-tight">
            <span className="grid size-9 shrink-0 place-items-center rounded-xl bg-foreground text-background"><Bot size={19} /></span>
            <span className="truncate">ORIA <span className="font-normal text-muted">/ Demandes assistant</span></span>
          </Link>
          <div className="flex items-center gap-2">
            <button type="button" onClick={() => void loadRequests()} disabled={loading} className="inline-flex items-center gap-2 rounded-xl border border-border px-3 py-2 text-xs font-semibold hover:bg-surface-secondary disabled:opacity-50">
              {loading ? <LoaderCircle size={14} className="animate-spin" /> : <RefreshCw size={14} />} Actualiser
            </button>
            <Link href="/commerce/catalogue" className="hidden rounded-xl border border-border px-3 py-2 text-xs font-semibold hover:bg-surface-secondary sm:inline-flex">Catalogue</Link>
            <Link href="/assistant" className="hidden rounded-xl border border-border px-3 py-2 text-xs font-semibold hover:bg-surface-secondary sm:inline-flex">Configuration Assistant</Link>
          </div>
        </div>
      </header>

      <div className="mx-auto max-w-7xl px-4 py-7 sm:px-6 lg:py-10">
        {notice && <p role="status" className="mb-5 rounded-xl border border-border bg-surface-secondary px-4 py-3 text-sm">{notice}</p>}
        <div className="mb-6 flex flex-wrap items-end justify-between gap-4">
          <div>
            <p className="text-xs font-semibold uppercase tracking-[0.18em] text-muted">ORIA Activité · Demandes de l&apos;Assistant</p>
            <h1 className="mt-2 text-2xl font-semibold tracking-tight">Demandes reçues par l&apos;assistant</h1>
            <p className="mt-2 max-w-2xl text-sm leading-6 text-muted">Cette vue affiche les demandes déjà enregistrées par ORIA Assistant et reliées à vos fiches clients Commerce. Elle ne crée pas de copie supplémentaire.</p>
          </div>
          <div className="rounded-2xl border border-border bg-surface px-4 py-3 text-sm"><strong className="tabular-nums">{rows.length}</strong><span className="ml-2 text-muted">sur cette page</span></div>
        </div>

        {error && <p role="alert" className="mb-5 rounded-xl border border-border-strong bg-surface-secondary px-4 py-3 text-sm">{error}</p>}

        <div className="mb-5 grid gap-3 rounded-2xl border border-border bg-surface p-4 sm:grid-cols-2">
          <label className="grid gap-1.5 text-xs font-medium text-muted">Entreprise
            <select value={businessId} onChange={event => { setBusinessId(event.target.value); setOffset(0); setAssistantFilter("all"); }} className="rounded-xl border border-border bg-background px-3 py-2.5 text-sm text-foreground">
              {businesses.map(item => <option key={item.id} value={item.id}>{item.name}</option>)}
            </select>
          </label>
          <label className="grid gap-1.5 text-xs font-medium text-muted">Filtrer par statut
            <select value={statusFilter} onChange={event => { setStatusFilter(event.target.value); setOffset(0); }} className="rounded-xl border border-border bg-background px-3 py-2.5 text-sm text-foreground">
              <option value="pending">À traiter · nouvelles et en cours</option>
              <option value="all">Toutes les demandes</option>
              <option value="new">Nouvelles</option>
              <option value="in_verification">En vérification</option>
              <option value="information_requested">Informations demandées</option>
              <option value="accepted">Acceptées · paiement attendu</option>
              <option value="payment_pending">Paiement déclaré · à vérifier</option>
              <option value="paid">Payées</option>
              <option value="rejected">Refusées</option>
              <option value="expired">Expirées</option>
              <option value="cancelled">Annulées</option>
            </select>
          </label>
          <label className="grid gap-1.5 text-xs font-medium text-muted">Assistant
            <select value={assistantFilter} onChange={event => { setAssistantFilter(event.target.value); setOffset(0); }} className="rounded-xl border border-border bg-background px-3 py-2.5 text-sm text-foreground">
              <option value="all">Tous les assistants</option>
              {assistants.filter(item => item.commerce_business_id === businessId).map(item => <option key={item.id} value={item.id}>{item.name}</option>)}
            </select>
          </label>
          <label className="grid gap-1.5 text-xs font-medium text-muted sm:col-span-2">Rechercher une demande
            <input value={searchInput} onChange={event => setSearchInput(event.target.value)} maxLength={120} placeholder="Nom, téléphone, e-mail, code d’accès, type…" className="rounded-xl border border-border bg-background px-3 py-2.5 text-sm text-foreground" />
          </label>
        </div>

        {!businesses.length && !loading ? (
          <section className="rounded-2xl border border-dashed border-border p-8 text-center">
            <p className="text-sm font-semibold">Aucune entreprise Commerce</p>
            <p className="mt-2 text-sm text-muted">Crée d&apos;abord une entreprise puis associe-la à ton assistant.</p>
            <Link href="/commerce" className="mt-4 inline-flex rounded-xl bg-foreground px-4 py-2.5 text-xs font-semibold text-background">Ouvrir ORIA Commerce</Link>
          </section>
        ) : (
          <div className="grid gap-5 lg:grid-cols-[minmax(300px,0.85fr)_minmax(0,1.35fr)]">
            <section className="overflow-hidden rounded-2xl border border-border bg-surface">
              <div className="border-b border-border p-4">
                <p className="text-sm font-semibold">Boîte de demandes</p>
                <p className="mt-1 text-xs text-muted">Une demande apparaît ici dès qu&apos;elle est confirmée par le visiteur.</p>
              </div>
              <div className="max-h-[720px] overflow-y-auto">
                {loading ? <div className="flex items-center justify-center gap-2 p-8 text-sm text-muted"><LoaderCircle size={16} className="animate-spin" /> Chargement…</div>
                  : rows.length === 0 ? <div className="p-8 text-center"><Search size={21} className="mx-auto text-muted" /><p className="mt-3 text-sm font-medium">Aucune demande trouvée</p><p className="mt-1 text-xs text-muted">Les demandes liées à cette entreprise apparaîtront ici.</p></div>
                  : rows.map(row => (
                    <button key={row.id} type="button" onClick={() => void openDetail(row)} className={`block w-full border-b border-border p-4 text-left last:border-b-0 hover:bg-surface-secondary ${selected?.id === row.id ? "bg-surface-secondary" : ""}`}>
                      <div className="flex items-start justify-between gap-3">
                        <div className="min-w-0"><p className="truncate text-sm font-semibold">{row.customer_name}</p><p className="mt-1 truncate text-xs text-muted">{row.request_type}</p></div>
                        <span className="shrink-0 rounded-full border border-border px-2 py-1 text-[10px] font-medium">{workflowLabel(row.workflow?.workflow_status || row.status)}</span>
                      </div>
                      <p className="mt-2 line-clamp-2 text-xs leading-5 text-muted">{row.summary}</p>
                      {row.access_code && <p className="mt-2 text-xs font-semibold tracking-wide text-foreground">Code : {row.access_code}{row.access_validated_at ? " · Entrée validée" : " · Non utilisé"}</p>}
                      {row.email_delivery && <p className="mt-2 text-[10px] text-muted">{emailLabel(row.email_delivery.status)} · {row.email_delivery.attempt_count || 0} tentative(s)</p>}
                      <div className="mt-3 flex flex-wrap items-center justify-between gap-2 text-[10px] text-muted"><span>{row.assistant_name || "Assistant ORIA"}</span><span>{dateLabel(row.created_at)}</span></div>
                      {row.commerce_customer_name && <p className="mt-2 flex items-center gap-1.5 text-[11px] text-muted"><UserRound size={12} /> Fiche client : {row.commerce_customer_name}</p>}
                    </button>
                  ))}
              </div>
              <div className="flex flex-wrap items-center justify-between gap-2 border-t border-border px-4 py-3">
                <p className="text-[11px] text-muted">{rows.length === 0 ? "0 résultat" : `Page ${Math.floor(offset / PAGE_SIZE) + 1} · ${rows.length} demande(s)`}</p>
                <div className="flex items-center gap-2">
                  <button type="button" onClick={() => setOffset(value => Math.max(0, value - PAGE_SIZE))} disabled={loading || offset === 0} className="rounded-lg border border-border px-3 py-2 text-xs font-semibold disabled:opacity-40">Précédent</button>
                  <button type="button" onClick={() => setOffset(value => value + PAGE_SIZE)} disabled={loading || rows.length < PAGE_SIZE} className="rounded-lg border border-border px-3 py-2 text-xs font-semibold disabled:opacity-40">Suivant</button>
                </div>
              </div>
            </section>

            <section className="min-w-0 rounded-2xl border border-border bg-surface">
              {!selected ? <div className="flex min-h-[480px] flex-col items-center justify-center p-8 text-center"><span className="grid size-14 place-items-center rounded-2xl bg-surface-secondary"><Search size={23} /></span><h2 className="mt-4 text-lg font-semibold">Détail de la demande</h2><p className="mt-2 max-w-sm text-sm leading-6 text-muted">Sélectionne une demande pour vérifier les informations du client et mettre à jour son traitement.</p></div>
                : detailLoading ? <div className="flex min-h-[420px] items-center justify-center gap-2 text-sm text-muted"><LoaderCircle size={16} className="animate-spin" /> Chargement du détail…</div>
                : <div className="p-5 sm:p-6">
                  <div className="flex flex-wrap items-start justify-between gap-3">
                    <div><p className="text-xs font-semibold uppercase tracking-[0.15em] text-muted">{selected.assistant_name || "Assistant ORIA"}</p><h2 className="mt-1 text-xl font-semibold">{selected.request_type}</h2><p className="mt-1 text-xs text-muted">Reçue le {dateLabel(selected.created_at)}</p></div>
                    <span className="inline-flex items-center gap-2 rounded-xl border border-border px-3 py-2.5 text-xs font-semibold">
                      <Clock3 size={14} /> {workflowLabel(selected.workflow?.workflow_status || selected.status)}
                    </span>
                  </div>


                  <section className="mt-5 rounded-xl border border-border p-4">
                    <div className="flex flex-wrap items-start justify-between gap-3">
                      <div>
                        <h3 className="text-sm font-semibold">Traitement commercial</h3>
                        <p className="mt-1 text-xs leading-5 text-muted">Une demande n&apos;est pas un paiement. Seul un transfert effectivement vérifié peut être confirmé comme encaissé.</p>
                      </div>
                      <span className="rounded-full border border-border px-3 py-1.5 text-[10px] font-semibold">{workflowLabel(selected.workflow?.workflow_status || "new")}</span>
                    </div>
                    {selected.workflow?.workflow_status === "accepted" && (
                      <div className="mt-3 rounded-xl bg-surface-secondary p-3 text-xs leading-5">
                        <p className="font-semibold">Instructions transmises au client</p>
                        {selected.workflow.payment_amount !== null && selected.workflow.payment_amount !== undefined && <p className="mt-1">Montant : {new Intl.NumberFormat("fr-GA").format(Number(selected.workflow.payment_amount))} {selected.workflow.currency || "XAF"}</p>}
                        {selected.workflow.payment_due_at && <p>Date limite : {dateLabel(selected.workflow.payment_due_at)}</p>}
                        <p className="mt-2 whitespace-pre-wrap">{selected.workflow.payment_instructions}</p>
                      </div>
                    )}
                    {selected.workflow?.workflow_status === "payment_pending" && (
                      <div className="mt-3 rounded-xl border border-amber-200 bg-amber-50 p-3 text-xs leading-5 text-amber-950">
                        <p className="font-semibold">Déclaration de paiement reçue · vérification nécessaire</p>
                        <p className="mt-1">Payeur : {selected.workflow.payer_name || "Non précisé"} · {selected.workflow.payer_phone || "Numéro absent"}</p>
                        <p>Référence : {selected.workflow.payment_reference || "Non précisée"}</p>
                        <p>Moyen : {selected.workflow.payment_method || "Non précisé"}</p>
                        <p className="mt-1">Déclaré le : {dateLabel(selected.workflow.payment_submitted_at)}</p>
                        {canManageRequests && <button type="button" onClick={() => void updateWorkflow("paid")} disabled={saving} className="mt-3 inline-flex items-center gap-2 rounded-xl bg-foreground px-4 py-2.5 text-xs font-semibold text-background disabled:opacity-50">
                          {saving ? <LoaderCircle size={13} className="animate-spin" /> : <CreditCard size={13} />} Confirmer l&apos;encaissement après vérification
                        </button>}
                        <p className="mt-2 text-[10px]">Ne confirme ce paiement qu&apos;après avoir vérifié le transfert réel sur ton compte Mobile Money ou bancaire.</p>
                      </div>
                    )}
                    {selected.workflow?.workflow_status === "paid" && (
                      <p className="mt-3 rounded-xl bg-surface-secondary p-3 text-xs leading-5">
                        <Check size={14} className="mr-1 inline" /> Encaissement confirmé le {dateLabel(selected.workflow.payment_confirmed_at)}.
                      </p>
                    )}
                    {selected.workflow?.workflow_status === "rejected" && selected.workflow.rejection_reason && (
                      <p className="mt-3 rounded-xl bg-surface-secondary p-3 text-xs leading-5">Motif du refus : {selected.workflow.rejection_reason}</p>
                    )}
                    {selected.workflow?.workflow_status === "expired" && <p className="mt-3 rounded-xl bg-surface-secondary p-3 text-xs">Le délai de paiement est dépassé.</p>}
                    {canManageRequests && selected.workflow?.workflow_status !== "paid" && selected.workflow?.workflow_status !== "rejected" && selected.workflow?.workflow_status !== "expired" && selected.workflow?.workflow_status !== "cancelled" && selected.workflow?.workflow_status !== "payment_pending" && (
                      <div className="mt-4 flex flex-wrap gap-2">
                        {selected.workflow?.workflow_status !== "in_verification" && <button type="button" onClick={() => void updateWorkflow("in_verification")} disabled={saving} className="rounded-xl border border-border px-3 py-2.5 text-xs font-semibold disabled:opacity-40">Commencer la vérification</button>}
                        <button type="button" onClick={() => setWorkflowAction("information_requested")} disabled={saving} className="rounded-xl border border-border px-3 py-2.5 text-xs font-semibold disabled:opacity-40">Demander des précisions</button>
                        <button type="button" onClick={() => setWorkflowAction("accepted")} disabled={saving} className="rounded-xl bg-foreground px-3 py-2.5 text-xs font-semibold text-background disabled:opacity-40">Accepter la demande</button>
                        <button type="button" onClick={() => setWorkflowAction("rejected")} disabled={saving} className="rounded-xl border border-border px-3 py-2.5 text-xs font-semibold disabled:opacity-40">Refuser</button>
                      </div>
                    )}
                    {workflowAction && (
                      <form onSubmit={event => { event.preventDefault(); void updateWorkflow(workflowAction); }} className="mt-4 grid gap-3 rounded-xl bg-surface-secondary p-3">
                        {workflowAction === "information_requested" && <label className="grid gap-1.5 text-xs font-semibold">Informations à demander au client<textarea required minLength={2} maxLength={2000} value={workflowMessage} onChange={event => setWorkflowMessage(event.target.value)} rows={3} className="rounded-lg border border-border bg-background px-3 py-2 text-sm font-normal" placeholder="Précise les éléments qu'il faut compléter…" /></label>}
                        {workflowAction === "rejected" && <label className="grid gap-1.5 text-xs font-semibold">Motif du refus<textarea required minLength={2} maxLength={1200} value={rejectionReason} onChange={event => setRejectionReason(event.target.value)} rows={3} className="rounded-lg border border-border bg-background px-3 py-2 text-sm font-normal" placeholder="Explique au client pourquoi la demande est refusée…" /></label>}
                        {workflowAction === "accepted" && <>
                          <p className="text-xs font-semibold">Acceptation et instructions de paiement</p>
                          <div className="grid gap-2 sm:grid-cols-2">
                            <label className="grid gap-1 text-xs font-medium">Montant à régler (facultatif)<input type="number" min="0" step="1" value={paymentAmount} onChange={event => setPaymentAmount(event.target.value)} className="rounded-lg border border-border bg-background px-3 py-2 text-sm font-normal" placeholder="Ex. 120000" /></label>
                            <label className="grid gap-1 text-xs font-medium">Devise<input maxLength={3} minLength={3} value={paymentCurrency} onChange={event => setPaymentCurrency(event.target.value.toUpperCase())} className="rounded-lg border border-border bg-background px-3 py-2 text-sm font-normal" /></label>
                          </div>
                          <label className="grid gap-1.5 text-xs font-medium">Instructions de paiement<textarea required minLength={2} maxLength={3000} value={paymentInstructions} onChange={event => setPaymentInstructions(event.target.value)} rows={3} className="rounded-lg border border-border bg-background px-3 py-2 text-sm font-normal" placeholder="Ex. Airtel Money : +241… / Moov Money : +241… / référence…" /></label>
                          <label className="grid gap-1.5 text-xs font-medium">Date limite de paiement (facultatif)<input type="datetime-local" value={paymentDueLocal} onChange={event => setPaymentDueLocal(event.target.value)} className="rounded-lg border border-border bg-background px-3 py-2 text-sm font-normal" /></label>
                        </>}
                        <div className="flex justify-end gap-2">
                          <button type="button" onClick={() => setWorkflowAction("")} disabled={saving} className="rounded-lg border border-border px-3 py-2 text-xs font-semibold">Annuler</button>
                          <button type="submit" disabled={saving} className="rounded-lg bg-foreground px-4 py-2 text-xs font-semibold text-background disabled:opacity-50">{saving ? "Enregistrement…" : "Confirmer"}</button>
                        </div>
                      </form>
                    )}
                  </section>

                  {selected.assistant_name?.toLocaleLowerCase("fr").includes("after school party") && <section className="mt-5 rounded-xl border border-border p-4">
                    <div className="flex flex-wrap items-start justify-between gap-3">
                      <div>
                        <h3 className="text-sm font-semibold">Code d’accès à l’événement</h3>
                        <p className="mt-1 text-xs leading-5 text-muted">Un code unique par réservation. Pour un achat groupé, le code représente toutes les places de cette demande.</p>
                      </div>
                      {selected.access_validated_at
                        ? <span className="rounded-full border border-emerald-300 bg-emerald-50 px-2.5 py-1 text-xs font-semibold text-emerald-800">Entrée validée</span>
                        : <span className="rounded-full border border-border px-2.5 py-1 text-xs font-medium text-muted">En attente</span>}
                    </div>
                    <div className="mt-3 flex flex-col gap-2 sm:flex-row">
                      <input
                        value={accessCodeInput}
                        onChange={event => setAccessCodeInput(event.target.value.toUpperCase())}
                        disabled={Boolean(selected.access_validated_at) || savingAccessCode}
                        maxLength={32}
                        placeholder="Saisir le code unique (4 à 32 caractères)"
                        aria-label="Code d’accès unique"
                        className="min-w-0 flex-1 rounded-xl border border-border bg-background px-3 py-2.5 text-sm font-semibold tracking-wider text-foreground outline-none placeholder:font-normal placeholder:tracking-normal"
                      />
                      <button type="button" onClick={() => void saveAccessCode()} disabled={savingAccessCode || Boolean(selected.access_validated_at) || accessCodeInput.trim().length < 4} className="inline-flex items-center justify-center gap-2 rounded-xl border border-border px-4 py-2.5 text-xs font-semibold hover:bg-surface-secondary disabled:cursor-not-allowed disabled:opacity-50">
                        {savingAccessCode ? <LoaderCircle size={14} className="animate-spin" /> : null} Enregistrer le code
                      </button>
                    </div>
                    {selected.access_code && <div className="mt-3 flex flex-wrap items-center justify-between gap-3 rounded-lg bg-surface-secondary px-3 py-2.5">
                      <div><p className="text-[10px] font-medium uppercase tracking-wider text-muted">Code enregistré</p><p className="mt-0.5 text-base font-bold tracking-[0.16em]">{selected.access_code}</p></div>
                      {selected.access_validated_at
                        ? <p className="text-xs font-medium text-emerald-700">Validé le {dateLabel(selected.access_validated_at)}</p>
                        : <button type="button" onClick={() => void validateEntry()} disabled={validatingEntry} className="inline-flex items-center justify-center gap-2 rounded-xl bg-foreground px-4 py-2.5 text-xs font-semibold text-background hover:opacity-90 disabled:opacity-50">
                            {validatingEntry ? <LoaderCircle size={14} className="animate-spin" /> : null} Valider l’entrée
                          </button>}
                    </div>}
                    <p className="mt-2 text-[11px] leading-5 text-muted">La validation est définitive : un code déjà utilisé ne pourra pas être validé une seconde fois.</p>
                  </section>}

                  <div className="mt-5 grid gap-3 sm:grid-cols-2">
                    <div className="rounded-xl border border-border p-3"><p className="text-[11px] text-muted">Nom du client</p><p className="mt-1 text-sm font-semibold">{selected.customer_name}</p></div>
                    <div className="rounded-xl border border-border p-3"><p className="text-[11px] text-muted">Téléphone</p><a href={`tel:${selected.customer_phone}`} className="mt-1 block text-sm font-semibold underline">{selected.customer_phone}</a></div>
                    {selected.customer_email && <div className="rounded-xl border border-border p-3 sm:col-span-2"><p className="text-[11px] text-muted">E-mail</p><p className="mt-1 text-sm font-semibold">{selected.customer_email}</p></div>}
                    {selected.commerce_customer_name && <div className="rounded-xl border border-border p-3 sm:col-span-2"><p className="text-[11px] text-muted">Fiche client Commerce</p><p className="mt-1 text-sm font-semibold">{selected.commerce_customer_name}</p><p className="mt-1 text-[10px] text-muted">Cette demande est rattachée à cette fiche client unique.</p></div>}
                  </div>
                  <div className="mt-4 flex flex-wrap items-center gap-2 rounded-xl bg-surface-secondary p-3 text-xs"><Mail size={15} /><span className="font-medium">{emailLabel(selected.email_delivery?.status)}</span>{selected.email_delivery?.attempt_count ? <span className="text-muted">· {selected.email_delivery.attempt_count} tentative(s)</span> : null}</div>
                  <div className="mt-4 rounded-xl border border-border p-4"><p className="text-xs font-semibold">Résumé</p><p className="mt-2 whitespace-pre-wrap text-sm leading-6 text-muted">{selected.summary}</p></div>
                  {selected.customer_details && Object.keys(selected.customer_details).length > 0 && <div className="mt-4 rounded-xl border border-border p-4"><p className="text-xs font-semibold">Informations complémentaires</p><dl className="mt-3 grid gap-3 sm:grid-cols-2">{Object.entries(selected.customer_details).map(([key, value]) => <div key={key}><dt className="text-[11px] text-muted">{key}</dt><dd className="mt-0.5 whitespace-pre-wrap text-sm font-medium">{String(value)}</dd></div>)}</dl></div>}
                  <div className="mt-5 rounded-xl border border-border bg-surface-secondary p-4">
                    {!canManageRequests ? (
                      <p className="text-xs text-muted">Accès en lecture seule pour ton rôle sur cette activité.</p>
                    ) : !selected.merchant_validated_at ? (
                      <>
                        <p className="text-sm font-semibold">Publication des documents</p>
                        <p className="mt-1 text-xs leading-5 text-muted">Cette validation autorise uniquement la publication d&apos;un PDF dans la conversation. Elle ne vaut ni acceptation commerciale ni confirmation d&apos;encaissement ; ces décisions se gèrent séparément ci-dessus.</p>
                        <button type="button" onClick={() => void validateRequest()} disabled={saving || selected.workflow?.workflow_status === "cancelled" || selected.workflow?.workflow_status === "rejected" || selected.workflow?.workflow_status === "expired"} className="mt-3 rounded-xl bg-foreground px-4 py-2.5 text-xs font-semibold text-background disabled:opacity-50">{saving ? "Validation…" : "J’ai vérifié : valider manuellement"}</button>
                      </>
                    ) : (
                      <>
                        <p className="text-sm font-semibold text-emerald-700">Demande validée manuellement</p>
                        <p className="mt-1 text-xs text-muted">Validation enregistrée le {dateLabel(selected.merchant_validated_at)}. Tu peux maintenant livrer le PDF dans la conversation du client.</p>
                        <form onSubmit={publishDocument} className="mt-4 grid gap-3">
                          <label className="grid gap-1.5 text-xs font-medium text-muted">Type de document
                            <select value={documentType} onChange={event => setDocumentType(event.target.value as "ticket" | "receipt" | "other")} className="rounded-xl border border-border bg-background px-3 py-2.5 text-sm text-foreground">
                              <option value="ticket">Ticket</option><option value="receipt">Reçu</option><option value="other">Autre document</option>
                            </select>
                          </label>
                          <label className="grid gap-1.5 text-xs font-medium text-muted">Titre affiché au client
                            <input required maxLength={160} value={documentTitle} onChange={event => setDocumentTitle(event.target.value)} className="rounded-xl border border-border bg-background px-3 py-2.5 text-sm text-foreground" placeholder="Ex. Ticket de réservation" />
                          </label>
                          <label className="grid gap-1.5 text-xs font-medium text-muted">Fichier PDF
                            <input required type="file" accept="application/pdf,.pdf" onChange={event => setDocumentFile(event.target.files?.[0] || null)} className="rounded-xl border border-border bg-background px-3 py-2.5 text-sm text-foreground file:mr-3 file:rounded-lg file:border-0 file:bg-surface-secondary file:px-3 file:py-2 file:text-xs file:font-semibold" />
                            <span className="text-[11px] font-normal">PDF uniquement · 15 Mo maximum. Le document sera ajouté dans la conversation de ce client.</span>
                          </label>
                          <button disabled={saving || !documentFile || !documentTitle.trim()} type="submit" className="inline-flex items-center justify-center gap-2 rounded-xl bg-foreground px-4 py-3 text-xs font-semibold text-background disabled:opacity-50">{saving ? "Publication…" : "Publier le PDF dans la boutique"}</button>
                        </form>
                      </>
                    )}
                  </div>
                  <div className="mt-5"><h3 className="text-sm font-semibold">Historique de la conversation</h3><div className="mt-3 max-h-[360px] space-y-3 overflow-y-auto rounded-xl border border-border bg-background p-3">{(selected.messages || []).length === 0 ? <p className="p-3 text-xs text-muted">Aucun message disponible.</p> : selected.messages?.map(message => <div key={message.id} className={`max-w-[92%] rounded-xl p-3 text-xs leading-5 ${message.role === "user" ? "ml-auto bg-foreground text-background" : "bg-surface-secondary text-foreground"}`}><p className="mb-1 text-[10px] font-semibold opacity-60">{message.role === "user" ? "Client" : selected.assistant_name}</p><p className="whitespace-pre-wrap">{message.content}</p></div>)}</div></div>
                  <p className="mt-4 text-[11px] leading-5 text-muted">La demande, la décision commerciale et le paiement sont suivis séparément. Un paiement déclaré par le client reste en attente jusqu&apos;à sa vérification réelle par le propriétaire.</p>
                </div>}
            </section>
          </div>
        )}
      </div>
    </main>
  );
}
