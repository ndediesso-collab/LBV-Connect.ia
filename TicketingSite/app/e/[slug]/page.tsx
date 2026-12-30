"use client";

import Link from "next/link";
import { useParams } from "next/navigation";
import { useEffect, useMemo, useState } from "react";
import type { FormEvent } from "react";
import { ArrowLeft, ArrowUpRight, CalendarDays, CheckCircle2, Clock3, Download, LoaderCircle, MapPin, ShieldCheck, Ticket, Wallet } from "lucide-react";
import { API_URL, formatDate, formatMoney, PublicEvent, publicApi } from "@/lib/api";

type PaymentInstructions = {
  adapter: string;
  mode: "manual_transfer" | "ussd_push" | "otp" | "redirect";
  provider: "airtel_money" | "moov_money";
  status: string;
  recipient_number?: string;
  instructions: string;
  automatic_confirmation: boolean;
  issues_tickets: boolean;
  ticket_amount?: number;
  customer_fee_amount?: number;
  checkout_amount?: number;
  provider_reference?: string;
  ussd_code?: string;
  payment_url?: string;
};

type OrderData = {
  order: {
    reference: string;
    buyer_name: string;
    buyer_phone: string;
    quantity: number;
    total_amount: number;
    checkout_amount?: number;
    checkout_fee_amount?: number;
    currency: string;
    payment_method: string;
    payment_status: string;
    payment_reference: string | null;
  };
  event: { title: string; venue: string; starts_at: string; timezone: string };
  ticket_type: { name: string };
  tickets: Array<{ id: string; ticket_code: string; holder_name: string; status: string }>;
};

type CheckoutQuote = {
  ticket_amount: number;
  customer_fee_amount: number;
  checkout_amount: number;
  currency: string;
  provider: string;
  payment_method: string;
  key: string;
};

const statusLabels: Record<string, string> = {
  pending_payment: "En attente de paiement",
  payment_submitted: "Paiement transmis · vérification en cours",
  paid: "Paiement confirmé",
  rejected: "Paiement refusé",
  expired: "Délai de paiement expiré",
  cancelled: "Commande annulée"
};

function phoneForApi(value: string) {
  const trimmed = value.trim();
  const digits = trimmed.replace(/\D/g, "");
  if (trimmed.startsWith("+")) return "+" + digits;
  if (digits.startsWith("241")) return "+" + digits;
  if (digits.startsWith("0") && digits.length === 9) return "+241" + digits.slice(1);
  if (digits.length === 8) return "+241" + digits;
  return "+241" + digits;
}

export default function EventCheckoutPage() {
  const params = useParams<{ slug: string }>();
  const slug = params.slug;
  const [event, setEvent] = useState<PublicEvent | null>(null);
  const [selectedType, setSelectedType] = useState("");
  const [quantity, setQuantity] = useState(1);
  const [buyerName, setBuyerName] = useState("");
  const [buyerPhone, setBuyerPhone] = useState("");
  const [buyerEmail, setBuyerEmail] = useState("");
  const [payerName, setPayerName] = useState("");
  const [payerPhone, setPayerPhone] = useState("");
  const [paymentMethod, setPaymentMethod] = useState<"airtel_money" | "moov_money">("airtel_money");
  const [accessToken, setAccessToken] = useState("");
  const [order, setOrder] = useState<OrderData | null>(null);
  const [paymentInstructions, setPaymentInstructions] = useState<PaymentInstructions | null>(null);
  const [checkoutQuote, setCheckoutQuote] = useState<CheckoutQuote | null>(null);
  const [loading, setLoading] = useState(true);
  const [saving, setSaving] = useState(false);
  const [error, setError] = useState("");
  const [notice, setNotice] = useState("");

  const chosenType = useMemo(
    () => event?.ticket_types.find((item) => item.id === selectedType) || null,
    [event, selectedType]
  );
  const availablePaymentMethods = (event?.payment_methods?.length ? event.payment_methods : ["airtel_money"]) as Array<"airtel_money" | "moov_money">;
  const paymentOperatorLabel = paymentMethod === "moov_money" ? "Moov Money" : "Airtel Money";
  const [monerailsOtpCode, setMonerailsOtpCode] = useState("");
  const checkoutQuoteKey = [
    selectedType,
    quantity,
    phoneForApi(payerPhone),
    paymentMethod
  ].join("|");
  const visibleCheckoutQuote = checkoutQuote?.key === checkoutQuoteKey ? checkoutQuote : null;

  async function loadOrder(token: string) {
    const payload = await publicApi<OrderData>("/public/commerce/orders/" + encodeURIComponent(token));
    setOrder(payload);
    return payload;
  }

  // Keep the buyer's order status in sync while payment is pending or under review.
  // Polling stops immediately when the backend confirms or rejects the payment.
  useEffect(() => {
    const status = order?.order.payment_status;
    if (
      !accessToken ||
      (status !== "pending_payment" && status !== "payment_submitted")
    ) {
      return;
    }

    let active = true;
    let timer: number;

    const refreshPendingOrder = async () => {
      try {
        const payload = await publicApi<OrderData>(
          "/public/commerce/orders/" + encodeURIComponent(accessToken)
        );
        if (!active) return;
        setOrder(payload);

        if (
          payload.order.payment_status === "pending_payment" ||
          payload.order.payment_status === "payment_submitted"
        ) {
          timer = window.setTimeout(refreshPendingOrder, 12000);
        }
      } catch {
        if (active) {
          timer = window.setTimeout(refreshPendingOrder, 20000);
        }
      }
    };

    timer = window.setTimeout(refreshPendingOrder, 12000);
    return () => {
      active = false;
      window.clearTimeout(timer);
    };
  }, [accessToken, order?.order.payment_status]);

  useEffect(() => {
    let active = true;
    async function load() {
      setLoading(true);
      try {
        const payload = await publicApi<{ event: PublicEvent }>("/public/commerce/events/" + encodeURIComponent(slug));
        if (!active) return;
        setEvent(payload.event);
        try {
          const visitorKey = "ticketing-marketplace-visitor";
          let visitorToken = window.localStorage.getItem(visitorKey);
          if (!visitorToken) {
            visitorToken = window.crypto.randomUUID();
            window.localStorage.setItem(visitorKey, visitorToken);
          }
          void publicApi(
            "/public/commerce/events/" + encodeURIComponent(slug) + "/track-view",
            { method: "POST", body: JSON.stringify({ visitor_token: visitorToken }) }
          ).catch(() => undefined);
        } catch {
          // View analytics are optional and never block access to the event page.
        }
        const firstAvailable = payload.event.ticket_types?.find((item) => item.available > 0);
        setSelectedType(firstAvailable?.id || payload.event.ticket_types?.[0]?.id || "");
        const available = (payload.event.payment_methods?.length ? payload.event.payment_methods : ["airtel_money"]) as Array<"airtel_money" | "moov_money">;
        if (available.length && !available.includes(paymentMethod)) setPaymentMethod(available[0]);

        const savedToken = typeof window !== "undefined"
          ? window.sessionStorage.getItem("ticket-order:" + slug)
          : null;
        if (savedToken && savedToken.length >= 32 && savedToken.length <= 256) {
          setAccessToken(savedToken);
          const savedOrder = await publicApi<OrderData>("/public/commerce/orders/" + encodeURIComponent(savedToken));
          if (active) {
            setOrder(savedOrder);
            const savedPayment = window.sessionStorage.getItem("ticket-payment:" + slug);
            if (savedPayment) {
              try {
                const parsed = JSON.parse(savedPayment) as PaymentInstructions;
                if (
                  parsed?.mode === "ussd_push" ||
                  parsed?.mode === "otp" ||
                  parsed?.mode === "redirect" ||
                  (parsed?.mode === "manual_transfer" && parsed.recipient_number)
                ) setPaymentInstructions(parsed);
              } catch {
                window.sessionStorage.removeItem("ticket-payment:" + slug);
              }
            }
            if (!window.sessionStorage.getItem("ticket-payment:" + slug)) {
              const restoredMethod = savedOrder.order.payment_method as "airtel_money" | "moov_money";
              if (payload.event.payment_mode === "ussd_push") {
                setPaymentInstructions({
                  adapter: payload.event.payment_provider || "manual_mobile_money",
                  mode: "ussd_push",
                  provider: restoredMethod,
                  status: "processing",
                  instructions: "Validez la demande de paiement dans votre menu " + (restoredMethod === "moov_money" ? "Moov Money" : "Airtel Money") + ".",
                  automatic_confirmation: true,
                  issues_tickets: false
                });
              } else {
                const restoredNumber = restoredMethod === "airtel_money"
                  ? payload.event.airtel_money_number
                  : payload.event.moov_money_number;
                if (restoredNumber) {
                  setPaymentInstructions({
                    adapter: "manual_mobile_money",
                    mode: "manual_transfer",
                    provider: restoredMethod,
                    status: "awaiting_customer_transfer",
                    recipient_number: restoredNumber,
                    instructions: payload.event.payment_instructions || "Effectuez le transfert Mobile Money puis déclarez le paiement.",
                    automatic_confirmation: false,
                    issues_tickets: false
                  });
                }
              }
            }
          }
        }
      } catch (err) {
        if (active) setError(err instanceof Error ? err.message : "Événement indisponible.");
      } finally {
        if (active) setLoading(false);
      }
    }
    void load();
    return () => { active = false; };
  }, [slug]);

  async function createOrder(formEvent: FormEvent<HTMLFormElement>) {
    formEvent.preventDefault();
    if (!event || !chosenType) return;
    setSaving(true);
    setError("");
    setNotice("");
    try {
      if (!visibleCheckoutQuote) {
        const quote = await publicApi<Omit<CheckoutQuote, "key">>(
          "/public/commerce/events/" + encodeURIComponent(slug) + "/checkout-quote",
          {
            method: "POST",
            body: JSON.stringify({
              ticket_type_id: selectedType,
              quantity,
              payer_phone: phoneForApi(payerPhone),
              payment_method: paymentMethod
            })
          }
        );
        setCheckoutQuote({ ...quote, key: checkoutQuoteKey });
        setNotice("Voici le détail des frais avant paiement. Vérifiez le total puis confirmez pour recevoir la demande USSD.");
        return;
      }
      const payload = await publicApi<{ access_token: string; payment: PaymentInstructions }>("/public/commerce/events/" + encodeURIComponent(slug) + "/orders", {
        method: "POST",
        body: JSON.stringify({
          ticket_type_id: selectedType,
          quantity,
          buyer_name: buyerName.trim(),
          buyer_phone: phoneForApi(buyerPhone),
          buyer_email: buyerEmail.trim() || null,
          payer_name: payerName.trim(),
          payer_phone: phoneForApi(payerPhone),
          payment_method: paymentMethod,
          expected_checkout_amount: visibleCheckoutQuote?.checkout_amount,
          expected_checkout_fee_amount: visibleCheckoutQuote?.customer_fee_amount
        })
      });
      setAccessToken(payload.access_token);
      setPaymentInstructions(payload.payment);
      setCheckoutQuote(null);
      window.sessionStorage.setItem("ticket-order:" + slug, payload.access_token);
      window.sessionStorage.setItem("ticket-payment:" + slug, JSON.stringify(payload.payment));
      await loadOrder(payload.access_token);
      setNotice(
        payload.payment.mode === "manual_transfer"
          ? "Votre réservation est créée. Effectuez le transfert sur le numéro indiqué, puis confirmez-le ci-dessous."
          : "Votre demande de paiement a été envoyée. Suivez les instructions affichées pour valider le paiement."
      );
    } catch (err) {
      setError(err instanceof Error ? err.message : "Impossible de créer la réservation.");
    } finally {
      setSaving(false);
    }
  }


  async function submitMonerailsOtp() {
    if (!accessToken || !monerailsOtpCode.trim()) return;
    setSaving(true);
    setError("");
    setNotice("");
    try {
      const response = await publicApi<{ authorization: { status: string; instructions: string } }>(
        "/public/commerce/orders/monerails/authorize",
        {
          method: "POST",
          body: JSON.stringify({ access_token: accessToken, code: monerailsOtpCode.trim() })
        }
      );
      await loadOrder(accessToken);
      setMonerailsOtpCode("");
      setNotice(response.authorization.instructions || "Code transmis. Vérifiez le statut de votre paiement.");
    } catch (err) {
      setError(err instanceof Error ? err.message : "Impossible de transmettre le code de validation.");
    } finally {
      setSaving(false);
    }
  }

  async function submitPayment() {
    if (!accessToken) return;
    setSaving(true);
    setError("");
    setNotice("");
    try {
      await publicApi("/public/commerce/orders/payment-submission", {
        method: "POST",
        body: JSON.stringify({ access_token: accessToken })
      });
      await loadOrder(accessToken);
      setNotice("Votre déclaration de paiement a été transmise. La confirmation finale dépend encore de la vérification de l'encaissement.");
    } catch (err) {
      setError(err instanceof Error ? err.message : "Impossible de transmettre la confirmation.");
    } finally {
      setSaving(false);
    }
  }

  async function refreshOrder() {
    if (!accessToken) return;
    setSaving(true);
    setError("");
    try {
      await loadOrder(accessToken);
      setNotice("Statut de la commande actualisé.");
    } catch (err) {
      setError(err instanceof Error ? err.message : "Impossible d'actualiser la commande.");
    } finally {
      setSaving(false);
    }
  }

  function newOrder() {
    window.sessionStorage.removeItem("ticket-order:" + slug);
    window.sessionStorage.removeItem("ticket-payment:" + slug);
    setAccessToken("");
    setPaymentInstructions(null);
    setCheckoutQuote(null);
    setOrder(null);
    setNotice("");
    setError("");
  }

  if (loading) {
    return <main className="checkout-loading"><LoaderCircle className="spin" size={26} /><span>Chargement de l'événement…</span></main>;
  }

  if (!event) {
    return <main className="checkout-unavailable"><Ticket size={34} /><h1>Événement indisponible</h1><p>{error || "Ce lien n'est plus disponible."}</p><Link href="/" className="text-link"><ArrowLeft size={16} /> Retour aux événements</Link></main>;
  }

  const isPaid = order?.order.payment_status === "paid";
  const maxQuantity = Math.min(8, chosenType?.available || 1);
  const total = (chosenType?.unit_price || 0) * quantity;
  const pdfUrl = accessToken
    ? API_URL + "/public/commerce/orders/" + encodeURIComponent(accessToken) + "/tickets.pdf"
    : "";

  return (
    <main className="checkout-shell">
      <header className="checkout-header">
        <Link href="/" className="brand"><span className="brand-mark"><Ticket size={19} /></span><span>ORIA<span className="brand-dot"> TICKET</span></span></Link>
        <Link href="/" className="back-link"><ArrowLeft size={16} /> Tous les événements</Link>
      </header>

      <div className="checkout-grid">
        <section className="checkout-event">
          {event.banner_url ? <img src={event.banner_url} alt={"Affiche de " + event.title} className="checkout-banner" /> : <div className="checkout-banner banner-fallback"><Ticket size={54} /><span>ORIA TICKET · VOTRE ÉVÉNEMENT</span></div>}
          <div className="checkout-event-copy">
            <p className="eyebrow"><span className="eyebrow-line" /> Réservation en ligne</p>
            <h1>{event.title}</h1>
            {event.description && <p className="checkout-description">{event.description}</p>}
            <div className="event-facts">
              <div><CalendarDays size={18} /><span><small>Date et heure</small><strong>{formatDate(event.starts_at)}</strong></span></div>
              <div><MapPin size={18} /><span><small>Lieu</small><strong>{event.venue}</strong></span></div>
            </div>
            <div className="checkout-trust"><ShieldCheck size={16} /> Billets avec QR code unique après confirmation du paiement.</div>
          </div>
        </section>

        <section className="checkout-panel">
          {error && <div className="feedback error" role="alert">{error}</div>}
          {notice && <div className="feedback success" role="status">{notice}</div>}

          {!order ? (
            <form onSubmit={createOrder} className="booking-form">
              <p className="eyebrow">Votre réservation</p>
              <h2>Choisissez vos billets.</h2>
              <div className="form-section">
                <label className="field-label">Catégorie de billet</label>
                <div className="ticket-options">
                  {event.ticket_types.map((item) => (
                    <button type="button" key={item.id} disabled={item.available < 1} onClick={() => { setSelectedType(item.id); setQuantity(1); setCheckoutQuote(null); }} className={"ticket-option" + (selectedType === item.id ? " selected" : "")}>
                      <span><strong>{item.name}</strong><small>{item.available > 0 ? item.available + " place(s) disponible(s)" : "Épuisé"}</small></span>
                      <b>{formatMoney(item.unit_price, event.currency)}</b>
                    </button>
                  ))}
                </div>
              </div>

              <div className="form-section">
                <label className="field-label" htmlFor="ticket-quantity">Nombre de billets</label>
                <div className="quantity-control">
                  <button type="button" aria-label="Retirer un billet" disabled={quantity <= 1} onClick={() => { setQuantity((value) => Math.max(1, value - 1)); setCheckoutQuote(null); }}>−</button>
                  <strong>{quantity}</strong>
                  <button type="button" aria-label="Ajouter un billet" disabled={quantity >= maxQuantity} onClick={() => { setQuantity((value) => Math.min(maxQuantity, value + 1)); setCheckoutQuote(null); }}>+</button>
                </div>
              </div>

              <div className="form-section">
                <label className="field-label" htmlFor="buyer-name">Vos coordonnées</label>
                <div className="form-fields">
                  <input id="buyer-name" required maxLength={160} value={buyerName} onChange={(e) => setBuyerName(e.target.value)} placeholder="Nom complet" />
                  <input required inputMode="tel" value={buyerPhone} onChange={(e) => setBuyerPhone(e.target.value)} placeholder="Téléphone (+241…)" />
                  <input type="email" value={buyerEmail} onChange={(e) => setBuyerEmail(e.target.value)} placeholder="E-mail (facultatif)" />
                </div>
              </div>

              <div className="form-section">
                <label className="field-label" htmlFor="payment-method">Moyen de paiement</label>
                <div className="payment-method-options" role="group" aria-label="Choix de l'opérateur Mobile Money">
                  {availablePaymentMethods.map((method) => (
                    <button
                      type="button"
                      key={method}
                      aria-pressed={paymentMethod === method}
                      className={"payment-method-option" + (paymentMethod === method ? " selected" : "")}
                      onClick={() => { setPaymentMethod(method); setCheckoutQuote(null); }}
                    >
                      <Wallet size={16} />
                      <span>{method === "moov_money" ? "Moov Money" : "Airtel Money"}</span>
                    </button>
                  ))}
                </div>
                <div className="form-fields payer-fields">
                  <input required maxLength={160} value={payerName} onChange={(e) => setPayerName(e.target.value)} placeholder="Nom du titulaire du compte payeur" />
                  <input required inputMode="tel" value={payerPhone} onChange={(e) => { setPayerPhone(e.target.value); setCheckoutQuote(null); }} placeholder="Numéro utilisé pour payer" />
                </div>
              </div>

              {visibleCheckoutQuote && (
                <div className="order-summary">
                  <div><span>Prix des billets</span><strong>{formatMoney(visibleCheckoutQuote.ticket_amount, visibleCheckoutQuote.currency)}</strong></div>
                  <div><span>{visibleCheckoutQuote.provider === "monerails" ? "Frais Monerails · à votre charge" : visibleCheckoutQuote.provider === "marzpay" ? "Frais MarzPay · à votre charge" : "Frais d'encaissement"}</span><strong>{formatMoney(visibleCheckoutQuote.customer_fee_amount, visibleCheckoutQuote.currency)}</strong></div>
                </div>
              )}
              {visibleCheckoutQuote && ["marzpay", "monerails"].includes(visibleCheckoutQuote.provider) && (
                <p className="fee-disclosure">
                  Ces frais d'encaissement sont facturés par {visibleCheckoutQuote.provider === "monerails" ? "Monerails" : "MarzPay"} et restent à votre charge. Le montant estimé est présenté avant confirmation.
                </p>
              )}
              <p className="fee-disclosure">
                La commission ORIA TICKET de 250 FCFA par billet payé est prélevée sur la recette de l'organisateur : elle n'est pas ajoutée au montant demandé à l'acheteur.
              </p>
              <div className="total-row">
                <span>{visibleCheckoutQuote ? "Total à payer" : "Sous-total billets"}</span>
                <strong>{formatMoney(visibleCheckoutQuote?.checkout_amount ?? total, visibleCheckoutQuote?.currency || event.currency)}</strong>
              </div>
              <button className="button button-dark full-button" type="submit" disabled={saving || !chosenType || !buyerName.trim() || !buyerPhone.trim() || !payerName.trim() || !payerPhone.trim()}>
                {saving ? <LoaderCircle className="spin" size={18} /> : <Ticket size={18} />}
                {visibleCheckoutQuote ? "Confirmer et lancer le paiement" : "Voir les frais et continuer"}
              </button>
              <p className="form-legal">La réservation ne vaut pas confirmation de paiement. Le billet sera délivré après confirmation effective de l'encaissement.</p>
            </form>
          ) : (
            <div className="order-state">
              <span className={"order-state-icon" + (isPaid ? " paid" : "")}>{isPaid ? <CheckCircle2 size={28} /> : <Wallet size={27} />}</span>
              <p className="eyebrow">Commande {order.order.reference}</p>
              <h2>{isPaid ? "Votre place est confirmée." : "Finalisez votre réservation."}</h2>
              <div className="order-status"><span className={"status-dot" + (isPaid ? " paid" : "")} />{statusLabels[order.order.payment_status] || order.order.payment_status}</div>
              {!isPaid && <p className="form-legal">La confirmation est vérifiée automatiquement pendant que cette page reste ouverte.</p>}
              <div className="order-summary">
                <div><span>Événement</span><strong>{order.event.title}</strong></div>
                <div><span>Billet(s)</span><strong>{order.order.quantity} × {order.ticket_type.name}</strong></div>
                <div><span>Prix des billets</span><strong>{formatMoney(order.order.total_amount, order.order.currency)}</strong></div>
                {(order.order.checkout_fee_amount || 0) > 0 && (
                  <div><span>Frais d'encaissement</span><strong>{formatMoney(order.order.checkout_fee_amount || 0, order.order.currency)}</strong></div>
                )}
                <div><span>Total payé</span><strong>{formatMoney(order.order.checkout_amount || order.order.total_amount, order.order.currency)}</strong></div>
              </div>

              {!isPaid && (
                <div className="payment-instructions">
                  <div className="instruction-title"><Wallet size={18} /><strong>Instructions de paiement</strong></div>
                  {paymentInstructions?.mode && paymentInstructions.mode !== "manual_transfer" ? (
                    <>
                      <p>{paymentInstructions.instructions || "Suivez la demande de paiement envoyée sur votre téléphone."}</p>
                      {paymentInstructions.ussd_code && <strong className="payment-number">{paymentInstructions.ussd_code}</strong>}
                      {paymentInstructions.payment_url && <a className="button button-dark full-button" href={paymentInstructions.payment_url} target="_blank" rel="noreferrer">Ouvrir la page de paiement <ArrowUpRight size={16} /></a>}
                      {paymentInstructions.mode === "otp" && order.order.payment_status === "pending_payment" && (
                        <div className="manual-code-form">
                          <input
                            value={monerailsOtpCode}
                            onChange={(event) => setMonerailsOtpCode(event.target.value)}
                            maxLength={8}
                            minLength={4}
                            inputMode="numeric"
                            pattern="[0-9]{4,8}"
                            placeholder="Code reçu de l'opérateur"
                          />
                          <button type="button" className="button button-dark full-button" onClick={submitMonerailsOtp} disabled={saving || !monerailsOtpCode.trim()}>
                            {saving ? <LoaderCircle className="spin" size={18} /> : <CheckCircle2 size={18} />} Valider le code
                          </button>
                        </div>
                      )}
                      <strong className="payment-number">{formatMoney(order.order.checkout_amount ?? order.order.total_amount, order.order.currency)}</strong>
                      <p className="instruction-note">Ne relancez pas une deuxième demande. Le statut sera actualisé automatiquement après confirmation du prestataire.</p>
                    </>
                  ) : (
                    <>
                      <p>Effectuez le transfert via {paymentInstructions?.provider === "moov_money" ? "Moov Money" : "Airtel Money"} vers le numéro de collecte indiqué :</p>
                      <strong className="payment-number">{paymentInstructions?.recipient_number || (paymentInstructions?.provider === "moov_money" ? event.moov_money_number : event.airtel_money_number) || "Numéro non renseigné"}</strong>
                      {(paymentInstructions?.instructions || event.payment_instructions) && <p className="instruction-note">{paymentInstructions?.instructions || event.payment_instructions}</p>}
                      {order.order.payment_status === "pending_payment" && <button type="button" className="button button-dark full-button" onClick={submitPayment} disabled={saving}>{saving ? <LoaderCircle className="spin" size={18} /> : <CheckCircle2 size={18} />} J'ai effectué le paiement</button>}
                    </>
                  )}
                  <button type="button" className="button button-light full-button" onClick={refreshOrder} disabled={saving}><Clock3 size={17} /> Actualiser le statut</button>
                </div>
              )}

              {isPaid && (
                <div className="paid-download">
                  <p>Votre paiement est confirmé. Vos billets numériques sont prêts.</p>
                  <a className="button button-dark full-button" href={pdfUrl} target="_blank" rel="noreferrer"><Download size={18} /> Télécharger mes billets PDF</a>
                  <button type="button" className="button button-light full-button" onClick={refreshOrder} disabled={saving}>Actualiser la commande</button>
                </div>
              )}
              <button type="button" className="text-link reset-order" onClick={newOrder}>Créer une autre réservation <ArrowUpRight size={15} /></button>
            </div>
          )}
        </section>
      </div>

      <footer className="checkout-footer"><span>ORIA TICKET · GABON</span><span>Paiement sécurisé par les canaux indiqués par l'organisateur.</span></footer>
    </main>
  );
}