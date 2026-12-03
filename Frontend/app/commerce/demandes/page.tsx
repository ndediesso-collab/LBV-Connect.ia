"use client";

import Link from "next/link";
import { useCallback, useEffect, useMemo, useState } from "react";
import { ArrowLeft, Bot, LoaderCircle, RefreshCw, Search, UserRound } from "lucide-react";
import { createClient } from "@/lib/supabase/client";

const API_URL = (process.env.NEXT_PUBLIC_API_URL || "https://lbv-connect-api.onrender.com").replace(/\/$/, "");

type Business = { id: string; name: string; currency: string };
type RequestStatus = "new" | "in_progress" | "treated" | "cancelled";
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
  status: RequestStatus;
  assistant_name?: string;
  commerce_customer_id?: string;
  commerce_customer_name?: string;
  created_at: string;
  messages?: Array<{ id: string; role: string; content: string; created_at?: string }>;
};

const STATUS_LABELS: Record<RequestStatus, string> = {
  new: "Nouvelle",
  in_progress: "En cours",
  treated: "Traitée",
  cancelled: "Annulée",
};

function dateLabel(value?: string) {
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
  const [rows, setRows] = useState<RequestRow[]>([]);
  const [selected, setSelected] = useState<RequestRow | null>(null);
  const [statusFilter, setStatusFilter] = useState("pending");
  const [loading, setLoading] = useState(true);
  const [detailLoading, setDetailLoading] = useState(false);
  const [saving, setSaving] = useState(false);
  const [error, setError] = useState("");

  const api = useCallback(async <T,>(path: string, init: RequestInit = {}): Promise<T> => {
    const { data: { session } } = await supabase.auth.getSession();
    if (!session?.user?.id || !session.access_token) {
      throw new Error("Session ORIA expirée. Reconnecte-toi pour accéder à Commerce.");
    }
    const headers = new Headers(init.headers);
    headers.set("Content-Type", "application/json");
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
      const params = new URLSearchParams({ limit: "100", offset: "0" });
      if (statusFilter !== "all") params.set("status", statusFilter);
      const payload = await api<{ requests: RequestRow[] }>(
        `/commerce/businesses/${encodeURIComponent(businessId)}/assistant-requests?${params.toString()}`,
      );
      setRows(Array.isArray(payload.requests) ? payload.requests : []);
    } catch (err) {
      setError(err instanceof Error ? err.message : "Impossible de charger les demandes.");
    } finally {
      setLoading(false);
    }
  }, [api, businessId, statusFilter]);

  useEffect(() => {
    let active = true;
    void loadBusinesses()
      .catch(err => { if (active) setError(err instanceof Error ? err.message : "Impossible de charger les entreprises."); })
      .finally(() => { if (active) setLoading(false); });
    return () => { active = false; };
  }, [loadBusinesses]);

  useEffect(() => {
    void loadRequests();
  }, [loadRequests]);

  const openDetail = async (row: RequestRow) => {
    setSelected(row);
    setDetailLoading(true);
    setError("");
    try {
      const payload = await api<{ request: RequestRow }>(`/assistant/requests/${encodeURIComponent(row.id)}`);
      setSelected(payload.request);
    } catch (err) {
      setError(err instanceof Error ? err.message : "Impossible de charger le détail.");
    } finally {
      setDetailLoading(false);
    }
  };

  const updateStatus = async (status: RequestStatus) => {
    if (!selected || saving) return;
    setSaving(true);
    setError("");
    try {
      const payload = await api<{ request: RequestRow }>(`/assistant/requests/${encodeURIComponent(selected.id)}`, {
        method: "PATCH",
        body: JSON.stringify({ status }),
      });
      setSelected(current => current ? { ...current, ...payload.request } : current);
      await loadRequests();
    } catch (err) {
      setError(err instanceof Error ? err.message : "Impossible de modifier le statut.");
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
            <Link href="/assistant" className="hidden rounded-xl border border-border px-3 py-2 text-xs font-semibold hover:bg-surface-secondary sm:inline-flex">Configuration Assistant</Link>
          </div>
        </div>
      </header>

      <div className="mx-auto max-w-7xl px-4 py-7 sm:px-6 lg:py-10">
        <div className="mb-6 flex flex-wrap items-end justify-between gap-4">
          <div>
            <p className="text-xs font-semibold uppercase tracking-[0.18em] text-muted">ORIA Commerce · Source unique des demandes</p>
            <h1 className="mt-2 text-2xl font-semibold tracking-tight">Demandes reçues par l&apos;assistant</h1>
            <p className="mt-2 max-w-2xl text-sm leading-6 text-muted">Cette vue affiche les demandes déjà enregistrées par ORIA Assistant et reliées à vos fiches clients Commerce. Elle ne crée pas de copie supplémentaire.</p>
          </div>
          <div className="rounded-2xl border border-border bg-surface px-4 py-3 text-sm"><strong className="tabular-nums">{rows.length}</strong><span className="ml-2 text-muted">demande(s)</span></div>
        </div>

        {error && <p role="alert" className="mb-5 rounded-xl border border-border-strong bg-surface-secondary px-4 py-3 text-sm">{error}</p>}

        <div className="mb-5 grid gap-3 rounded-2xl border border-border bg-surface p-4 sm:grid-cols-2">
          <label className="grid gap-1.5 text-xs font-medium text-muted">Entreprise
            <select value={businessId} onChange={event => setBusinessId(event.target.value)} className="rounded-xl border border-border bg-background px-3 py-2.5 text-sm text-foreground">
              {businesses.map(item => <option key={item.id} value={item.id}>{item.name}</option>)}
            </select>
          </label>
          <label className="grid gap-1.5 text-xs font-medium text-muted">Filtrer par statut
            <select value={statusFilter} onChange={event => setStatusFilter(event.target.value)} className="rounded-xl border border-border bg-background px-3 py-2.5 text-sm text-foreground">
              <option value="pending">À traiter · nouvelles et en cours</option>
              <option value="all">Toutes les demandes</option>
              <option value="new">Nouvelles</option>
              <option value="in_progress">En cours</option>
              <option value="treated">Traitées</option>
              <option value="cancelled">Annulées</option>
            </select>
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
                        <span className="shrink-0 rounded-full border border-border px-2 py-1 text-[10px] font-medium">{STATUS_LABELS[row.status] || row.status}</span>
                      </div>
                      <p className="mt-2 line-clamp-2 text-xs leading-5 text-muted">{row.summary}</p>
                      <div className="mt-3 flex flex-wrap items-center justify-between gap-2 text-[10px] text-muted"><span>{row.assistant_name || "Assistant ORIA"}</span><span>{dateLabel(row.created_at)}</span></div>
                      {row.commerce_customer_name && <p className="mt-2 flex items-center gap-1.5 text-[11px] text-muted"><UserRound size={12} /> Fiche client : {row.commerce_customer_name}</p>}
                    </button>
                  ))}
              </div>
            </section>

            <section className="min-w-0 rounded-2xl border border-border bg-surface">
              {!selected ? <div className="flex min-h-[480px] flex-col items-center justify-center p-8 text-center"><span className="grid size-14 place-items-center rounded-2xl bg-surface-secondary"><Search size={23} /></span><h2 className="mt-4 text-lg font-semibold">Détail de la demande</h2><p className="mt-2 max-w-sm text-sm leading-6 text-muted">Sélectionne une demande pour vérifier les informations du client et mettre à jour son traitement.</p></div>
                : detailLoading ? <div className="flex min-h-[420px] items-center justify-center gap-2 text-sm text-muted"><LoaderCircle size={16} className="animate-spin" /> Chargement du détail…</div>
                : <div className="p-5 sm:p-6">
                  <div className="flex flex-wrap items-start justify-between gap-3">
                    <div><p className="text-xs font-semibold uppercase tracking-[0.15em] text-muted">{selected.assistant_name || "Assistant ORIA"}</p><h2 className="mt-1 text-xl font-semibold">{selected.request_type}</h2><p className="mt-1 text-xs text-muted">Reçue le {dateLabel(selected.created_at)}</p></div>
                    <label className="grid gap-1 text-xs font-medium text-muted">Statut
                      <select disabled={saving} value={selected.status} onChange={event => void updateStatus(event.target.value as RequestStatus)} className="rounded-xl border border-border bg-background px-3 py-2.5 text-sm text-foreground">
                        <option value="new">Nouvelle</option><option value="in_progress">En cours</option><option value="treated">Traitée</option><option value="cancelled">Annulée</option>
                      </select>
                    </label>
                  </div>
                  <div className="mt-5 grid gap-3 sm:grid-cols-2">
                    <div className="rounded-xl border border-border p-3"><p className="text-[11px] text-muted">Nom du client</p><p className="mt-1 text-sm font-semibold">{selected.customer_name}</p></div>
                    <div className="rounded-xl border border-border p-3"><p className="text-[11px] text-muted">Téléphone</p><a href={`tel:${selected.customer_phone}`} className="mt-1 block text-sm font-semibold underline">{selected.customer_phone}</a></div>
                    {selected.customer_email && <div className="rounded-xl border border-border p-3 sm:col-span-2"><p className="text-[11px] text-muted">E-mail</p><p className="mt-1 text-sm font-semibold">{selected.customer_email}</p></div>}
                    {selected.commerce_customer_name && <div className="rounded-xl border border-border p-3 sm:col-span-2"><p className="text-[11px] text-muted">Fiche client Commerce</p><p className="mt-1 text-sm font-semibold">{selected.commerce_customer_name}</p><p className="mt-1 text-[10px] text-muted">Cette demande est rattachée à cette fiche client unique.</p></div>}
                  </div>
                  <div className="mt-4 rounded-xl border border-border p-4"><p className="text-xs font-semibold">Résumé</p><p className="mt-2 whitespace-pre-wrap text-sm leading-6 text-muted">{selected.summary}</p></div>
                  {selected.customer_details && Object.keys(selected.customer_details).length > 0 && <div className="mt-4 rounded-xl border border-border p-4"><p className="text-xs font-semibold">Informations complémentaires</p><dl className="mt-3 grid gap-3 sm:grid-cols-2">{Object.entries(selected.customer_details).map(([key, value]) => <div key={key}><dt className="text-[11px] text-muted">{key}</dt><dd className="mt-0.5 whitespace-pre-wrap text-sm font-medium">{String(value)}</dd></div>)}</dl></div>}
                  <div className="mt-5"><h3 className="text-sm font-semibold">Historique de la conversation</h3><div className="mt-3 max-h-[360px] space-y-3 overflow-y-auto rounded-xl border border-border bg-background p-3">{(selected.messages || []).length === 0 ? <p className="p-3 text-xs text-muted">Aucun message disponible.</p> : selected.messages?.map(message => <div key={message.id} className={`max-w-[92%] rounded-xl p-3 text-xs leading-5 ${message.role === "user" ? "ml-auto bg-foreground text-background" : "bg-surface-secondary text-foreground"}`}><p className="mb-1 text-[10px] font-semibold opacity-60">{message.role === "user" ? "Client" : selected.assistant_name}</p><p className="whitespace-pre-wrap">{message.content}</p></div>)}</div></div>
                  <p className="mt-4 text-[11px] leading-5 text-muted">La notification de demande existante est conservée. Les statuts visibles ici sont les mêmes que dans l’espace Assistant.</p>
                </div>}
            </section>
          </div>
        )}
      </div>
    </main>
  );
}
