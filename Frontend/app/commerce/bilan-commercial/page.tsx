"use client";

import Link from "next/link";
import { useCallback, useEffect, useMemo, useState, type ReactNode } from "react";
import { ArrowLeft, BarChart3, CalendarDays, CircleDollarSign, FileText, LoaderCircle, Package, RefreshCw, Sparkles, Ticket, Users } from "lucide-react";
import { createClient } from "@/lib/supabase/client";
import { OriaRichMessage } from "@/components/oria-chat/OriaRichMessage";

const API_URL = (process.env.NEXT_PUBLIC_API_URL || "https://lbv-connect-api.onrender.com").replace(/\/$/, "");

type Business = { id: string; name: string; currency: string; timezone?: string; member_role?: string };
type ModelOption = { id: string; label: string };
type ModelCatalog = { success: boolean; provider: string; pack_id: string; models: ModelOption[] };
type Report = {
  id: string;
  period_start: string;
  period_end: string;
  created_at?: string;
  generated_at?: string | null;
  analysis_content?: {
    status?: string;
    markdown?: string;
    provider?: string;
    model?: string;
    credits_consumed?: number;
    actual_api_cost_xaf?: string | null;
    error?: string;
  } | null;
};
type CurrencyBucket = {
  operations_count: number;
  planned_total: string;
  collected_total: string;
  refunds_total: string;
  net_collected_total: string;
  advances_received: string;
  outstanding_total: string;
};
type Summary = {
  period: { start: string; end: string; timezone: string };
  activity: { name: string; currency: string };
  crm: {
    customers_total: number;
    new_customers: number;
    prospects: number;
    active_customers: number;
    inactive_customers: number;
    recurring_customers: number;
    interactions: number;
    interactions_by_type: Record<string, number>;
  };
  operations: {
    total: number;
    completed: number;
    in_progress: number;
    cancelled: number;
    draft: number;
    by_type: Record<string, number>;
    by_status: Record<string, number>;
  };
  finances: { by_currency: Record<string, CurrencyBucket>; basis: string };
  catalog: {
    items_total: number;
    products: number;
    services: number;
    sold_out: number;
    limited: number;
    unavailable: number;
    top_sellers: Array<{ name: string; item_type: string; currency: string; quantity_sold: string; sales_total: string }>;
  };
  ticketing: {
    events: number;
    orders_created: number;
    tickets_reserved: number;
    paid_orders: number;
    tickets_sold: number;
    awaiting_payment_orders: number;
    refunded_orders: number;
    check_ins: number;
    by_currency: Record<string, { orders_created: number; tickets_reserved: number; paid_orders: number; tickets_sold: number; awaiting_payment_orders: number; refunded_orders: number; collected_total: string; refunds_total: string }>;
    by_event: Array<{ title: string; starts_at: string; currency: string; orders: number; tickets_sold: number; check_ins: number }>;
    revenue_basis: string;
  };
  assistant: { available: boolean; active_assistants: number; conversations: number; requests: number; requests_by_status: Record<string, number> };
  trends: Array<{ date: string; new_customers: number; operations: number; payments_confirmed: number }>;
  comparison?: {
    previous_period: { start: string; end: string };
    new_customers: { current: number; previous: number; absolute_change: number };
    operations: { current: number; previous: number; absolute_change: number };
    net_collected_by_currency: Record<string, { current: string; previous: string; absolute_change: string; percentage_change: number | null }>;
  } | null;
};

function isoDate(date: Date) {
  return date.getFullYear() + "-" + String(date.getMonth() + 1).padStart(2, "0") + "-" + String(date.getDate()).padStart(2, "0");
}
function rangeForDays(days: number) {
  const end = new Date();
  const start = new Date(end);
  start.setDate(start.getDate() - days + 1);
  return { start: isoDate(start), end: isoDate(end) };
}
function numberLabel(value: number | null | undefined) {
  return new Intl.NumberFormat("fr-GA", { maximumFractionDigits: 0 }).format(Number(value || 0));
}
function amountLabel(value: string | number | null | undefined, currency: string) {
  const numeric = Number(value || 0);
  return new Intl.NumberFormat("fr-GA", { maximumFractionDigits: 0 }).format(Number.isFinite(numeric) ? numeric : 0) + " " + currency;
}
function dateLabel(value?: string | null) {
  if (!value) return "—";
  const date = new Date(value);
  return Number.isNaN(date.getTime()) ? value : new Intl.DateTimeFormat("fr-GA", { dateStyle: "medium", timeStyle: "short" }).format(date);
}
function shortDate(value: string) {
  const date = new Date(value + "T12:00:00");
  return Number.isNaN(date.getTime()) ? value : new Intl.DateTimeFormat("fr-GA", { day: "2-digit", month: "short" }).format(date);
}

export default function OriaActivityCommercialDashboardPage() {
  const supabase = useMemo(() => createClient(), []);
  const initialRange = useMemo(() => rangeForDays(30), []);
  const [businesses, setBusinesses] = useState<Business[]>([]);
  const [businessId, setBusinessId] = useState("");
  const [startDate, setStartDate] = useState(initialRange.start);
  const [endDate, setEndDate] = useState(initialRange.end);
  const [summary, setSummary] = useState<Summary | null>(null);
  const [models, setModels] = useState<ModelOption[]>([]);
  const [model, setModel] = useState("");
  const [provider, setProvider] = useState("");
  const [packId, setPackId] = useState("");
  const [reports, setReports] = useState<Report[]>([]);
  const [activeReport, setActiveReport] = useState<Report | null>(null);
  const [loading, setLoading] = useState(true);
  const [refreshing, setRefreshing] = useState(false);
  const [reportBusy, setReportBusy] = useState(false);
  const [error, setError] = useState("");
  const [notice, setNotice] = useState("");
  const [insufficientCredits, setInsufficientCredits] = useState(false);
  const [modelError, setModelError] = useState("");

  const api = useCallback(async <T,>(path: string, init: RequestInit = {}): Promise<T> => {
    const result = await supabase.auth.getSession();
    const session = result.data.session;
    if (!session || !session.access_token) throw new Error("Session ORIA expirée. Reconnecte-toi.");
    const headers = new Headers(init.headers);
    headers.set("Authorization", "Bearer " + session.access_token);
    if (init.body && !headers.has("Content-Type")) headers.set("Content-Type", "application/json");
    const response = await fetch(API_URL + path, { ...init, headers, cache: "no-store" });
    const payload = await response.json().catch(() => ({}));
    if (!response.ok) {
      const err = new Error(typeof payload.detail === "string" ? payload.detail : "Une erreur est survenue.") as Error & { status?: number };
      err.status = response.status;
      throw err;
    }
    return payload as T;
  }, [supabase]);

  const loadSummary = useCallback(async (id: string, start: string, end: string) => {
    if (!id) { setSummary(null); return; }
    const url = "/commerce/businesses/" + id + "/commercial/summary?start_date=" + encodeURIComponent(start) + "&end_date=" + encodeURIComponent(end) + "&compare=true";
    const payload = await api<{ summary: Summary }>(url);
    setSummary(payload.summary);
  }, [api]);

  const loadModels = useCallback(async (id: string) => {
    if (!id) return;
    try {
      const payload = await api<ModelCatalog>("/commerce/businesses/" + id + "/commercial/models");
      const available = Array.isArray(payload.models) ? payload.models : [];
      setModels(available);
      setModel(current => current && available.some(item => item.id === current) ? current : (available[0] ? available[0].id : ""));
      setProvider(payload.provider || "");
      setPackId(payload.pack_id || "");
      setModelError(available.length ? "" : "Aucun modèle IA facturable n'est disponible pour ton pack actuel.");
    } catch (err) {
      setModels([]);
      setModelError(err instanceof Error ? err.message : "Impossible de charger les modèles IA.");
    }
  }, [api]);

  const loadReports = useCallback(async (id: string) => {
    if (!id) { setReports([]); return; }
    const payload = await api<{ reports: Report[] }>("/commerce/businesses/" + id + "/commercial/reports?limit=20");
    setReports(Array.isArray(payload.reports) ? payload.reports : []);
  }, [api]);

  const refresh = useCallback(async (id: string, start: string, end: string) => {
    if (!id) return;
    if (!start || !end || end < start) { setError("La date de fin doit être postérieure ou égale à la date de début."); return; }
    setRefreshing(true);
    setError("");
    try {
      await Promise.all([loadSummary(id, start, end), loadReports(id), loadModels(id)]);
    } catch (err) {
      setError(err instanceof Error ? err.message : "Impossible de calculer le bilan.");
    } finally {
      setRefreshing(false);
      setLoading(false);
    }
  }, [loadSummary, loadReports, loadModels]);

  useEffect(() => {
    let active = true;
    api<{ businesses: Business[] }>("/commerce/businesses")
      .then(payload => {
        if (!active) return;
        const rows = Array.isArray(payload.businesses) ? payload.businesses : [];
        setBusinesses(rows);
        setBusinessId(current => current && rows.some(row => row.id === current) ? current : (rows[0] ? rows[0].id : ""));
      })
      .catch(err => {
        if (active) setError(err instanceof Error ? err.message : "Impossible de charger les activités.");
      })
      .finally(() => {
        if (active) setLoading(false);
      });
    return () => { active = false; };
  }, [api]);

  useEffect(() => {
    if (!businessId) return;
    let active = true;
    const summaryUrl = "/commerce/businesses/" + businessId + "/commercial/summary?start_date=" + encodeURIComponent(startDate) + "&end_date=" + encodeURIComponent(endDate) + "&compare=true";
    const reportsUrl = "/commerce/businesses/" + businessId + "/commercial/reports?limit=20";
    const modelsUrl = "/commerce/businesses/" + businessId + "/commercial/models";
    Promise.all([
      api<{ summary: Summary }>(summaryUrl),
      api<{ reports: Report[] }>(reportsUrl),
      api<ModelCatalog>(modelsUrl),
    ]).then(([summaryPayload, reportsPayload, modelPayload]) => {
      if (!active) return;
      setSummary(summaryPayload.summary);
      setReports(Array.isArray(reportsPayload.reports) ? reportsPayload.reports : []);
      const available = Array.isArray(modelPayload.models) ? modelPayload.models : [];
      setModels(available);
      setModel(current => current && available.some(item => item.id === current) ? current : (available[0] ? available[0].id : ""));
      setProvider(modelPayload.provider || "");
      setPackId(modelPayload.pack_id || "");
      setModelError(available.length ? "" : "Aucun modèle IA facturable n'est disponible pour ton pack actuel.");
    }).catch(err => {
      if (active) setError(err instanceof Error ? err.message : "Impossible de charger le bilan.");
    }).finally(() => {
      if (active) setLoading(false);
    });
    return () => { active = false; };
  }, [businessId, startDate, endDate, api]);

  const generateReport = async () => {
    if (!businessId || !model) {
      setNotice("Sélectionne un modèle IA disponible pour ton pack.");
      return;
    }
    setReportBusy(true);
    setNotice("");
    setInsufficientCredits(false);
    setActiveReport(null);
    try {
      const payload = await api<{ report: Report }>("/commerce/businesses/" + businessId + "/commercial/reports", {
        method: "POST",
        body: JSON.stringify({ start_date: startDate, end_date: endDate, model }),
      });
      setActiveReport(payload.report);
      await loadReports(businessId);
      setNotice("L'interprétation a été générée et facturée selon le tarif du Chat principal.");
    } catch (err) {
      const status = (err as Error & { status?: number }).status;
      if (status === 402) {
        setInsufficientCredits(true);
        setNotice("Crédits insuffisants. Le bilan chiffré reste disponible ; recharge tes crédits ORIA pour demander une interprétation.");
      } else {
        setNotice(err instanceof Error ? err.message : "La génération du rapport a échoué.");
      }
    } finally {
      setReportBusy(false);
    }
  };

  const openReport = async (reportId: string) => {
    if (!businessId) return;
    try {
      const payload = await api<{ report: Report }>("/commerce/businesses/" + businessId + "/commercial/reports/" + reportId);
      setActiveReport(payload.report);
    } catch (err) {
      setNotice(err instanceof Error ? err.message : "Impossible d'ouvrir ce rapport.");
    }
  };

  const currencyEntries = Object.entries(summary ? summary.finances.by_currency : {});
  const selectedBusiness = businesses.find(row => row.id === businessId);
  const maxTrend = Math.max(1, ...(summary ? summary.trends : []).map(row => row.operations + row.new_customers + row.payments_confirmed));

  return (
    <main className="min-h-screen bg-background text-foreground">
      <header className="sticky top-0 z-30 border-b border-border bg-background/90 backdrop-blur-xl">
        <div className="mx-auto flex max-w-[1440px] items-center justify-between gap-3 px-4 py-3 sm:px-6">
          <div className="flex min-w-0 items-center gap-3">
            <Link href="/commerce" aria-label="Retour à ORIA Activité" className="grid size-9 shrink-0 place-items-center rounded-xl border border-border hover:bg-surface-secondary">
              <ArrowLeft size={17} />
            </Link>
            <div className="grid size-9 shrink-0 place-items-center rounded-xl bg-foreground text-background"><BarChart3 size={18} /></div>
            <div className="min-w-0">
              <p className="text-sm font-semibold tracking-tight">ORIA <span className="font-normal text-muted">/ Activité</span></p>
              <p className="hidden text-[11px] text-muted sm:block">Bilan commercial global</p>
            </div>
          </div>
          <div className="flex items-center gap-2">
            <Link href="/commerce/operations" className="hidden rounded-xl border border-border px-3 py-2 text-xs font-semibold hover:bg-surface-secondary sm:inline-flex">Opérations</Link>
            <select aria-label="Activité sélectionnée" value={businessId} onChange={event => setBusinessId(event.target.value)} className="max-w-[190px] rounded-xl border border-border bg-surface px-3 py-2 text-xs font-semibold">
              {businesses.map(row => <option key={row.id} value={row.id}>{row.name}</option>)}
            </select>
          </div>
        </div>
      </header>

      <div className="mx-auto max-w-[1440px] px-4 py-6 sm:px-6 lg:py-8">
        <div className="mb-6 flex flex-wrap items-end justify-between gap-4">
          <div>
            <p className="text-[11px] font-semibold uppercase tracking-[0.2em] text-muted">{selectedBusiness ? selectedBusiness.name : "ACTIVITÉ"}</p>
            <h1 className="mt-2 text-2xl font-semibold tracking-tight sm:text-3xl">Bilan commercial</h1>
            <p className="mt-1 max-w-2xl text-sm text-muted">Les chiffres de l&apos;activité, calculés à partir des clients, opérations, paiements, catalogue et billetterie. L&apos;Assistant reste facultatif.</p>
          </div>
          <button type="button" onClick={() => void refresh(businessId, startDate, endDate)} disabled={refreshing || !businessId} className="inline-flex items-center gap-2 rounded-xl border border-border px-3 py-2.5 text-xs font-semibold hover:bg-surface-secondary disabled:opacity-50">
            <RefreshCw size={14} className={refreshing ? "animate-spin" : ""} /> Actualiser
          </button>
        </div>

        <section className="mb-5 rounded-2xl border border-border bg-surface p-4">
          <div className="flex flex-wrap items-end gap-3">
            <label className="grid gap-1 text-xs font-medium text-muted">Du
              <input type="date" value={startDate} max={endDate} onChange={event => setStartDate(event.target.value)} className="rounded-xl border border-border bg-background px-3 py-2 text-sm text-foreground" />
            </label>
            <label className="grid gap-1 text-xs font-medium text-muted">Au
              <input type="date" value={endDate} min={startDate} onChange={event => setEndDate(event.target.value)} className="rounded-xl border border-border bg-background px-3 py-2 text-sm text-foreground" />
            </label>
            <div className="flex flex-wrap gap-2">
              <button type="button" onClick={() => { const range = rangeForDays(7); setStartDate(range.start); setEndDate(range.end); }} className="rounded-lg border border-border px-3 py-2 text-xs hover:bg-surface-secondary">7 jours</button>
              <button type="button" onClick={() => { const range = rangeForDays(30); setStartDate(range.start); setEndDate(range.end); }} className="rounded-lg border border-border px-3 py-2 text-xs hover:bg-surface-secondary">30 jours</button>
              <button type="button" onClick={() => { const now = new Date(); setStartDate(isoDate(new Date(now.getFullYear(), now.getMonth(), 1))); setEndDate(isoDate(now)); }} className="rounded-lg border border-border px-3 py-2 text-xs hover:bg-surface-secondary">Ce mois</button>
            </div>
            <p className="ml-auto text-[11px] text-muted">Fuseau : {summary ? summary.period.timezone : (selectedBusiness?.timezone || "Africa/Libreville")}</p>
          </div>
        </section>

        {error && <div role="alert" className="mb-5 rounded-xl border border-red-300 bg-red-50 px-4 py-3 text-sm text-red-800">{error}</div>}
        {notice && <div role="status" className="mb-5 rounded-xl border border-border bg-surface px-4 py-3 text-sm text-muted-strong">{notice}{insufficientCredits && <p className="mt-2"><Link href="/chat" className="font-semibold underline underline-offset-4">Accéder au Chat pour recharger tes crédits</Link></p>}</div>}

        {loading ? (
          <div className="flex min-h-[260px] items-center justify-center gap-3 text-sm text-muted"><LoaderCircle size={18} className="animate-spin" /> Calcul du bilan commercial…</div>
        ) : !businessId ? (
          <div className="rounded-2xl border border-border bg-surface p-8 text-center">
            <h2 className="font-semibold">Aucune activité disponible</h2>
            <p className="mt-2 text-sm text-muted">Crée une activité ou demande à son propriétaire de t&apos;y donner accès.</p>
            <Link href="/commerce" className="mt-4 inline-flex rounded-xl bg-foreground px-4 py-2.5 text-sm font-semibold text-background">Ouvrir ORIA Activité</Link>
          </div>
        ) : !summary ? (
          <div className="rounded-2xl border border-border bg-surface p-8 text-center text-sm text-muted">Aucune donnée disponible pour cette période.</div>
        ) : (
          <div className="space-y-5">
            <section className="grid gap-3 sm:grid-cols-2 xl:grid-cols-4">
              <Metric label="Clients enregistrés" value={numberLabel(summary.crm.customers_total)} detail={numberLabel(summary.crm.new_customers) + " nouveaux sur la période"} icon={<Users size={18} />} />
              <Metric label="Prospects" value={numberLabel(summary.crm.prospects)} detail={numberLabel(summary.crm.recurring_customers) + " clients récurrents"} icon={<Users size={18} />} />
              <Metric label="Opérations" value={numberLabel(summary.operations.total)} detail={numberLabel(summary.operations.completed) + " terminées · " + numberLabel(summary.operations.in_progress) + " en cours"} icon={<BarChart3 size={18} />} />
              <Metric label="Interactions CRM" value={numberLabel(summary.crm.interactions)} detail={numberLabel(summary.crm.active_customers) + " clients actifs"} icon={<CalendarDays size={18} />} />
            </section>

            <section className="rounded-2xl border border-border bg-surface p-4 sm:p-5">
              <div className="mb-4 flex flex-wrap items-center justify-between gap-3">
                <div><h2 className="text-sm font-semibold">Situation financière</h2><p className="mt-1 text-xs text-muted">Encaissements et remboursements confirmés uniquement. Chaque devise reste indépendante.</p></div>
                <CircleDollarSign size={18} className="text-muted" />
              </div>
              {currencyEntries.length ? (
                <div className="grid gap-3 md:grid-cols-2 xl:grid-cols-3">
                  {currencyEntries.map(([currency, bucket]) => <div key={currency} className="rounded-xl border border-border p-4">
                    <div className="flex items-center justify-between"><span className="text-xs font-semibold">{currency}</span><span className="text-[10px] text-muted">{numberLabel(bucket.operations_count)} opérations</span></div>
                    <p className="mt-4 text-[11px] text-muted">Net encaissé</p>
                    <p className="mt-1 text-2xl font-semibold tracking-tight tabular-nums">{amountLabel(bucket.net_collected_total, currency)}</p>
                    <div className="mt-4 grid grid-cols-2 gap-3 border-t border-border pt-3">
                      <Value label="Montant prévu" value={amountLabel(bucket.planned_total, currency)} />
                      <Value label="Avances reçues" value={amountLabel(bucket.advances_received, currency)} />
                      <Value label="Solde à recevoir" value={amountLabel(bucket.outstanding_total, currency)} />
                      <Value label="Remboursements" value={amountLabel(bucket.refunds_total, currency)} />
                    </div>
                  </div>)}
                </div>
              ) : <p className="rounded-xl bg-surface-secondary p-5 text-sm text-muted">Aucun mouvement financier confirmé sur cette période.</p>}
              <p className="mt-4 rounded-xl bg-surface-secondary p-3 text-xs leading-5 text-muted">{summary.finances.basis}</p>
            </section>

            <section className="grid gap-4 xl:grid-cols-2">
              <div className="rounded-2xl border border-border bg-surface p-4 sm:p-5">
                <div className="mb-4 flex items-center gap-2"><Package size={18} className="text-muted" /><div><h2 className="text-sm font-semibold">Catalogue</h2><p className="text-xs text-muted">État actuel et meilleures ventes de la période</p></div></div>
                <div className="grid grid-cols-3 gap-2">
                  <Mini label="Fiches" value={summary.catalog.items_total} />
                  <Mini label="Épuisés" value={summary.catalog.sold_out} />
                  <Mini label="Stock limité" value={summary.catalog.limited} />
                </div>
                <div className="mt-4 space-y-2">
                  {summary.catalog.top_sellers.slice(0, 5).map((item, index) => <div key={item.name + "-" + item.currency + "-" + index} className="flex items-center justify-between gap-3 border-b border-border pb-2 text-xs last:border-0"><span className="min-w-0 truncate">{item.name} <span className="text-muted">({item.currency})</span></span><span className="shrink-0 text-muted">{numberLabel(Number(item.quantity_sold))} vendus</span></div>)}
                  {!summary.catalog.top_sellers.length && <p className="text-xs text-muted">Pas encore de vente reliée au catalogue.</p>}
                </div>
              </div>
              <div className="rounded-2xl border border-border bg-surface p-4 sm:p-5">
                <div className="mb-4 flex items-center gap-2"><Ticket size={18} className="text-muted" /><div><h2 className="text-sm font-semibold">Événements et billetterie</h2><p className="text-xs text-muted">Événements avec ou sans Assistant</p></div></div>
                <div className="grid grid-cols-3 gap-2">
                  <Mini label="Événements" value={summary.ticketing.events} />
                  <Mini label="Billets vendus" value={summary.ticketing.tickets_sold} />
                  <Mini label="Entrées validées" value={summary.ticketing.check_ins} />
                </div>
                <div className="mt-4 flex flex-wrap gap-4 text-xs text-muted">
                  <span>{numberLabel(summary.ticketing.orders_created)} commandes</span>
                  <span>{numberLabel(summary.ticketing.awaiting_payment_orders)} paiements en attente</span>
                  <span>{numberLabel(summary.ticketing.refunded_orders)} remboursées</span>
                </div>
                <p className="mt-4 rounded-xl bg-surface-secondary p-3 text-xs leading-5 text-muted">{summary.ticketing.revenue_basis}</p>
              </div>
            </section>

            <section className="rounded-2xl border border-border bg-surface p-4 sm:p-5">
              <div className="mb-4 flex items-center gap-2"><CalendarDays size={18} className="text-muted" /><div><h2 className="text-sm font-semibold">Évolution quotidienne</h2><p className="text-xs text-muted">Nouveaux clients, opérations et paiements confirmés</p></div></div>
              {summary.trends.length ? <div className="space-y-3">
                {summary.trends.slice(-14).map(row => <div key={row.date} className="grid grid-cols-[54px_1fr] items-center gap-3 text-xs">
                  <span className="text-muted">{shortDate(row.date)}</span>
                  <div className="space-y-1">
                    <div className="flex h-2 overflow-hidden rounded-full bg-surface-secondary">
                      <div className="h-full bg-foreground/70" style={{ width: (row.operations / maxTrend * 100) + "%" }} />
                    </div>
                    <div className="flex flex-wrap gap-3 text-[10px] text-muted"><span>{numberLabel(row.operations)} opérations</span><span>{numberLabel(row.new_customers)} clients</span><span>{numberLabel(row.payments_confirmed)} paiements</span></div>
                  </div>
                </div>)}
              </div> : <p className="text-xs text-muted">Aucune activité quotidienne sur cette période.</p>}
            </section>

            {summary.assistant.available && <section className="rounded-2xl border border-border bg-surface p-4 sm:p-5">
              <div className="mb-3 flex items-center justify-between gap-3"><div><h2 className="text-sm font-semibold">Performance ORIA Assistant</h2><p className="text-xs text-muted">Module complémentaire détecté pour cette activité</p></div><Sparkles size={18} className="text-muted" /></div>
              <div className="grid gap-3 sm:grid-cols-3">
                <Metric label="Assistants actifs" value={numberLabel(summary.assistant.active_assistants)} detail="Rattachés à cette activité" icon={<Sparkles size={18} />} />
                <Metric label="Conversations" value={numberLabel(summary.assistant.conversations)} detail="Sur la période" icon={<Users size={18} />} />
                <Metric label="Demandes reçues" value={numberLabel(summary.assistant.requests)} detail="Sur la période" icon={<FileText size={18} />} />
              </div>
            </section>}

            <section className="grid gap-4 xl:grid-cols-[minmax(0,1.2fr)_minmax(320px,0.8fr)]">
              <div className="rounded-2xl border border-border bg-surface p-4 sm:p-5">
                <div className="mb-4 flex items-center gap-2"><Sparkles size={18} className="text-muted" /><div><h2 className="text-sm font-semibold">Interprétation IA</h2><p className="text-xs text-muted">Analyse agrégée facturée avec les crédits du Chat principal. Aucune identité client n&apos;est transmise.</p></div></div>
                {modelError && <p role="status" className="mb-3 rounded-xl bg-surface-secondary p-3 text-xs text-muted">{modelError}</p>}
                <div className="flex flex-wrap items-end gap-3">
                  <label className="grid min-w-[220px] flex-1 gap-1 text-xs font-medium text-muted">Modèle IA
                    <select value={model} onChange={event => setModel(event.target.value)} disabled={!models.length} className="rounded-xl border border-border bg-background px-3 py-2.5 text-sm text-foreground">
                      {models.map(option => <option key={option.id} value={option.id}>{option.label}</option>)}
                    </select>
                  </label>
                  <button type="button" disabled={!models.length || reportBusy || refreshing} onClick={() => void generateReport()} className="inline-flex items-center gap-2 rounded-xl bg-foreground px-4 py-2.5 text-xs font-semibold text-background disabled:opacity-50">
                    {reportBusy ? <LoaderCircle size={15} className="animate-spin" /> : <Sparkles size={15} />} Générer l&apos;interprétation
                  </button>
                </div>
                <p className="mt-3 text-[11px] text-muted">Fournisseur : {provider || "—"} · Pack : {packId || "—"} · Aucun rapport IA gratuit.</p>
                {activeReport && activeReport.analysis_content && activeReport.analysis_content.markdown && <div className="mt-5 border-t border-border pt-4"><OriaRichMessage content={activeReport.analysis_content.markdown} /></div>}
                {activeReport && activeReport.analysis_content && activeReport.analysis_content.status && activeReport.analysis_content.status !== "completed" && <p className="mt-4 rounded-xl bg-surface-secondary p-3 text-xs text-muted">État : {activeReport.analysis_content.status}. {activeReport.analysis_content.error || ""}</p>}
                {activeReport && activeReport.analysis_content && activeReport.analysis_content.status === "completed" && <p className="mt-4 text-[10px] text-muted">{numberLabel(activeReport.analysis_content.credits_consumed)} crédits consommés · Coût API : {activeReport.analysis_content.actual_api_cost_xaf ? amountLabel(activeReport.analysis_content.actual_api_cost_xaf, "XAF") : "non disponible"}</p>}
              </div>
              <div className="rounded-2xl border border-border bg-surface p-4 sm:p-5">
                <div className="mb-4 flex items-center gap-2"><FileText size={18} className="text-muted" /><div><h2 className="text-sm font-semibold">Historique des bilans IA</h2><p className="text-xs text-muted">Rapports enregistrés pour cette activité</p></div></div>
                <div className="space-y-2">
                  {reports.map(report => <button key={report.id} type="button" onClick={() => void openReport(report.id)} className="w-full rounded-xl border border-border p-3 text-left hover:bg-surface-secondary">
                    <span className="block text-xs font-semibold">{report.period_start} → {report.period_end}</span>
                    <span className="mt-1 block text-[10px] text-muted">{dateLabel(report.generated_at || report.created_at)} · {report.analysis_content && report.analysis_content.status ? report.analysis_content.status : "Rapport"}</span>
                  </button>)}
                  {!reports.length && <p className="rounded-xl bg-surface-secondary p-4 text-xs text-muted">Aucun rapport IA enregistré.</p>}
                </div>
              </div>
            </section>

            <p className="text-[11px] leading-5 text-muted">Les encaissements sont calculés à partir des paiements confirmés du grand livre. Les billets y sont déjà inclus une seule fois. Le bilan chiffré reste disponible sans Assistant et sans crédits IA.</p>
          </div>
        )}
      </div>
    </main>
  );
}

function Metric({ label, value, detail, icon }: { label: string; value: string; detail: string; icon: ReactNode }) {
  return <div className="rounded-2xl border border-border bg-surface p-4"><div className="flex items-center justify-between gap-3"><span className="text-xs text-muted">{label}</span><span className="text-muted">{icon}</span></div><p className="mt-3 text-2xl font-semibold tracking-tight tabular-nums">{value}</p><p className="mt-1 text-[11px] text-muted">{detail}</p></div>;
}
function Mini({ label, value }: { label: string; value: number }) {
  return <div className="rounded-xl bg-surface-secondary p-3"><p className="text-[10px] text-muted">{label}</p><p className="mt-1 text-xl font-semibold tabular-nums">{numberLabel(value)}</p></div>;
}
function Value({ label, value }: { label: string; value: string }) {
  return <div><p className="text-[10px] text-muted">{label}</p><p className="mt-1 text-sm font-semibold tabular-nums">{value}</p></div>;
}
