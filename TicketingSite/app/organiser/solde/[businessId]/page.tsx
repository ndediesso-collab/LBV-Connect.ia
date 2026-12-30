"use client";

import Link from "next/link";
import { useCallback, useEffect, useMemo, useState } from "react";
import type { FormEvent } from "react";
import { useParams, useRouter } from "next/navigation";
import {
  ArrowDownLeft, ArrowLeft, ArrowUpRight, BarChart3, Banknote, Clock3,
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
  provider_fee_amount?: number;
  total_debit_amount?: number;
  currency: string;
  payout_operator: "airtel_money" | "moov_money";
  payout_phone: string;
  payout_recipient_name?: string;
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
  payout_provider?: "marzpay" | "monerails" | "manual";
  payout_automatic?: boolean;
  payout_operators?: Array<"airtel_money" | "moov_money">;
};

type PayoutQuote = {
  provider: string;
  amount: number;
  provider_fee_amount: number;
  total_debit_amount: number;
  currency: string;
  payout_operator: "airtel_money" | "moov_money";
  payout_phone: string;
  key: string;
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
  if (digits.startsWith("0") && digits.length === 9) return "+241" + digits.slice(1);
  if (digits.length === 8) return "+241" + digits;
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
  const [payoutRecipientName, setPayoutRecipientName] = useState("");
  const [payoutQuote, setPayoutQuote] = useState<PayoutQuote | null>(null);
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

  const payoutQuoteKey = [amount, operator, phoneForApi(phone)].join("|");
  const visiblePayoutQuote = payoutQuote?.key === payoutQuoteKey ? payoutQuote : null;
  const allowedPayoutOperators: Array<"airtel_money" | "moov_money"> = (wallet?.payout_operators || ["airtel_money", "moov_money"]).filter((item) => item === "airtel_money" || item === "moov_money");
  const payoutAutomatic = Boolean(wallet?.payout_automatic);
  const payoutBlockedByProvider = wallet?.payout_provider !== "manual" && !payoutAutomatic;

  async function requestPayout(formEvent: FormEvent<HTMLFormElement>) {
    formEvent.preventDefault();
    if (!wallet) return;
    if (!allowedPayoutOperators.includes(operator)) {
      setError("Cet opérateur Mobile Money n'est pas disponible pour les retraits.");
      return;
    }
    setSaving(true);
    setError("");
    setNotice("");
    try {
      const normalizedPhone = phoneForApi(phone);
      if (!visiblePayoutQuote) {
        const quoted = await organiserApi<{ quote: Omit<PayoutQuote, "key"> }>(
          "/commerce/businesses/" + encodeURIComponent(businessId) + "/payout-requests/quote",
          {
            method: "POST",
            body: JSON.stringify({
              amount: Number(amount),
              payout_operator: operator,
              payout_phone: normalizedPhone
            })
          }
        );
        setPayoutQuote({ ...quoted.quote, key: payoutQuoteKey });
        setNotice("Vérifiez le montant à recevoir et les frais de retrait avant de confirmer.");
        return;
      }

      const result = await organiserApi<{ payout_request: { request: PayoutRequest; status?: string; detail?: string; provider?: string } }>(
        "/commerce/businesses/" + encodeURIComponent(businessId) + "/payout-requests",
        {
          method: "POST",
          body: JSON.stringify({
            amount: Number(amount),
            payout_operator: operator,
            payout_phone: normalizedPhone,
            payout_recipient_name: payoutRecipientName.trim() || null,
            expected_provider_fee_amount: visiblePayoutQuote.provider_fee_amount,
            expected_total_debit_amount: visiblePayoutQuote.total_debit_amount
          })
        }
      );
      const request = result.payout_request?.request;
      setAmount("");
      setPhone("");
      setPayoutRecipientName("");
      setPayoutQuote(null);
      if (request?.status === "completed") {
        setNotice("Votre retrait a été confirmé par le prestataire.");
      } else if (request?.status === "failed" || result.payout_request?.status === "failed") {
        setError(result.payout_request?.detail || "Le prestataire a refusé le retrait. Le solde réservé a été libéré.");
      } else if (payoutAutomatic) {
        setNotice("Votre retrait a été transmis au prestataire. Le solde reste réservé jusqu'à la confirmation du transfert.");
      } else {
        setNotice("Votre demande de reversement a été enregistrée. Elle est en attente de vérification.");
      }
      await loadWallet();
    } catch (err) {
      setError(err instanceof Error ? err.message : "Impossible d'enregistrer le retrait.");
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
        <Link href="/" className="brand"><span className="brand-mark"><Wallet size={19} /></span><span>ORIA<span className="brand-dot"> TICKET</span></span></Link>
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
            <Link href={"/organiser/bilan/" + businessId} className="button button-light"><BarChart3 size={16} /> Bilan commercial</Link>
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
              <div><span>Commission ORIA TICKET · 250 FCFA/billet</span><strong>{money(wallet.platform_commission_total, wallet.currency)}</strong></div>
              <div><span>Revenus nets organisateur</span><strong>{money(wallet.organizer_earnings_total, wallet.currency)}</strong></div>
              <div><span>Frais prestataire</span><strong>{money(wallet.provider_fee_total, wallet.currency)}</strong></div>
            </div>

            <p className="wallet-fee-policy">
              ORIA TICKET retient 250 FCFA sur chaque billet payant confirmé. Cette commission est prélevée sur le prix du billet avant le calcul de votre revenu net. Les frais d'encaissement sont présentés séparément à l'acheteur ; les frais de décaissement sont à votre charge et sont déduits de votre portefeuille après affichage du devis.
            </p>

            <div className="wallet-layout">
              <section className="portal-panel">
                <div className="panel-heading">
                  <div><p className="eyebrow">Reversements</p><h2>Demander un retrait.</h2></div>
                  <Banknote size={22} />
                </div>
                <p className="wallet-help">
                  Indiquez le montant que vous souhaitez recevoir et le numéro du bénéficiaire.
                  {payoutAutomatic
                    ? " Les frais de retrait sont à votre charge et seront affichés avant confirmation."
                    : " Votre demande sera traitée selon le circuit de reversement actuellement activé."}
                </p>
                <form onSubmit={requestPayout} className="wallet-form">
                  <label>Montant que vous souhaitez recevoir (FCFA)
                    <input
                      type="number" min="1" step="1" required
                      max={Math.max(wallet.available_balance, 0)}
                      value={amount}
                      onChange={(event) => { setAmount(event.target.value); setPayoutQuote(null); }}
                      placeholder="Ex. 15000"
                    />
                  </label>
                  <label>Nom complet du titulaire du compte
                    <input
                      required minLength={2} maxLength={80}
                      value={payoutRecipientName}
                      onChange={(event) => setPayoutRecipientName(event.target.value)}
                      placeholder="Nom identique au compte Mobile Money"
                    />
                  </label>
                  <label>Opérateur de retrait
                    <select
                      value={operator}
                      onChange={(event) => { setOperator(event.target.value as "airtel_money" | "moov_money"); setPayoutQuote(null); }}
                    >
                      {allowedPayoutOperators.map((item) => (
                        <option key={item} value={item}>{item === "moov_money" ? "Moov Money" : "Airtel Money"}</option>
                      ))}
                    </select>
                  </label>
                  <label>Numéro du compte bénéficiaire
                    <input
                      required inputMode="tel" maxLength={20}
                      value={phone}
                      onChange={(event) => { setPhone(event.target.value); setPayoutQuote(null); }}
                      placeholder="+241 07 00 00 00"
                    />
                  </label>
                  {visiblePayoutQuote && (
                    <div className="order-summary">
                      <div><span>Montant envoyé à votre compte</span><strong>{money(visiblePayoutQuote.amount, visiblePayoutQuote.currency)}</strong></div>
                      <div><span>Frais de retrait à votre charge</span><strong>{money(visiblePayoutQuote.provider_fee_amount, visiblePayoutQuote.currency)}</strong></div>
                      <div><span>Total débité de votre portefeuille</span><strong>{money(visiblePayoutQuote.total_debit_amount, visiblePayoutQuote.currency)}</strong></div>
                      {visiblePayoutQuote.total_debit_amount > wallet.available_balance && (
                        <p className="feedback error">Votre solde ne couvre pas le montant du retrait et les frais.</p>
                      )}
                    </div>
                  )}
                  <button
                    className="button button-dark full-button"
                    type="submit"
                    disabled={
                      saving || payoutBlockedByProvider || wallet.available_balance <= 0 || !amount || Number(amount) <= 0 ||
                      !allowedPayoutOperators.includes(operator) ||
                      Boolean(visiblePayoutQuote && visiblePayoutQuote.total_debit_amount > wallet.available_balance)
                    }
                  >
                    {saving ? <LoaderCircle className="spin" size={17} /> : <ArrowUpRight size={17} />}
                    {visiblePayoutQuote ? "Confirmer mon retrait" : "Calculer les frais de retrait"}
                  </button>
                </form>
                {payoutBlockedByProvider && (
                  <p className="wallet-disclaimer">
                    Les retraits MarzPay ne sont pas encore activés sur le compte marchand. Send Money doit être activé par MarzPay et l'adresse IP du serveur autorisée avant de pouvoir retirer.
                  </p>
                )}
                {!payoutAutomatic && !payoutBlockedByProvider && (
                  <p className="wallet-disclaimer">
                    Le paiement automatique des reversements n'est pas activé sur ce compte. Cette demande ne déclenche aucun transfert Mobile Money réel.
                  </p>
                )}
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
                        {(request.provider_fee_amount || 0) > 0 && (
                          <small>Frais : {money(request.provider_fee_amount || 0, request.currency)} · Débit total : {money(request.total_debit_amount || request.amount, request.currency)}</small>
                        )}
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
          <section className="portal-panel wallet-unavailable">
            <h2>Le portefeuille n'est pas disponible.</h2>
            <p>Le portefeuille ORIA TICKET nécessite l'activation du module financier et un backend opérationnel. Votre historique de ventes reste conservé.</p>
            <button type="button" className="button button-light" onClick={refresh} disabled={refreshing}>
              {refreshing ? <LoaderCircle className="spin" size={16} /> : <RefreshCw size={16} />} Réessayer
            </button>
          </section>
        )}
      </div>
    </main>
  );
}
