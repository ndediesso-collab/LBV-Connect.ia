"use client";

import Link from "next/link";
import { useCallback, useEffect, useMemo, useState } from "react";
import { useParams, useRouter } from "next/navigation";
import { ArrowLeft, BarChart3, LoaderCircle, RefreshCw, Wallet } from "lucide-react";
import { organiserApi } from "@/lib/organiser-api";
import { createClient } from "@/lib/supabase";

type DailyPoint = {
  date: string; gross_sales_total: number; refunds_total: number; net_sales_total: number;
  platform_commission_total: number; organizer_net_total: number; tickets_sold: number; refunded_tickets: number;
};
type EventRow = {
  event_id: string; event_title: string; starts_at: string; gross_sales_total: number; refunds_total: number;
  net_sales_total: number; platform_commission_total: number; organizer_net_total: number;
  tickets_sold: number; refunded_tickets: number; paid_orders: number; refunded_orders: number;
};
type CommercialSummary = {
  business_id: string; business_name: string; currency: string;
  period: { start: string; end: string; timezone: string };
  sales: { gross_sales_total: number; platform_commission_total: number; organizer_net_total: number; provider_fee_total: number; paid_orders: number; tickets_sold: number };
  refunds: { gross_refunded_total: number; platform_commission_reversed_total: number; organizer_amount_reversed_total: number; refunded_orders: number; refunded_tickets: number };
  net: { gross_collected_total: number; platform_commission_total: number; organizer_earnings_total: number };
  active_events: number; available_balance: number; daily: DailyPoint[]; by_event: EventRow[];
};

function gabonDate(offset = 0) {
  const parts = new Intl.DateTimeFormat("en-CA", { timeZone: "Africa/Libreville", year: "numeric", month: "2-digit", day: "2-digit" }).formatToParts(new Date());
  const v = Object.fromEntries(parts.map((p) => [p.type, p.value]));
  return new Date(Date.UTC(Number(v.year), Number(v.month) - 1, Number(v.day) + offset)).toISOString().slice(0, 10);
}
function money(value: number, currency = "XAF") {
  return new Intl.NumberFormat("fr-GA").format(value || 0) + (currency === "XAF" ? " FCFA" : " " + currency);
}
function compactMoney(value: number) {
  return new Intl.NumberFormat("fr-GA", { notation: "compact", maximumFractionDigits: 1 }).format(value || 0);
}
function shortDate(value: string) {
  return new Intl.DateTimeFormat("fr-GA", { day: "2-digit", month: "short", timeZone: "Africa/Libreville" }).format(new Date(value + "T12:00:00"));
}
function polyline(values: number[], max: number) {
  const width = 840, height = 220, padX = 24, padY = 18;
  if (!values.length) return "";
  return values.map((value, index) => {
    const x = values.length === 1 ? width / 2 : padX + index * (width - padX * 2) / (values.length - 1);
    const y = height - padY - ((value || 0) / Math.max(max, 1)) * (height - padY * 2);
    return x.toFixed(1) + "," + y.toFixed(1);
  }).join(" ");
}

export default function OrganizerCommercialReportPage() {
  const params = useParams<{ businessId: string }>();
  const businessId = params.businessId;
  const router = useRouter();
  const supabase = useMemo(() => createClient(), []);
  const [startDate, setStartDate] = useState(() => gabonDate(-29));
  const [endDate, setEndDate] = useState(() => gabonDate(0));
  const [summary, setSummary] = useState<CommercialSummary | null>(null);
  const [email, setEmail] = useState("");
  const [loading, setLoading] = useState(true);
  const [refreshing, setRefreshing] = useState(false);
  const [error, setError] = useState("");

  const load = useCallback(async () => {
    if (!startDate || !endDate || endDate < startDate) throw new Error("La date de fin doit être égale ou postérieure à la date de début.");
    const query = new URLSearchParams({ start_date: startDate, end_date: endDate });
    const response = await organiserApi<{ summary: CommercialSummary }>(
      "/commerce/businesses/" + encodeURIComponent(businessId) + "/ticketing/commercial-summary?" + query.toString()
    );
    setSummary(response.summary);
  }, [businessId, endDate, startDate]);

  useEffect(() => {
    let active = true;
    async function boot() {
      try {
        const { data: { session } } = await supabase.auth.getSession();
        if (!session) { router.replace("/organiser/connexion"); return; }
        if (active) setEmail(session.user.email || "");
        await load();
      } catch (err) {
        if (active) setError(err instanceof Error ? err.message : "Impossible de charger le bilan commercial.");
      } finally { if (active) setLoading(false); }
    }
    void boot();
    return () => { active = false; };
  }, [load, router, supabase]);

  async function refresh() {
    setRefreshing(true); setError("");
    try { await load(); }
    catch (err) { setError(err instanceof Error ? err.message : "Impossible d'actualiser le bilan."); }
    finally { setRefreshing(false); }
  }

  const daily = summary?.daily || [];
  const byEvent = summary?.by_event || [];
  const maxGross = Math.max(1, ...daily.map((item) => item.gross_sales_total));
  const grossPoints = polyline(daily.map((item) => item.gross_sales_total), maxGross);
  const netPoints = polyline(daily.map((item) => item.net_sales_total), maxGross);
  const refundPoints = polyline(daily.map((item) => item.refunds_total), maxGross);
  const maxEventGross = Math.max(1, ...byEvent.map((item) => item.gross_sales_total));

  if (loading) return <main className="portal-loading"><LoaderCircle className="spin" size={25} /><span>Calcul de votre bilan commercial…</span></main>;

  return (
    <main className="portal-shell">
      <header className="portal-header">
        <Link href="/organiser" className="brand"><span className="brand-mark"><BarChart3 size={19} /></span><span>ORIA<span className="brand-dot"> TICKET</span></span></Link>
        <div className="portal-user"><span>{email}</span></div>
      </header>
      <div className="commercial-page">
        <div className="commercial-header">
          <div>
            <p className="eyebrow"><span className="eyebrow-line" /> Performance commerciale</p>
            <h1>Votre bilan commercial.</h1>
            <p>{summary?.business_name || "Votre organisation"} · Ventes, commissions, remboursements et performance par événement.</p>
          </div>
          <div className="commercial-actions">
            <Link href="/organiser" className="button button-light"><ArrowLeft size={16} /> Mes événements</Link>
            <Link href={"/organiser/solde/" + businessId} className="button button-light"><Wallet size={16} /> Portefeuille</Link>
          </div>
        </div>

        <div className="commercial-filters">
          <label>Du<input type="date" value={startDate} max={endDate} onChange={(event) => setStartDate(event.target.value)} /></label>
          <label>Au<input type="date" value={endDate} min={startDate} onChange={(event) => setEndDate(event.target.value)} /></label>
          <button className="button button-dark" type="button" onClick={refresh} disabled={refreshing}>
            {refreshing ? <LoaderCircle className="spin" size={16} /> : <RefreshCw size={16} />} Actualiser le bilan
          </button>
        </div>

        {error && <div className="feedback error" role="alert">{error}</div>}

        {summary ? (
          <>
            <section className="commercial-kpis">
              <div className="commercial-kpi"><span>Ventes brutes</span><strong>{money(summary.sales.gross_sales_total, summary.currency)}</strong><small>{summary.sales.paid_orders} commande(s) payée(s)</small></div>
              <div className="commercial-kpi"><span>Commission ORIA TICKET</span><strong>{money(summary.net.platform_commission_total, summary.currency)}</strong><small>250 FCFA par billet payé, hors remboursements</small></div>
              <div className="commercial-kpi"><span>Revenu net organisateur</span><strong>{money(summary.net.organizer_earnings_total, summary.currency)}</strong><small>Après remboursements, avant frais de retrait</small></div>
              <div className="commercial-kpi"><span>Solde disponible</span><strong>{money(summary.available_balance, summary.currency)}</strong><small>Grand livre organisateur, après réservations</small></div>
            </section>

            <section className="commercial-grid">
              <div className="commercial-panel">
                <h2>Évolution des ventes</h2>
                <p>Recettes brutes, net après remboursements et remboursements, par jour — heure de Libreville.</p>
                {daily.length ? (
                  <>
                    <svg className="commercial-chart" viewBox="0 0 900 240" role="img" aria-label="Courbe quotidienne des ventes, revenus nets et remboursements">
                      {[0,1,2,3,4].map((tick) => {
                        const y = 220 - tick * 184 / 4;
                        return <g key={tick}><line x1="24" x2="876" y1={y} y2={y} stroke="rgba(199,163,93,.16)" strokeDasharray="4 7" /><text x="2" y={y + 4} fill="#988c75" fontSize="10">{compactMoney(maxGross * tick / 4)}</text></g>;
                      })}
                      <polyline points={grossPoints} fill="none" stroke="#d9b66e" strokeWidth="4" strokeLinecap="round" strokeLinejoin="round" />
                      <polyline points={netPoints} fill="none" stroke="#8eaf9a" strokeWidth="3" strokeLinecap="round" strokeLinejoin="round" />
                      <polyline points={refundPoints} fill="none" stroke="#bd8173" strokeWidth="2.5" strokeLinecap="round" strokeLinejoin="round" strokeDasharray="6 5" />
                    </svg>
                    <div className="commercial-legend"><span><i /> Ventes brutes</span><span className="net"><i /> Net après remboursements</span><span className="refund"><i /> Remboursements</span></div>
                    <div className="commercial-chart-labels"><span>{shortDate(daily[0].date)}</span><span>{shortDate(daily[daily.length - 1].date)}</span></div>
                  </>
                ) : <div className="commercial-empty">Aucune donnée pour cette période.</div>}
              </div>

              <div className="commercial-panel">
                <h2>Activité billetterie</h2>
                <div className="commercial-details">
                  <div><span>Billets vendus</span><strong>{summary.sales.tickets_sold}</strong></div>
                  <div><span>Billets remboursés</span><strong>{summary.refunds.refunded_tickets}</strong></div>
                  <div><span>Événements actifs</span><strong>{summary.active_events}</strong></div>
                  <div><span>Commandes remboursées</span><strong>{summary.refunds.refunded_orders}</strong></div>
                  <div><span>Frais prestataire</span><strong>{money(summary.sales.provider_fee_total, summary.currency)}</strong></div>
                  <div><span>Frais de retrait</span><strong>Déduits au retrait</strong></div>
                </div>
                <p>Les frais MarzPay et les frais de retrait sont suivis séparément de la commission ORIA TICKET.</p>
              </div>
            </section>

            <section className="commercial-panel commercial-events-panel">
              <h2>Performance par événement</h2>
              <p>Seuls les événements enregistrés dans ORIA TICKET sont comptabilisés. Les autres ventes ORIA Commerce sont exclues.</p>
              {byEvent.length ? (
                <div className="commercial-event-list">
                  {byEvent.map((event) => (
                    <article className="commercial-event" key={event.event_id}>
                      <div className="commercial-event-head"><strong>{event.event_title}</strong><b>{money(event.net_sales_total, summary.currency)}</b></div>
                      <div className="commercial-event-track"><span style={{ width: Math.max(3, event.gross_sales_total / maxEventGross * 100) + "%" }} /></div>
                      <small>{event.tickets_sold} billet(s) vendus · {event.paid_orders} commande(s) · {event.refunded_tickets} billet(s) remboursés · Commission nette : {money(event.platform_commission_total, summary.currency)}</small>
                    </article>
                  ))}
                </div>
              ) : <div className="commercial-empty">Aucun événement ORIA TICKET avec une vente sur cette période.</div>}
            </section>
          </>
        ) : (
          <section className="commercial-panel"><h2>Bilan indisponible</h2><p>Le bilan commercial marketplace nécessite l'activation de C21/C22 dans Supabase et un backend à jour.</p></section>
        )}
      </div>
    </main>
  );
}
