"use client";

import Link from "next/link";
import { useCallback, useEffect, useMemo, useState } from "react";
import type { FormEvent } from "react";
import { useRouter } from "next/navigation";
import {
  ArrowLeft, Banknote, Building2, CheckCircle2, Clock3,
  LoaderCircle, RefreshCw, ShieldCheck, Wallet, XCircle
} from "lucide-react";
import { organiserApi } from "@/lib/organiser-api";
import { createClient } from "@/lib/supabase";

type OrganizerFinance = {
  business_id: string;
  business_name: string;
  gross_sales_total: number;
  platform_commission_total: number;
  organizer_earnings_total: number;
  available_balance: number;
  reserved_payout_total: number;
};

type PayoutRequest = {
  id: string;
  business_id: string;
  business_name: string;
  amount: number;
  currency: string;
  payout_operator: "airtel_money" | "moov_money";
  payout_phone: string;
  status: "pending_review" | "processing" | "ambiguous" | "completed" | "failed" | "cancelled";
  provider_reference: string | null;
  admin_note: string | null;
  created_at: string;
  updated_at: string;
};

type FinanceOverview = {
  currency: string;
  gross_sales_total: number;
  platform_commission_total: number;
  organizer_earnings_total: number;
  provider_fee_total: number;
  refunded_gross_total: number;
  expected_clearing_balance_before_provider_fees: number;
  available_organizer_balance: number;
  reserved_payout_total: number;
  completed_payout_total: number;
  failed_payout_total: number;
  marketplace_event_count: number;
  organizers: OrganizerFinance[];
  payout_requests: PayoutRequest[];
};

const statusLabels: Record<PayoutRequest["status"], string> = {
  pending_review: "À vérifier",
  processing: "En cours",
  ambiguous: "À réconcilier",
  completed: "Versé",
  failed: "Échec définitif",
  cancelled: "Annulé"
};

function money(value: number, currency = "XAF") {
  return new Intl.NumberFormat("fr-GA").format(value || 0) + (currency === "XAF" ? " FCFA" : " " + currency);
}

function dateLabel(value: string) {
  const date = new Date(value);
  return Number.isNaN(date.getTime())
    ? value
    : new Intl.DateTimeFormat("fr-GA", { dateStyle: "medium", timeStyle: "short" }).format(date);
}

function nextStatuses(status: PayoutRequest["status"]): PayoutRequest["status"][] {
  if (status === "pending_review") return ["processing", "failed"];
  if (status === "processing") return ["ambiguous", "completed", "failed"];
  if (status === "ambiguous") return ["processing", "completed", "failed"];
  return [];
}

export default function TicketingFinanceAdminPage() {
  const router = useRouter();
  const supabase = useMemo(() => createClient(), []);
  const [overview, setOverview] = useState<FinanceOverview | null>(null);
  const [email, setEmail] = useState("");
  const [loading, setLoading] = useState(true);
  const [refreshing, setRefreshing] = useState(false);
  const [savingId, setSavingId] = useState("");
  const [actionById, setActionById] = useState<Record<string, PayoutRequest["status"]>>({});
  const [referenceById, setReferenceById] = useState<Record<string, string>>({});
  const [noteById, setNoteById] = useState<Record<string, string>>({});
  const [error, setError] = useState("");
  const [notice, setNotice] = useState("");

  const loadOverview = useCallback(async () => {
    const payload = await organiserApi<{ overview: FinanceOverview }>(
      "/commerce/marketplace/admin/finance"
    );
    setOverview(payload.overview);
  }, []);

  useEffect(() => {
    let active = true;
    async function boot() {
      try {
        const { data: { session } } = await supabase.auth.getSession();
        if (!session) {
          router.replace("/organiser/connexion");
          return;
        }
        if (active) setEmail(session.user.email || "");
        await loadOverview();
      } catch (err) {
        if (active) setError(err instanceof Error ? err.message : "Accès administrateur refusé.");
      } finally {
        if (active) setLoading(false);
      }
    }
    void boot();
    return () => { active = false; };
  }, [loadOverview, router, supabase]);

  async function refresh() {
    setRefreshing(true);
    setError("");
    try {
      await loadOverview();
    } catch (err) {
      setError(err instanceof Error ? err.message : "Impossible d'actualiser les données financières.");
    } finally {
      setRefreshing(false);
    }
  }

  async function updatePayout(event: FormEvent<HTMLFormElement>, request: PayoutRequest) {
    event.preventDefault();
    const status = actionById[request.id] || nextStatuses(request.status)[0];
    if (!status) return;
    setSavingId(request.id);
    setError("");
    setNotice("");
    try {
      await organiserApi(
        "/commerce/marketplace/admin/payout-requests/" + encodeURIComponent(request.id) + "/status",
        {
          method: "POST",
          body: JSON.stringify({
            status,
            provider_reference: referenceById[request.id]?.trim() || null,
            admin_note: noteById[request.id]?.trim() || null
          })
        }
      );
      setNotice("Le statut de la demande a été mis à jour.");
      await loadOverview();
    } catch (err) {
      setError(err instanceof Error ? err.message : "Impossible de mettre à jour cette demande.");
    } finally {
      setSavingId("");
    }
  }

  async function signOut() {
    await supabase.auth.signOut();
    router.replace("/organiser/connexion");
  }

  if (loading) {
    return <main className="portal-loading"><LoaderCircle className="spin" size={25} /><span>Vérification de l'accès administrateur…</span></main>;
  }

  return (
    <main className="portal-shell">
      <header className="portal-header">
        <Link href="/" className="brand"><span className="brand-mark"><ShieldCheck size={19} /></span><span>ORIA<span className="brand-dot"> TICKET</span></span></Link>
        <div className="portal-user"><span>{email}</span><button type="button" className="icon-button" onClick={signOut} aria-label="Se déconnecter">↗</button></div>
      </header>

      <div className="portal-content">
        <div className="portal-heading wallet-heading">
          <div>
            <p className="eyebrow"><span className="eyebrow-line" /> Administration plateforme</p>
            <h1>Finances marketplace.</h1>
            <p>Suivi global des encaissements, des commissions et des reversements organisateurs.</p>
          </div>
          <div className="wallet-heading-actions">
            <Link href="/organiser" className="button button-light"><ArrowLeft size={16} /> Espace organisateur</Link>
            <button type="button" className="button button-dark" onClick={refresh} disabled={refreshing}>
              {refreshing ? <LoaderCircle className="spin" size={16} /> : <RefreshCw size={16} />} Actualiser
            </button>
          </div>
        </div>

        {error && <div className="feedback error" role="alert">{error}</div>}
        {notice && <div className="feedback success" role="status">{notice}</div>}

        {overview ? (
          <>
            <section className="wallet-balance-panel admin-finance-balance">
              <div>
                <p className="eyebrow">Commissions plateforme nettes hors remboursements</p>
                <strong>{money(overview.platform_commission_total, overview.currency)}</strong>
                <small>{overview.marketplace_event_count} événement(s) inscrits dans le périmètre de la marketplace.</small>
              </div>
              <span className="wallet-balance-icon"><Banknote size={28} /></span>
            </section>

            <div className="portal-stats wallet-stats admin-finance-stats">
              <div><span>Ventes brutes</span><strong>{money(overview.gross_sales_total, overview.currency)}</strong></div>
              <div><span>Revenus nets organisateurs</span><strong>{money(overview.organizer_earnings_total, overview.currency)}</strong></div>
              <div><span>Frais prestataire</span><strong>{money(overview.provider_fee_total, overview.currency)}</strong></div>
              <div><span>Ventes remboursées</span><strong>{money(overview.refunded_gross_total, overview.currency)}</strong></div>
              <div><span>Solde organisateurs disponible</span><strong>{money(overview.available_organizer_balance, overview.currency)}</strong></div>
              <div><span>Reversements réservés</span><strong>{money(overview.reserved_payout_total, overview.currency)}</strong></div>
              <div><span>Reversements confirmés</span><strong>{money(overview.completed_payout_total, overview.currency)}</strong></div>
              <div><span>Reversements en échec</span><strong>{money(overview.failed_payout_total, overview.currency)}</strong></div>
            </div>

            <section className="portal-panel admin-organizers-panel">
              <div className="panel-heading"><div><p className="eyebrow">Comptes organisateurs</p><h2>Soldes et activité.</h2></div><Building2 size={22} /></div>
              {overview.organizers.length ? (
                <div className="admin-organizer-table-wrap">
                  <table className="admin-finance-table">
                    <thead><tr><th>Organisation</th><th>Ventes brutes</th><th>Commission</th><th>Net organisateur</th><th>Disponible</th><th>Réservé</th></tr></thead>
                    <tbody>
                      {overview.organizers.map((item) => (
                        <tr key={item.business_id}>
                          <td><strong>{item.business_name}</strong></td>
                          <td>{money(item.gross_sales_total, overview.currency)}</td>
                          <td>{money(item.platform_commission_total, overview.currency)}</td>
                          <td>{money(item.organizer_earnings_total, overview.currency)}</td>
                          <td><b>{money(item.available_balance, overview.currency)}</b></td>
                          <td>{money(item.reserved_payout_total, overview.currency)}</td>
                        </tr>
                      ))}
                    </tbody>
                  </table>
                </div>
              ) : <div className="wallet-empty"><Building2 size={22} /><span>Aucune organisation marketplace pour le moment.</span></div>}
            </section>

            <section className="portal-panel admin-payout-panel">
              <div className="panel-heading"><div><p className="eyebrow">Reversements</p><h2>Traitement des demandes.</h2></div><Wallet size={22} /></div>
              <p className="wallet-help">Un reversement ne doit être marqué « Versé » qu'après confirmation du transfert et enregistrement de sa référence. Un résultat incertain doit rester « À réconcilier » : son montant demeure réservé.</p>
              {overview.payout_requests.length ? (
                <div className="admin-payout-list">
                  {overview.payout_requests.map((request) => {
                    const options = nextStatuses(request.status);
                    const selectedStatus = actionById[request.id] || options[0] || request.status;
                    return (
                      <article className="admin-payout-card" key={request.id}>
                        <div className="admin-payout-summary">
                          <div>
                            <strong>{money(request.amount, request.currency)}</strong>
                            <span>{request.business_name}</span>
                            <small>{request.payout_operator === "airtel_money" ? "Airtel Money" : "Moov Money"} · {request.payout_phone} · {dateLabel(request.created_at)}</small>
                            {request.provider_reference && <small>Référence : {request.provider_reference}</small>}
                            {request.admin_note && <small>Note : {request.admin_note}</small>}
                          </div>
                          <span className={"event-status " + (request.status === "completed" ? "published" : request.status === "failed" || request.status === "cancelled" ? "cancelled" : "draft")}>{statusLabels[request.status]}</span>
                        </div>
                        {options.length > 0 && (
                          <form className="admin-payout-actions" onSubmit={(event) => updatePayout(event, request)}>
                            <label>Nouvel état
                              <select value={selectedStatus} onChange={(event) => setActionById((current) => ({ ...current, [request.id]: event.target.value as PayoutRequest["status"] }))}>
                                {options.map((option) => <option key={option} value={option}>{statusLabels[option]}</option>)}
                              </select>
                            </label>
                            {selectedStatus === "completed" && (
                              <label>Référence de transfert
                                <input required value={referenceById[request.id] || ""} onChange={(event) => setReferenceById((current) => ({ ...current, [request.id]: event.target.value }))} placeholder="Référence fournie par l'opérateur" />
                              </label>
                            )}
                            {(selectedStatus === "ambiguous" || selectedStatus === "failed") && (
                              <label>Note obligatoire
                                <input required value={noteById[request.id] || ""} onChange={(event) => setNoteById((current) => ({ ...current, [request.id]: event.target.value }))} placeholder={selectedStatus === "failed" ? "Motif de l'échec définitif" : "Pourquoi le résultat est incertain ?"}/>
                              </label>
                            )}
                            <button type="submit" className="button button-dark" disabled={savingId === request.id}>
                              {savingId === request.id ? <LoaderCircle className="spin" size={16} /> : selectedStatus === "completed" ? <CheckCircle2 size={16} /> : selectedStatus === "failed" ? <XCircle size={16} /> : <Clock3 size={16} />}
                              Enregistrer
                            </button>
                          </form>
                        )}
                      </article>
                    );
                  })}
                </div>
              ) : <div className="wallet-empty"><Clock3 size={22} /><span>Aucune demande de reversement en attente.</span></div>}
            </section>

            <section className="admin-finance-note">
              <strong>Rapprochement eBilling</strong>
              <span>Le solde de caisse affiché est une estimation avant frais prestataire. eBilling n'est pas encore connecté ; aucun de ces écrans ne lance un transfert Mobile Money réel.</span>
              <span>Estimation du solde de collecte : {money(overview.expected_clearing_balance_before_provider_fees, overview.currency)} avant frais et autres mouvements de trésorerie.</span>
            </section>
          </>
        ) : (
          <section className="portal-panel"><h2>Accès indisponible</h2><p>Cette page est réservée aux comptes explicitement autorisés côté serveur. Demandez à l'administrateur technique de vérifier la liste des identifiants autorisés.</p></section>
        )}
      </div>
    </main>
  );
}
