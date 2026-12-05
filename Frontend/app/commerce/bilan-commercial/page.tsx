"use client";

import dynamic from "next/dynamic";
import { useCallback, useEffect, useMemo, useState } from "react";
import Link from "next/link";
import {
  Activity, ArrowDownRight, ArrowUpRight, BarChart3, CalendarDays, CircleDollarSign,
  FileText, LoaderCircle, RefreshCw, Sparkles, Users, Wallet,
} from "lucide-react";
import { createClient } from "@/lib/supabase/client";
import { OriaRichMessage } from "@/components/oria-chat/OriaRichMessage";

const API_URL = (process.env.NEXT_PUBLIC_API_URL || "https://lbv-connect-api.onrender.com").replace(/\/$/, "");
const ReactECharts = dynamic(() => import("echarts-for-react"), { ssr: false });

type Business = { id: string; name: string; currency: string; member_role?: string };
type ModelOption = { id: string; label: string };
type ModelCatalog = {
  success: boolean;
  provider: string;
  pack_id: string;
  models: ModelOption[];
  unavailable_due_to_billing_config?: Array<{ id: string; label: string; reason: string }>;
};
type Finance = {
  confirmed_inflow: number;
  refunds: number;
  net_collected: number;
  pending_amount: number;
  confirmed_payments: number;
  confirmed_refunds: number;
  outstanding_balance: number;
  operation_value: number;
};
type Summary = {
  period: { start: string; end: string; timezone: string };
  activity: { currency: string; business_type?: string | null };
  customers: {
    total: number; new_in_period: number; prospects: number; customers: number;
    inactive: number; archived: number; recurring_in_period: number;
    interactions_in_period: number; interactions_by_type: Record<string, number>;
  };
  operations: {
    total: number; by_type: Record<string, number>; by_status: Record<string, number>;
    operation_value_by_currency: Record<string, number>;
    most_sold_items: Array<{ name: string; quantity: number; amount: number }>;
  };
  finances: { by_currency: Record<string, Finance> };
  catalog: { active_items: number; published_items: number; availability: Record<string, number> };
  ticketing: {
    events_total: number; events_active: number; orders_created: number; paid_orders_in_period: number;
    awaiting_payment_orders: number; tickets_reserved: number; tickets_paid: number;
    tickets_issued_in_period: number; entries_validated_in_period: number;
    ticket_stock_total: number; revenue_by_currency: Record<string, number>;
  };
  assistant: {
    available: boolean; conversations_in_period: number;
    requests_in_period: number; requests_by_status: Record<string, number>;
  };
  trends: Array<{
    date: string; operations: number; ticket_orders: number;
    net_collected_by_currency: Record<string, number>;
  }>;
  comparison?: {
    previous_period: { start: string; end: string };
    metrics: Record<string, { current: number; previous: number; absolute_change: number; percentage_change: number | null }>;
    net_collected_by_currency: Record<string, {
      current_net_collected: number; previous_net_collected: number;
      absolute_change: number; percentage_change: number | null;
    }>;
  } | null;
  privacy: { ai_snapshot_contains_customer_identity: false; description: string };
};
type CommercialReport = {
  id: string;
  business_id?: string | null;
  period_start: string;
  period_end: string;
  generated_at?: string;
  analysis_content?: {
    status?: string;
    markdown?: string;
    provider?: string;
    model?: string;
    credits_consumed?: number;
    actual_api_cost_xaf?: string | null;
    error?: string;
  };
};

function localISO(date: Date) {
  const offset = date.getTimezoneOffset();
  const local = new Date(date.getTime() - offset * 60000);
  return local.toISOString().slice(0, 10);
}
function defaultRange() {
  const end = new Date();
  const start = new Date(end);
  start.setDate(start.getDate() - 29);
  return { start: localISO(start), end: localISO(end) };
}
function numberLabel(value: number | null | undefined) {
  if (value === null || value === undefined || !Number.isFinite(value)) return "—";
  return new Intl.NumberFormat("fr-GA", { maximumFractionDigits: 1 }).format(value);
}
function amountLabel(value: number | string | null | undefined, currency: string) {
  const amount = Number(value);
  if (value === null || value === undefined || value === "" || !Number.isFinite(amount)) return "—";
  return new Intl.NumberFormat("fr-GA", { maximumFractionDigits: 0 }).format(amount) + " " + currency;
}
function dateLabel(value?: string | null) {
  if (!value) return "—";
  const date = new Date(value.length === 10 ? value + "T12:00:00" : value);
  return Number.isNaN(date.getTime()) ? value : new Intl.DateTimeFormat("fr-GA", { dateStyle: "medium" }).format(date);
}
function changeLabel(value?: { percentage_change: number | null; absolute_change: number } | null) {
  if (!value) return null;
  if (value.percentage_change === null) return numberLabel(value.absolute_change) + " vs période précédente";
  const sign = value.percentage_change > 0 ? "+" : "";
  return sign + numberLabel(value.percentage_change) + " % vs période précédente";
}
function MetricCard({ title, value, detail, change, icon: Icon }: {
  title: string; value: string; detail?: string; change?: string | null; icon: typeof Activity;
}) {
  return (
    <section className="rounded-2xl border border-border bg-surface p-4 sm:p-5">
      <div className="flex items-start justify-between gap-3">
        <p className="text-xs font-medium text-muted">{title}</p>
        <span className="grid size-9 shrink-0 place-items-center rounded-xl bg-surface-secondary text-muted-strong"><Icon size={17} /></span>
      </div>
      <p className="mt-4 text-2xl font-semibold tracking-tight tabular-nums sm:text-3xl">{value}</p>
      {detail && <p className="mt-1.5 text-[11px] leading-5 text-muted">{detail}</p>}
      {change && <p className="mt-2 text-[11px] text-muted">{change}</p>}
    </section>
  );
}

export default function ActivityCommercialDashboardPage() {
  const supabase = useMemo(() => createClient(), []);
  const range = useMemo(() => defaultRange(), []);
  const [businesses, setBusinesses] = useState<Business[]>([]);
  const [businessId, setBusinessId] = useState("");
  const [startDate, setStartDate] = useState(range.start);
  const [endDate, setEndDate] = useState(range.end);
  const [summary, setSummary] = useState<Summary | null>(null);
  const [models, setModels] = useState<ModelOption[]>([]);
  const [model, setModel] = useState("");
  const [provider, setProvider] = useState("");
  const [packId, setPackId] = useState("");
  const [unavailableModels, setUnavailableModels] = useState<NonNullable<ModelCatalog["unavailable_due_to_billing_config"]>>([]);
  const [reports, setReports] = useState<CommercialReport[]>([]);
  const [activeReport, setActiveReport] = useState<CommercialReport | null>(null);
  const [loading, setLoading] = useState(true);
  const [refreshing, setRefreshing] = useState(false);
  const [reportBusy, setReportBusy] = useState(false);
  const [error, setError] = useState("");
  const [modelError, setModelError] = useState("");
  const [notice, setNotice] = useState("");

  const api = useCallback(async <T,>(path: string, init: RequestInit = {}): Promise<T> => {
    const { data: { session } } = await supabase.auth.getSession();
    if (!session?.access_token) throw new Error("Session ORIA expirée. Reconnecte-toi.");
    const headers = new Headers(init.headers);
    headers.set("Content-Type", "application/json");
    headers.set("Authorization", "Bearer " + session.access_token);
    let response: Response;
    try {
      response = await fetch(API_URL + path, { ...init, headers, cache: "no-store" });
    } catch {
      throw new Error("Le backend ORIA est inaccessible. Vérifie la connexion au service.");
    }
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

  const loadSummary = useCallback(async () => {
    if (!businessId || !startDate || !endDate || endDate < startDate) return;
    const params = new URLSearchParams({ start_date: startDate, end_date: endDate, compare: "true" });
    const payload = await api<{ summary: Summary }>(
      `/commerce/businesses/${businessId}/bilan/summary?${params.toString()}`,
    );
    setSummary(payload.summary);
  }, [api, businessId, startDate, endDate]);

  const loadModels = useCallback(async () => {
    if (!businessId) return;
    setModelError("");
    try {
      const payload = await api<ModelCatalog>(`/commerce/businesses/${businessId}/bilan/models`);
      setModels(Array.isArray(payload.models) ? payload.models : []);
      setModel(current => current && payload.models?.some(item => item.id === current) ? current : payload.models?.[0]?.id || "");
      setProvider(payload.provider || "");
      setPackId(payload.pack_id || "");
      setUnavailableModels(payload.unavailable_due_to_billing_config || []);
    } catch (err) {
      setModels([]); setModel("");
      setModelError(err instanceof Error ? err.message : "Impossible de charger les modèles IA.");
    }
  }, [api, businessId]);

  const loadReports = useCallback(async () => {
    if (!businessId) return;
    const payload = await api<{ reports: CommercialReport[] }>(
      `/commerce/businesses/${businessId}/bilan/reports?limit=20&offset=0`,
    );
    setReports(Array.isArray(payload.reports) ? payload.reports : []);
  }, [api, businessId]);

  const refresh = useCallback(async (showSpinner = true) => {
    if (!businessId) return;
    if (showSpinner) setRefreshing(true);
    setError("");
    try {
      await Promise.all([loadSummary(), loadModels(), loadReports()]);
    } catch (err) {
      setError(err instanceof Error ? err.message : "Impossible d'actualiser le bilan.");
    } finally {
      setRefreshing(false);
    }
  }, [businessId, loadModels, loadReports, loadSummary]);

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
    void Promise.resolve().then(() => refresh(false)).catch(err => {
      if (active) setError(err instanceof Error ? err.message : "Impossible de charger le bilan.");
    });
    return () => { active = false; };
  }, [businessId, refresh]);

  useEffect(() => {
    if (!businessId || !summary) return;
    let active = true;
    void Promise.resolve().then(loadSummary).catch(err => {
      if (active) setError(err instanceof Error ? err.message : "Impossible de calculer les indicateurs.");
    });
    return () => { active = false; };
  }, [businessId, startDate, endDate, loadSummary]);

  async function generateReport() {
    if (!businessId || !model || !startDate || !endDate || endDate < startDate) return;
    setReportBusy(true); setError(""); setNotice(""); setActiveReport(null);
    try {
      const result = await api<{ report: CommercialReport }>(
        `/commerce/businesses/${businessId}/bilan/reports`,
        {
          method: "POST",
          body: JSON.stringify({ start_date: startDate, end_date: endDate, model }),
        },
      );
      setActiveReport(result.report);
      setNotice("Le rapport a été généré et les crédits correspondants ont été décomptés.");
      await loadReports();
    } catch (err) {
      setError(err instanceof Error ? err.message : "La génération du rapport a échoué.");
    } finally { setReportBusy(false); }
  }

  async function openReport(report: CommercialReport) {
    if (!businessId) return;
    setError("");
    try {
      const result = await api<{ report: CommercialReport }>(
        `/commerce/businesses/${businessId}/bilan/reports/${report.id}`,
      );
      setActiveReport(result.report);
    } catch (err) {
      setError(err instanceof Error ? err.message : "Impossible de charger ce rapport.");
    }
  }

  const financeRows = Object.entries(summary?.finances?.by_currency || {}).sort(([a], [b]) => a.localeCompare(b));
  const option = useMemo(() => ({
    tooltip: { trigger: "axis" },
    legend: { top: 0, textStyle: { fontSize: 11 } },
    grid: { left: 38, right: 16, top: 38, bottom: 42 },
    xAxis: { type: "category", data: summary?.trends?.map(item => item.date.slice(5)) || [], axisLabel: { fontSize: 10 } },
    yAxis: { type: "value", minInterval: 1, axisLabel: { fontSize: 10 } },
    series: [
      { name: "Opérations", type: "line", smooth: true, data: summary?.trends?.map(item => item.operations) || [] },
      { name: "Commandes billets", type: "line", smooth: true, data: summary?.trends?.map(item => item.ticket_orders) || [] },
    ],
  }), [summary]);

  const selectedBusiness = businesses.find(item => item.id === businessId) || null;
  const invalidPeriod = !startDate || !endDate || endDate < startDate;
  const reportMarkdown = activeReport?.analysis_content?.markdown || "";

  if (loading) return <main className="grid min-h-screen place-items-center text-muted"><LoaderCircle size={24} className="animate-spin" /></main>;

  return (
    <main className="min-h-screen bg-background px-4 py-6 text-foreground sm:px-6 lg:px-8">
      <div className="mx-auto max-w-7xl">
        <header className="flex flex-wrap items-start justify-between gap-4">
          <div>
            <p className="text-xs font-semibold uppercase tracking-[0.15em] text-muted">ORIA Activité</p>
            <h1 className="mt-1 text-2xl font-semibold tracking-tight sm:text-3xl">Bilan commercial</h1>
            <p className="mt-2 max-w-2xl text-sm leading-6 text-muted">Une lecture chiffrée de l&apos;activité : clients, opérations, encaissements, catalogue, billetterie et Assistant lorsqu&apos;il est actif.</p>
          </div>
          <button type="button" onClick={() => void refresh()} disabled={!businessId || refreshing} className="inline-flex items-center gap-2 rounded-xl border border-border px-3 py-2.5 text-xs font-semibold disabled:opacity-40">
            {refreshing ? <LoaderCircle size={14} className="animate-spin" /> : <RefreshCw size={14} />} Actualiser
          </button>
        </header>

        <section className="mt-5 grid gap-3 rounded-2xl border border-border bg-surface p-4 sm:grid-cols-[minmax(220px,1fr)_repeat(2,minmax(150px,220px))]">
          <label className="grid gap-1 text-[10px] font-semibold text-muted">Activité sélectionnée
            <select value={businessId} onChange={event => { setBusinessId(event.target.value); setSummary(null); setActiveReport(null); }} className="rounded-xl border border-border bg-background px-3 py-2.5 text-sm text-foreground">
              {businesses.map(item => <option key={item.id} value={item.id}>{item.name}</option>)}
            </select>
          </label>
          <label className="grid gap-1 text-[10px] font-semibold text-muted">Du
            <input type="date" value={startDate} max={endDate || undefined} onChange={event => setStartDate(event.target.value)} className="rounded-xl border border-border bg-background px-3 py-2.5 text-sm text-foreground" />
          </label>
          <label className="grid gap-1 text-[10px] font-semibold text-muted">Au
            <input type="date" value={endDate} min={startDate || undefined} onChange={event => setEndDate(event.target.value)} className="rounded-xl border border-border bg-background px-3 py-2.5 text-sm text-foreground" />
          </label>
        </section>

        {error && <div role="alert" className="mt-4 rounded-xl border border-red-300 bg-red-50 px-4 py-3 text-sm text-red-800">{error}</div>}
        {notice && <div role="status" className="mt-4 rounded-xl border border-border bg-surface-secondary px-4 py-3 text-sm">{notice}</div>}

        {!businessId ? (
          <section className="mt-6 rounded-2xl border border-dashed border-border bg-surface p-8 text-center">
            <h2 className="font-semibold">Aucune activité disponible</h2>
            <p className="mt-2 text-sm text-muted">Crée une activité depuis ton espace ORIA Activité pour commencer à suivre tes résultats.</p>
            <Link href="/commerce" className="mt-4 inline-flex rounded-xl bg-foreground px-4 py-2.5 text-xs font-semibold text-background">Créer mon activité</Link>
          </section>
        ) : invalidPeriod ? (
          <p className="mt-5 rounded-xl border border-amber-300 bg-amber-50 px-4 py-3 text-sm text-amber-900">Choisis une période valide. La période maximale est de 366 jours.</p>
        ) : summary ? (
          <>
            <div className="mt-5 flex flex-wrap items-center justify-between gap-3">
              <p className="text-xs text-muted">Période du {dateLabel(summary.period.start)} au {dateLabel(summary.period.end)} · fuseau {summary.period.timezone}</p>
              <span className="rounded-full border border-border px-3 py-1.5 text-[10px] text-muted">{selectedBusiness?.currency || summary.activity.currency} · {selectedBusiness?.member_role || "membre"}</span>
            </div>

            <section className="mt-4 grid gap-3 sm:grid-cols-2 xl:grid-cols-4">
              <MetricCard title="Clients enregistrés" value={numberLabel(summary.customers.total)} detail={numberLabel(summary.customers.new_in_period) + " nouveau(x) sur la période"} change={changeLabel(summary.comparison?.metrics?.new_customers)} icon={Users} />
              <MetricCard title="Opérations commerciales" value={numberLabel(summary.operations.total)} detail={Object.entries(summary.operations.by_type).map(([key,value]) => (TYPE_NAMES[key] || key) + " " + value).join(" · ") || "Aucune opération"} change={changeLabel(summary.comparison?.metrics?.operations)} icon={Activity} />
              <MetricCard title="Commandes de billets" value={numberLabel(summary.ticketing.orders_created)} detail={numberLabel(summary.ticketing.paid_orders_in_period) + " commande(s) payée(s)"} change={changeLabel(summary.comparison?.metrics?.ticket_orders)} icon={CalendarDays} />
              <MetricCard title="Éléments au catalogue" value={numberLabel(summary.catalog.active_items)} detail={numberLabel(summary.catalog.published_items) + " publié(s)"} icon={BarChart3} />
            </section>

            <section className="mt-4 rounded-2xl border border-border bg-surface p-4 sm:p-5">
              <div className="flex items-center justify-between gap-3"><div><h2 className="text-sm font-semibold">Situation financière</h2><p className="mt-1 text-xs text-muted">Chaque devise est affichée séparément. Les montants ne sont jamais additionnés entre devises.</p></div><CircleDollarSign size={18} className="text-muted" /></div>
              {financeRows.length === 0 ? <p className="mt-4 rounded-xl bg-surface-secondary p-4 text-xs text-muted">Aucun paiement ou opération financière sur cette période.</p> : <div className="mt-4 grid gap-3 lg:grid-cols-2">{financeRows.map(([currency, values]) => <article key={currency} className="rounded-xl border border-border p-4">
                <div className="flex items-center justify-between"><h3 className="text-sm font-semibold">{currency}</h3><span className="text-[10px] text-muted">{numberLabel(values.confirmed_payments)} versement(s) confirmé(s) · {numberLabel(values.confirmed_refunds)} remboursement(s)</span></div>
                <div className="mt-3 grid grid-cols-2 gap-2 sm:grid-cols-4">
                  <div className="rounded-lg bg-surface-secondary p-3"><p className="text-[10px] text-muted">Net encaissé</p><p className="mt-1 text-base font-semibold tabular-nums">{amountLabel(values.net_collected, currency)}</p></div>
                  <div className="rounded-lg bg-surface-secondary p-3"><p className="text-[10px] text-muted">En attente</p><p className="mt-1 text-base font-semibold tabular-nums">{amountLabel(values.pending_amount, currency)}</p></div>
                  <div className="rounded-lg bg-surface-secondary p-3"><p className="text-[10px] text-muted">Solde à recevoir</p><p className="mt-1 text-base font-semibold tabular-nums">{amountLabel(values.outstanding_balance, currency)}</p></div>
                  <div className="rounded-lg bg-surface-secondary p-3"><p className="text-[10px] text-muted">Valeur opérations</p><p className="mt-1 text-base font-semibold tabular-nums">{amountLabel(values.operation_value, currency)}</p></div>
                </div>
                <p className="mt-2 text-[10px] text-muted">Entrées confirmées : {amountLabel(values.confirmed_inflow, currency)} · Remboursements : {amountLabel(values.refunds, currency)}</p>
              </article>)}</div>}
            </section>

            <section className="mt-4 grid gap-4 xl:grid-cols-[minmax(0,1.2fr)_minmax(280px,0.8fr)]">
              <div className="rounded-2xl border border-border bg-surface p-4 sm:p-5">
                <div><h2 className="text-sm font-semibold">Évolution de l&apos;activité</h2><p className="mt-1 text-xs text-muted">Nombre d&apos;opérations et commandes de billets par jour</p></div>
                <div className="mt-3 h-[280px]"><ReactECharts option={option} style={{ height: "100%", width: "100%" }} notMerge lazyUpdate /></div>
              </div>
              <div className="rounded-2xl border border-border bg-surface p-4 sm:p-5">
                <h2 className="text-sm font-semibold">Billetterie</h2>
                <p className="mt-1 text-xs text-muted">{numberLabel(summary.ticketing.events_total)} événement(s) · {numberLabel(summary.ticketing.events_active)} actif(s)</p>
                <div className="mt-4 grid grid-cols-2 gap-2">
                  <div className="rounded-xl bg-surface-secondary p-3"><p className="text-[10px] text-muted">Billets réservés</p><p className="mt-1 text-xl font-semibold">{numberLabel(summary.ticketing.tickets_reserved)}</p></div>
                  <div className="rounded-xl bg-surface-secondary p-3"><p className="text-[10px] text-muted">Billets payés</p><p className="mt-1 text-xl font-semibold">{numberLabel(summary.ticketing.tickets_paid)}</p></div>
                  <div className="rounded-xl bg-surface-secondary p-3"><p className="text-[10px] text-muted">Entrées validées</p><p className="mt-1 text-xl font-semibold">{numberLabel(summary.ticketing.entries_validated_in_period)}</p></div>
                  <div className="rounded-xl bg-surface-secondary p-3"><p className="text-[10px] text-muted">En attente</p><p className="mt-1 text-xl font-semibold">{numberLabel(summary.ticketing.awaiting_payment_orders)}</p></div>
                </div>
                <div className="mt-3 space-y-1">{Object.entries(summary.ticketing.revenue_by_currency).map(([currency,value]) => <p key={currency} className="text-xs text-muted">Ventes billets : <strong className="text-foreground">{amountLabel(value, currency)}</strong></p>)}</div>
              </div>
            </section>

            <section className="mt-4 grid gap-4 lg:grid-cols-2">
              <div className="rounded-2xl border border-border bg-surface p-4 sm:p-5">
                <h2 className="text-sm font-semibold">Clients et catalogue</h2>
                <div className="mt-3 grid grid-cols-2 gap-2">
                  <div className="rounded-xl bg-surface-secondary p-3"><p className="text-[10px] text-muted">Prospects</p><p className="mt-1 text-lg font-semibold">{numberLabel(summary.customers.prospects)}</p></div>
                  <div className="rounded-xl bg-surface-secondary p-3"><p className="text-[10px] text-muted">Clients récurrents</p><p className="mt-1 text-lg font-semibold">{numberLabel(summary.customers.recurring_in_period)}</p></div>
                  <div className="rounded-xl bg-surface-secondary p-3"><p className="text-[10px] text-muted">Interactions</p><p className="mt-1 text-lg font-semibold">{numberLabel(summary.customers.interactions_in_period)}</p></div>
                  <div className="rounded-xl bg-surface-secondary p-3"><p className="text-[10px] text-muted">Produits publiés</p><p className="mt-1 text-lg font-semibold">{numberLabel(summary.catalog.published_items)}</p></div>
                </div>
                <p className="mt-3 text-[11px] leading-5 text-muted">Disponibilités : {Object.entries(summary.catalog.availability).map(([key,value]) => (AVAILABILITY[key] || key) + " " + value).join(" · ") || "Aucune donnée"}.</p>
              </div>
              <div className="rounded-2xl border border-border bg-surface p-4 sm:p-5">
                <h2 className="text-sm font-semibold">Éléments les plus vendus</h2>
                {summary.operations.most_sold_items.length === 0 ? <p className="mt-3 text-xs text-muted">Aucune ligne d&apos;opération commerciale enregistrée sur la période.</p> : <div className="mt-3 divide-y divide-border">{summary.operations.most_sold_items.map((item,index) => <div key={item.name} className="flex items-center justify-between gap-3 py-2.5"><div><p className="text-xs font-semibold">{index + 1}. {item.name}</p><p className="mt-1 text-[10px] text-muted">Quantité : {numberLabel(item.quantity)}</p></div><strong className="text-xs">{numberLabel(item.amount)}</strong></div>)}</div>}
              </div>
            </section>

            <section className="mt-4 rounded-2xl border border-border bg-surface p-4 sm:p-5">
              <div className="flex items-start justify-between gap-3"><div><h2 className="text-sm font-semibold">ORIA Assistant</h2><p className="mt-1 text-xs text-muted">Module optionnel : ses demandes et conversations n&apos;effacent jamais les données des autres canaux.</p></div><Sparkles size={18} className="text-muted" /></div>
              {summary.assistant.available ? <div className="mt-3 grid gap-2 sm:grid-cols-3"><div className="rounded-xl bg-surface-secondary p-3"><p className="text-[10px] text-muted">Conversations</p><p className="mt-1 text-xl font-semibold">{numberLabel(summary.assistant.conversations_in_period)}</p></div><div className="rounded-xl bg-surface-secondary p-3"><p className="text-[10px] text-muted">Demandes</p><p className="mt-1 text-xl font-semibold">{numberLabel(summary.assistant.requests_in_period)}</p></div><div className="rounded-xl bg-surface-secondary p-3"><p className="text-[10px] text-muted">Statuts enregistrés</p><p className="mt-1 text-xs">{Object.entries(summary.assistant.requests_by_status).map(([key,value]) => key + " " + value).join(" · ") || "Aucun"}</p></div></div> : <p className="mt-3 rounded-xl bg-surface-secondary p-3 text-xs text-muted">Aucun Assistant n&apos;est rattaché à cette activité. Le reste du bilan fonctionne normalement.</p>}
            </section>

            <section className="mt-4 rounded-2xl border border-border bg-surface p-4 sm:p-5">
              <div className="flex flex-wrap items-start justify-between gap-3">
                <div><h2 className="text-base font-semibold">Interprétation IA</h2><p className="mt-1 max-w-2xl text-xs leading-5 text-muted">Les chiffres sont calculés par le backend. Le modèle ne reçoit que des agrégats sans noms, numéros ni dossiers personnels.</p></div>
                <span className="rounded-full border border-border px-3 py-1.5 text-[10px] text-muted">{provider || "Fournisseur Chat"} · {packId || "Pack actif"}</span>
              </div>
              <div className="mt-4 grid gap-3 sm:grid-cols-[minmax(0,1fr)_auto]">
                <label className="grid gap-1.5 text-xs font-medium text-muted">Modèle autorisé par le fournisseur et le pack
                  <select value={model} onChange={event => setModel(event.target.value)} disabled={!models.length || reportBusy} className="w-full rounded-xl border border-border bg-background px-3 py-3 text-sm text-foreground disabled:opacity-50">
                    {models.length ? models.map(item => <option key={item.id} value={item.id}>{item.label}</option>) : <option value="">Aucun modèle disponible</option>}
                  </select>
                </label>
                <button type="button" onClick={() => void generateReport()} disabled={!model || reportBusy || invalidPeriod} className="inline-flex items-center justify-center gap-2 self-end rounded-xl bg-foreground px-5 py-3 text-sm font-semibold text-background disabled:cursor-not-allowed disabled:opacity-40">
                  {reportBusy ? <LoaderCircle size={16} className="animate-spin" /> : <Sparkles size={16} />} {reportBusy ? "Génération…" : "Générer le bilan"}
                </button>
              </div>
              {modelError && <div role="status" className="mt-3 rounded-xl bg-surface-secondary p-3 text-xs leading-5">{modelError} <Link href="/recharges" className="font-semibold underline underline-offset-2">Voir les packs et recharges</Link></div>}
              {unavailableModels.length > 0 && <p className="mt-3 text-[10px] text-muted">{unavailableModels.length} modèle(s) non proposés, car leur action de facturation n&apos;est pas configurée.</p>}
              {activeReport && <div className="mt-5 rounded-2xl border border-border p-4 sm:p-5">
                <div className="flex flex-wrap items-center justify-between gap-3 border-b border-border pb-3"><div><p className="text-xs font-semibold">Rapport du {dateLabel(activeReport.period_start)} au {dateLabel(activeReport.period_end)}</p><p className="mt-1 text-[10px] text-muted">{activeReport.analysis_content?.provider || "Fournisseur inconnu"} · {activeReport.analysis_content?.model || "Modèle inconnu"} · {activeReport.analysis_content?.status || "État inconnu"}</p></div><span className="rounded-full border border-border px-2.5 py-1 text-[10px] text-muted">{activeReport.analysis_content?.status === "completed" ? "Enregistré" : "À vérifier"}</span></div>
                {reportMarkdown ? <div className="pt-4"><OriaRichMessage content={reportMarkdown} language="fr" /></div> : <p className="pt-4 text-xs leading-5 text-muted">Aucun texte d&apos;analyse n&apos;est disponible pour ce rapport.</p>}
                {activeReport.analysis_content?.error && <p role="alert" className="mt-3 rounded-xl bg-surface-secondary p-3 text-xs">{activeReport.analysis_content.error}</p>}
                <p className="mt-4 border-t border-border pt-3 text-[10px] text-muted">Consommation : {numberLabel(activeReport.analysis_content?.credits_consumed || 0)} crédits · Coût API : {activeReport.analysis_content?.actual_api_cost_xaf ? amountLabel(activeReport.analysis_content.actual_api_cost_xaf, "XAF") : "non disponible"}</p>
              </div>}
            </section>

            <section className="mt-4 rounded-2xl border border-border bg-surface p-4 sm:p-5">
              <div className="flex items-center justify-between gap-3"><div><h2 className="text-sm font-semibold">Historique des bilans</h2><p className="mt-1 text-xs text-muted">Chaque rapport conserve son instantané d&apos;indicateurs au moment de sa génération.</p></div><FileText size={18} className="text-muted" /></div>
              {reports.length === 0 ? <p className="mt-4 rounded-xl bg-surface-secondary p-4 text-xs text-muted">Aucun rapport enregistré pour cette activité.</p> : <div className="mt-4 divide-y divide-border rounded-xl border border-border">{reports.map(report => <button type="button" key={report.id} onClick={() => void openReport(report)} className={`flex w-full flex-wrap items-center justify-between gap-3 p-3 text-left transition hover:bg-surface-secondary ${activeReport?.id === report.id ? "bg-surface-secondary" : ""}`}><span><span className="block text-xs font-semibold">{dateLabel(report.period_start)} — {dateLabel(report.period_end)}</span><span className="mt-1 block text-[10px] text-muted">Généré le {dateLabel(report.generated_at)} · {report.analysis_content?.model || "Modèle indisponible"}</span></span><span className="rounded-full border border-border px-2.5 py-1 text-[10px] text-muted">{report.analysis_content?.status || "Enregistré"}</span></button>)}</div>}
            </section>

            <footer className="pb-4 pt-4 text-center text-[10px] leading-5 text-muted">Les chiffres restent distincts par devise. L&apos;interprétation IA ne modifie jamais les données comptables.</footer>
          </>
        ) : null}
      </div>
    </main>
  );
}

const TYPE_NAMES: Record<string, string> = {
  sale: "Vente", rental: "Location", service: "Prestation",
  reservation: "Réservation", ticketing: "Billetterie", other: "Autre",
};
const AVAILABILITY: Record<string, string> = {
  available: "Disponible", limited: "Stock limité", sold_out: "Épuisé",
  unavailable: "Indisponible", on_request: "Sur réservation",
};
