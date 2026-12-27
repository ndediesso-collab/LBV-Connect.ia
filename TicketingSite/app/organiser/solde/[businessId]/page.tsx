"use client";

import Link from "next/link";
import { useCallback, useEffect, useMemo, useState } from "react";
import type { FormEvent } from "react";
import { useParams, useRouter } from "next/navigation";
import {
  ArrowDownLeft, ArrowLeft, ArrowUpRight, Banknote, Clock3,
  LoaderCircle, RefreshCw, Wallet
} from "lucide-react";
import { organiserApi } from "@/lib/organiser-api";
import { createClient } from "@/lib/supabase";

type LedgerEntry = {
  entry_type: string;
  amount: number;
  currency: string;
  description: string;
  created_at: string;
  order_id: string | null;
  payout_request_id: string | null;
};

type PayoutRequest = {
  id: string;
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

type WalletData = {
  business_id: string;
  business_name: string;
  currency: string;
  available_balance: number;
  gross_sales_total: number;
  platform_commission_total: number;
  organizer_earnings_total: number;
  provider_fee_total: number;
  reserved_payout_total: number;
  recent_entries: LedgerEntry[];
  payout_requests: PayoutRequest[];
};

const payoutLabels: Record<PayoutRequest["status"], string> = {
  pending_review: "En attente de vérification",
  processing: "En cours de traitement",
  ambiguous: "Vérification requise",
  completed: "Versé",
  failed: "Échec",
  cancelled: "Annulé"
};

const entryLabels: Record<string, string> = {
  sale_organizer_credit: "Vente de billets",
  refund_organizer_debit: "Remboursement",
  payout_reserved: "Reversement réservé",
  payout_released: "Réservation libérée"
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

function phoneForApi(value: string) {
  const trimmed = value.trim();
  const digits = trimmed.replace(/\D/g, "");
  if (trimmed.startsWith("+")) return "+" + digits;
  if (digits.startsWith("241")) return "+" + digits;
  if (digits.startsWith("0")) return "+241" + digits.slice(1);
  return "+241" + digits;
}

export default function OrganizerWalletPage() {
  const params = useParams<{ businessId: string }>();
  const businessId = params.businessId;
  const router = useRouter();
  const supabase = useMemo(() => createClient(), []);
  const [email, setEmail] = useState("");
  const [wallet, setWallet] = useState<WalletData | null>(null);
  const [amount, setAmount] = useState("");
  const [operator, setOperator] = useState<"airtel_money" | "moov_money">("airtel_money");
  const [phone, setPhone] = useState("");
  const [loading, setLoading] = useState(true);
  const [saving, setSaving] = useState(false);
  const [refreshing, setRefreshing] = useState(false);
  const [error, setError] = useState("");
  const [notice, setNotice] = useState("");

  const loadWallet = useCallback(async () => {
    const payload = await organiserApi<{ wallet: WalletData }>(
      "/commerce/businesses/" + encodeURIComponent(businessId) + "/wallet"
    );
    setWallet(payload.wallet);
  }, [businessId]);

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
        await loadWallet();
      } catch (err) {
        if (active) setError(err instanceof Error ? err.message : "Impossible de charger le portefeuille.");
      } finally {
        if (active) setLoading(false);
      }
    }
    void boot();
    return () => { active = false; };
  }, [loadWallet, router, supabase]);

  async function refresh() {
    setRefreshing(true);
    setError("");
    try {
      await loadWallet();
    } catch (err) {
      setError(err instanceof Error ? err.message : "Impossible d'actualiser le portefeuille.");
    } finally {
      setRefreshing(false);
    }
  }

  async function requestPayout(formEvent: FormEvent<HTMLFormElement>) {
    formEvent.preventDefault();
    if (!wallet) return;
    setSaving(true);
    setError("");
    setNotice("");
    try {
      const normalizedPhone = phoneForApi(phone);
      const result = await organiserApi<{ payout_request: { request: PayoutRequest } }>(
        "/commerce/businesses/" + encodeURIComponent(businessId) + "/payout-requests",
        {
          method: "POST",
          body: JSON.stringify({
            amount: Number(amount),
            payout_operator: operator,
            payout_phone: normalizedPhone
          })
        }
      );
      setAmount("");
      setPhone("");
      setNotice("Votre demande de reversement a été enregistrée. Elle est en attente de vérification.");
      await loadWallet();
    } catch (err) {
      setError(err instanceof Error ? err.message : "Impossible d'enregistrer la demande.");
    } finally {
      setSaving(false);
    }
  }

  async function cancelPayout(requestId: string) {
    setSaving(true);
    setError("");
    setNotice("");
    try {
      await organiserApi(
        "/commerce/payout-requests/" + encodeURIComponent(requestId) + "/cancel",
        { method: "POST" }
      );
      setNotice("La demande a été annulée et le montant réservé a été libéré.");
      await loadWallet();
    } catch (err) {
      setError(err instanceof Error ? err.message : "Impossible d'annuler cette demande.");
    } finally {
      setSaving(false);
    }
  }

  async function signOut() {
    await supabase.auth.signOut();
    router.replace("/organiser/connexion");
  }

  if (loading) {
    return <main className="portal-loading"><LoaderCircle className="spin" size={25} /><span>Chargement de votre portefeuille…</span></main>;
  }

  return (
    <main className="portal-shell">
      <header className="portal-header">
        <Link href="/" className="brand"><span className="brand-mark"><Wallet size={19} /></span><span>BILLETS<span className="brand-dot">.</span></span></Link>
        <div className="portal-user">
          <span>{email}</span>
          <button type="button" className="icon-button" onClick={signOut} aria-label="Se déconnecter">↗</button>
        </div>
      </header>

      <div className="portal-content">
        <div className="portal-heading wallet-heading">
          <div>
            <p className="eyebrow"><span className="eyebrow-line" /> Espace financier</p>
            <h1>Votre portefeuille.</h1>
            <p>{wallet?.business_name || "Votre organisation"} · Suivez vos ventes et vos reversements.</p>
          </div>
          <div className="wallet-heading-actions">
            <Link href="/organiser" className="button button-light"><ArrowLeft size={16} /> Mes événements</Link>
            <button type="button" className="button button-dark" onClick={refresh} disabled={refreshing}>
              {refreshing ? <LoaderCircle className="spin" size={16} /> : <RefreshCw size={16} />} Actualiser
            </button>
          </div>
        </div>

        {error && <div className="feedback error" role="alert">{error}</div>}
        {notice && <div className="feedback success" role="status">{notice}</div>}

        {wallet ? (
          <>
            <section className="wallet-balance-panel">
              <div>
                <p className="eyebrow">Solde disponible</p>
                <strong>{money(wallet.available_balance, wallet.currency)}</strong>
                <small>Montant disponible après les demandes de reversement déjà réservées.</small>
              </div>
              <span className="wallet-balance-icon"><Wallet size={28} /></span>
            </section>

            <div className="portal-stats wallet-stats">
              <div><span>Ventes brutes</span><strong>{money(wallet.gross_sales_total, wallet.currency)}</strong></div>
              <div><span>Commission plateforme</span><strong>{money(wallet.platform_commission_total, wallet.currency)}</strong></div>
              <div><span>Revenus nets organisateur</span><strong>{money(wallet.organizer_earnings_total, wallet.currency)}</strong></div>
              <div><span>Frais prestataire</span><strong>{money(wallet.provider_fee_total, wallet.currency)}</strong></div>
            </div>

            <div className="wallet-layout">
              <section className="portal-panel">
                <div className="panel-heading">
                  <div><p className="eyebrow">Reversements</p><h2>Demander un retrait.</h2></div>
                  <Banknote size={22} />
                </div>
                <p className="wallet-help">
                  Indiquez le montant et le compte Mobile Money qui doit recevoir le reversement.
                  La demande sera vérifiée avant tout paiement.
                </p>
                <form onSubmit={requestPayout} className="wallet-form">
                  <label>Montant à retirer (FCFA)
                    <input
                      type="number" min="1" step="1" required
                      max={Math.max(wallet.available_balance, 0)}
                      value={amount} onChange={(event) => setAmount(event.target.value)}
                      placeholder="Ex. 15000"
                    />
                  </label>
                  <label>Opérateur
                    <select value={operator} onChange={(event) => setOperator(event.target.value as "airtel_money" | "moov_money")}>
                      <option value="airtel_money">Airtel Money</option>
                      <option value="moov_money">Moov Money</option>
                    </select>
                  </label>
                  <label>Numéro du compte bénéficiaire
                    <input
                      required inputMode="tel" maxLength={20}
                      value={phone} onChange={(event) => setPhone(event.target.value)}
                      placeholder="+241 07 00 00 00"
                    />
                  </label>
                  <button className="button button-dark full-button" type="submit" disabled={saving || wallet.available_balance <= 0 || !amount || Number(amount) <= 0}>
                    {saving ? <LoaderCircle className="spin" size={17} /> : <ArrowUpRight size={17} />} Envoyer ma demande
                  </button>
                </form>
                <p className="wallet-disclaimer">
                  Le paiement automatique des reversements n'est pas encore activé. Cette demande ne déclenche aucun transfert réel.
                </p>
              </section>

              <section className="portal-panel">
                <div className="panel-heading">
                  <div><p className="eyebrow">Activité financière</p><h2>Derniers mouvements.</h2></div>
                  <ArrowDownLeft size={22} />
                </div>
                {wallet.recent_entries?.length ? (
                  <div className="wallet-entry-list">
                    {wallet.recent_entries.map((entry, index) => (
                      <div className="wallet-entry" key={entry.order_id || entry.payout_request_id || entry.entry_type + index}>
                        <span className={"wallet-entry-icon " + (entry.amount < 0 ? "debit" : "credit")}>
                          {entry.amount < 0 ? <ArrowUpRight size={16} /> : <ArrowDownLeft size={16} />}
                        </span>
                        <span className="wallet-entry-copy">
                          <strong>{entryLabels[entry.entry_type] || entry.entry_type}</strong>
                          <small>{entry.description} · {dateLabel(entry.created_at)}</small>
                        </span>
                        <b className={entry.amount < 0 ? "debit-text" : "credit-text"}>{entry.amount > 0 ? "+" : ""}{money(entry.amount, entry.currency)}</b>
                      </div>
                    ))}
                  </div>
                ) : (
                  <div className="wallet-empty"><Clock3 size={22} /><span>Aucun mouvement pour le moment.</span></div>
                )}
              </section>
            </div>

            <section className="portal-panel wallet-requests-panel">
              <div className="panel-heading">
                <div><p className="eyebrow">Historique</p><h2>Vos demandes de reversement.</h2></div>
                <span className="event-count">{wallet.payout_requests?.length || 0} DEMANDE(S)</span>
              </div>
              {wallet.payout_requests?.length ? (
                <div className="wallet-request-list">
                  {wallet.payout_requests.map((request) => (
                    <article className="wallet-request" key={request.id}>
                      <div className="wallet-request-main">
                        <strong>{money(request.amount, request.currency)}</strong>
                        <small>{request.payout_operator === "airtel_money" ? "Airtel Money" : "Moov Money"} · {request.payout_phone}</small>
                        <small>{dateLabel(request.created_at)}</small>
                      </div>
                      <div className="wallet-request-status">
                        <span className={"event-status " + (request.status === "completed" ? "published" : request.status === "failed" ? "cancelled" : "draft")}>
                          {payoutLabels[request.status] || request.status}
                        </span>
                        {request.admin_note && <small>{request.admin_note}</small>}
                        {request.status === "pending_review" && (
                          <button type="button" className="text-link" disabled={saving} onClick={() => cancelPayout(request.id)}>
                            Annuler la demande
                          </button>
                        )}
                      </div>
                    </article>
                  ))}
                </div>
              ) : (
                <div className="wallet-empty"><Banknote size={22} /><span>Vous n'avez pas encore demandé de reversement.</span></div>
              )}
            </section>
          </>
        ) : (
          <section className="portal-panel"><h2>Portefeuille indisponible</h2><p>Vérifiez que vous êtes propriétaire ou administrateur de cette organisation.</p></section>
        )}
      </div>
    </main>
  );
}
