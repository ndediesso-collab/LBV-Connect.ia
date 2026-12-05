"use client";

import { useCallback, useEffect, useState, type FormEvent } from "react";
import { useParams } from "next/navigation";
import { CalendarDays, CheckCircle2, LoaderCircle, MapPin, Ticket, Wallet } from "lucide-react";

const API_URL = (process.env.NEXT_PUBLIC_API_URL || "https://lbv-connect-api.onrender.com").replace(/\/$/, "");

type TicketType = {
  id: string; name: string; description: string | null; unit_price: number;
  quantity_total: number; available: number;
};
type PublicEvent = {
  id: string; slug: string; title: string; description: string | null; venue: string;
  starts_at: string; ends_at: string | null; timezone: string; currency: string;
  sales_open_at: string | null; sales_close_at: string | null;
  airtel_money_number: string | null; moov_money_number: string | null;
  payment_instructions: string | null; ticket_types: TicketType[];
};
type PublicOrder = {
  order: {
    reference: string; buyer_name: string; buyer_phone: string; quantity: number;
    total_amount: number; currency: string; payment_method: string; payment_status: string;
    payment_reference: string | null;
    payer_name?: string | null;
    payer_phone?: string | null;
  };
  event: { title: string; venue: string; starts_at: string; timezone: string };
  ticket_type: { name: string };
  tickets: Array<{ id: string; ticket_code: string; holder_name: string; status: string }>;
};

function dateLabel(value: string) {
  const date = new Date(value);
  return Number.isNaN(date.getTime())
    ? value
    : new Intl.DateTimeFormat("fr-GA", { dateStyle: "full", timeStyle: "short" }).format(date);
}
function money(value: number, currency: string) {
  return new Intl.NumberFormat("fr-GA").format(value) + " " + currency;
}
const paymentStatus: Record<string, string> = {
  pending_payment: "En attente de paiement",
  payment_submitted: "Coordonnées du payeur envoyées — vérification en cours",
  paid: "Paiement confirmé",
  rejected: "Paiement refusé — vérifie les coordonnées du compte payeur",
  expired: "Délai de paiement expiré",
  cancelled: "Commande annulée",
};

export default function PublicEventPurchasePage() {
  const params = useParams<{ slug: string }>();
  const slug = params.slug;
  const [event, setEvent] = useState<PublicEvent | null>(null);
  const [selectedType, setSelectedType] = useState("");
  const [quantity, setQuantity] = useState(1);
  const [buyer, setBuyer] = useState({ name: "", phone: "", email: "" });
  const [paymentMethod, setPaymentMethod] = useState<"airtel_money" | "moov_money">("airtel_money");
  const [accessToken, setAccessToken] = useState("");
  const [order, setOrder] = useState<PublicOrder | null>(null);
  const [payerName, setPayerName] = useState("");
  const [payerPhone, setPayerPhone] = useState("");
  const [loading, setLoading] = useState(true);
  const [saving, setSaving] = useState(false);
  const [error, setError] = useState("");
  const [notice, setNotice] = useState("");

  const api = useCallback(async <T,>(path: string, init: RequestInit = {}): Promise<T> => {
    const headers = new Headers(init.headers);
    headers.set("Content-Type", "application/json");
    const response = await fetch(`${API_URL}${path}`, { ...init, headers, cache: "no-store" });
    const payload = await response.json().catch(() => ({}));
    if (!response.ok) throw new Error(typeof payload.detail === "string" ? payload.detail : "Une erreur est survenue.");
    return payload as T;
  }, []);

  const loadOrder = useCallback(async (token: string) => {
    const payload = await api<PublicOrder>(`/public/commerce/orders/${encodeURIComponent(token)}`);
    setOrder(payload);
    setPayerName(current => current.trim() ? current : payload.order.payer_name || payload.order.buyer_name || "");
    setPayerPhone(current => current.trim() ? current : payload.order.payer_phone || payload.order.buyer_phone || "");
    return payload;
  }, [api]);

  useEffect(() => {
    let active = true;
    void api<{ event: PublicEvent }>(`/public/commerce/events/${encodeURIComponent(slug)}`)
      .then(payload => {
        if (!active) return;
        setEvent(payload.event);
        setSelectedType(payload.event.ticket_types?.[0]?.id || "");
        if (!payload.event.airtel_money_number && payload.event.moov_money_number) {
          setPaymentMethod("moov_money");
        }
      })
      .catch(err => { if (active) setError(err instanceof Error ? err.message : "Événement indisponible."); })
      .finally(() => { if (active) setLoading(false); });
    const queryToken = typeof window !== "undefined"
      ? new URLSearchParams(window.location.search).get("order")
      : null;
    const savedToken = queryToken || (
      typeof window !== "undefined"
        ? window.sessionStorage.getItem(`oria-ticket-order:${slug}`)
        : null
    );
    if (savedToken && savedToken.length >= 32 && savedToken.length <= 256) {
      window.sessionStorage.setItem(`oria-ticket-order:${slug}`, savedToken);
      void Promise.resolve().then(() => {
        if (!active) return;
        setAccessToken(savedToken);
        return loadOrder(savedToken);
      }).catch(() => {
        if (active) window.sessionStorage.removeItem(`oria-ticket-order:${slug}`);
      });
    }
    return () => { active = false; };
  }, [api, loadOrder, slug]);

  const chosenType = event?.ticket_types.find(item => item.id === selectedType) || null;
  const total = (chosenType?.unit_price || 0) * quantity;
  const paymentNumber = paymentMethod === "airtel_money"
    ? event?.airtel_money_number
    : event?.moov_money_number;

  async function createOrder(formEvent: FormEvent<HTMLFormElement>) {
    formEvent.preventDefault();
    if (!event || !selectedType) return;
    if (!paymentNumber) {
      setError("Aucun numéro de paiement n'est configuré pour cet événement.");
      return;
    }
    setSaving(true); setError(""); setNotice("");
    try {
      const payload = await api<{ order: { reference: string }; access_token: string }>(
        `/public/commerce/events/${encodeURIComponent(slug)}/orders`,
        {
          method: "POST",
          body: JSON.stringify({
            ticket_type_id: selectedType,
            quantity,
            buyer_name: buyer.name.trim(),
            buyer_phone: buyer.phone.trim(),
            buyer_email: buyer.email.trim() || null,
            payer_name: payerName.trim(),
            payer_phone: payerPhone.trim(),
            payment_method: paymentMethod,
          }),
        },
      );
      setAccessToken(payload.access_token);
      window.sessionStorage.setItem(`oria-ticket-order:${slug}`, payload.access_token);
      await loadOrder(payload.access_token);
      setPayerName(payerName.trim());
      setPayerPhone(payerPhone.trim());
      setNotice("Commande créée. Les coordonnées du compte payeur sont déjà enregistrées. Effectue le transfert sur le numéro indiqué, puis confirme simplement le paiement.");
    } catch (err) {
      setError(err instanceof Error ? err.message : "Impossible de créer la commande.");
    } finally { setSaving(false); }
  }

  async function submitPayment(formEvent?: FormEvent<HTMLFormElement>) {
    formEvent?.preventDefault();
    if (!accessToken) return;
    setSaving(true); setError(""); setNotice("");
    try {
      await api("/public/commerce/orders/payment-submission", {
        method: "POST",
        body: JSON.stringify({
          access_token: accessToken,
        }),
      });
      setNotice("Confirmation transmise. L'organisateur vérifiera le transfert Airtel Money ou Moov Money avant l'émission des billets.");
      await loadOrder(accessToken);
    } catch (err) {
      setError(err instanceof Error ? err.message : "Impossible de transmettre les coordonnées du compte payeur.");
    } finally { setSaving(false); }
  }

  async function refreshStatus() {
    if (!accessToken) return;
    setSaving(true); setError("");
    try {
      await loadOrder(accessToken);
      setNotice("Statut actualisé.");
    } catch (err) {
      setError(err instanceof Error ? err.message : "Impossible d'actualiser la commande.");
    } finally { setSaving(false); }
  }

  function resetOrder() {
    window.sessionStorage.removeItem(`oria-ticket-order:${slug}`);
    window.history.replaceState({}, "", window.location.pathname);
    setAccessToken("");
    setOrder(null);
    setPayerName("");
    setPayerPhone("");
    setNotice("");
    setError("");
  }

  const paid = order?.order.payment_status === "paid";

  if (loading) {
    return <main className="grid min-h-screen place-items-center bg-background text-muted"><LoaderCircle className="animate-spin" size={24} /></main>;
  }
  if (!event) {
    return <main className="grid min-h-screen place-items-center bg-background px-5 text-center"><div><h1 className="text-2xl font-semibold">Événement introuvable</h1><p className="mt-2 text-sm text-muted">Ce lien n&apos;est plus disponible.</p></div></main>;
  }

  return (
    <main className="min-h-screen bg-background px-4 py-8 text-foreground sm:px-6">
      <div className="mx-auto grid max-w-5xl gap-5 lg:grid-cols-[1fr_420px]">
        <section className="rounded-3xl border border-border bg-surface p-6 sm:p-8">
          <div className="inline-flex items-center gap-2 rounded-full border border-border px-3 py-1.5 text-[11px] font-semibold text-muted"><Ticket size={14} /> Billetterie sécurisée ORIA</div>
          <h1 className="mt-5 text-3xl font-semibold tracking-tight sm:text-4xl">{event.title}</h1>
          <div className="mt-4 grid gap-2 text-sm text-muted">
            <p className="flex items-center gap-2"><CalendarDays size={16} /> {dateLabel(event.starts_at)}</p>
            <p className="flex items-center gap-2"><MapPin size={16} /> {event.venue}</p>
          </div>
          {event.description && <p className="mt-5 whitespace-pre-wrap text-sm leading-7 text-muted">{event.description}</p>}
          <div className="mt-7 border-t border-border pt-5">
            <h2 className="font-semibold">Informations importantes</h2>
            <p className="mt-2 text-sm leading-6 text-muted">
              Choisis tes billets, indique ton numéro de téléphone et règle ton achat avec Airtel Money ou Moov Money. Le billet QR est émis après vérification du paiement par l&apos;organisateur.
            </p>
          </div>
        </section>

        <section className="rounded-3xl border border-border bg-surface p-5 sm:p-6">
          {error && <div role="alert" className="mb-4 rounded-xl border border-red-300 bg-red-50 px-3 py-2.5 text-xs text-red-800">{error}</div>}
          {notice && <div className="mb-4 rounded-xl border border-border bg-surface-secondary px-3 py-2.5 text-xs">{notice}</div>}

          {!order ? (
            <form onSubmit={createOrder}>
              <h2 className="text-xl font-semibold">Réserver mes billets</h2>
              <p className="mt-1 text-xs text-muted">Aucun compte ORIA n&apos;est nécessaire.</p>
              <div className="mt-5 grid gap-3">
                <label className="grid gap-1.5 text-xs font-semibold">Type de billet
                  <select value={selectedType} onChange={e => setSelectedType(e.target.value)} required className="rounded-xl border border-border bg-background px-3 py-3 text-sm font-normal">
                    {event.ticket_types.map(type => <option key={type.id} value={type.id} disabled={type.available < 1}>{type.name} — {money(type.unit_price, event.currency)} ({type.available} restant)</option>)}
                  </select>
                </label>
                <label className="grid gap-1.5 text-xs font-semibold">Nombre de billets
                  <select value={quantity} onChange={e => setQuantity(Number(e.target.value))} className="rounded-xl border border-border bg-background px-3 py-3 text-sm font-normal">
                    {Array.from({ length: Math.min(8, chosenType?.available || 0) }, (_, i) => i + 1).map(n => <option key={n} value={n}>{n}</option>)}
                  </select>
                </label>
                <label className="grid gap-1.5 text-xs font-semibold">Nom complet
                  <input required minLength={2} maxLength={160} value={buyer.name} onChange={e => setBuyer(v => ({ ...v, name: e.target.value }))} placeholder="Nom et prénom" className="rounded-xl border border-border bg-background px-3 py-3 text-sm font-normal" />
                </label>
                <label className="grid gap-1.5 text-xs font-semibold">Téléphone du client
                  <input required type="tel" minLength={9} maxLength={16} value={buyer.phone} onChange={e => {
                    const value = e.target.value;
                    setBuyer(v => ({ ...v, phone: value }));
                    setPayerPhone(current => current.trim() ? current : value);
                  }} placeholder="+24106000000" className="rounded-xl border border-border bg-background px-3 py-3 text-sm font-normal" />
                </label>
                <div className="grid gap-3 rounded-xl border border-border bg-surface-secondary p-3 sm:col-span-2">
                  <p className="text-xs font-semibold">Compte Mobile Money utilisé pour le paiement</p>
                  <label className="grid gap-1.5 text-xs font-semibold">Nom exact du titulaire du compte
                    <input required minLength={2} maxLength={160} value={payerName} onChange={e => setPayerName(e.target.value)} autoComplete="name" placeholder="Nom affiché sur le compte Airtel Money / Moov Money" className="rounded-xl border border-border bg-background px-3 py-3 text-sm font-normal" />
                  </label>
                  <label className="grid gap-1.5 text-xs font-semibold">Numéro du compte qui effectuera le paiement
                    <input required type="tel" minLength={9} maxLength={16} pattern="\\+[1-9][0-9]{7,14}" value={payerPhone} onChange={e => setPayerPhone(e.target.value)} placeholder="+24106000000" className="rounded-xl border border-border bg-background px-3 py-3 text-sm font-normal" />
                  </label>
                  <p className="text-[10px] leading-4 text-muted">Ces coordonnées seront enregistrées avec la réservation. Tu n&apos;auras pas à les ressaisir après le transfert.</p>
                </div>
                <label className="grid gap-1.5 text-xs font-semibold">E-mail (facultatif)
                  <input type="email" maxLength={320} value={buyer.email} onChange={e => setBuyer(v => ({ ...v, email: e.target.value }))} placeholder="nom@exemple.com" className="rounded-xl border border-border bg-background px-3 py-3 text-sm font-normal" />
                </label>
              </div>
              <div className="mt-5 rounded-2xl bg-surface-secondary p-4">
                <div className="flex items-center justify-between text-sm"><span className="text-muted">Total à payer</span><strong className="text-lg">{money(total, event.currency)}</strong></div>
              </div>
              <div className="mt-5">
                <p className="mb-2 text-xs font-semibold">Moyen de paiement</p>
                <div className="grid gap-2">
                  {event.airtel_money_number && (
                    <button type="button" onClick={() => setPaymentMethod("airtel_money")} className={`rounded-xl border px-3 py-3 text-xs font-semibold ${paymentMethod === "airtel_money" ? "border-foreground bg-surface-secondary" : "border-border"}`}>Airtel Money</button>
                  )}
                  {event.moov_money_number && (
                    <button type="button" onClick={() => setPaymentMethod("moov_money")} className={`rounded-xl border px-3 py-3 text-xs font-semibold ${paymentMethod === "moov_money" ? "border-foreground bg-surface-secondary" : "border-border"}`}>Moov Money</button>
                  )}
                </div>
              </div>
              <button disabled={saving || !chosenType || chosenType.available < 1 || payerName.trim().length < 2 || !/^\\+[1-9][0-9]{7,14}$/.test(payerPhone.trim())} className="mt-5 inline-flex w-full items-center justify-center gap-2 rounded-xl bg-foreground px-4 py-3.5 text-sm font-semibold text-background disabled:opacity-40">
                {saving ? <LoaderCircle size={16} className="animate-spin" /> : <Ticket size={16} />} Continuer vers le paiement
              </button>
              <p className="mt-3 text-center text-[10px] leading-5 text-muted">Le billet n&apos;est pas émis tant que le paiement n&apos;a pas été vérifié.</p>
            </form>
          ) : (
            <div>
              <div className="flex items-center gap-2"><CheckCircle2 size={18} className="text-emerald-600" /><h2 className="text-xl font-semibold">Commande {order.order.reference}</h2></div>
              <div className="mt-4 rounded-xl border border-border p-3 text-sm">
                <div className="flex justify-between gap-3"><span className="text-muted">Billets</span><strong>{order.ticket_type.name} × {order.order.quantity}</strong></div>
                <div className="mt-2 flex justify-between gap-3"><span className="text-muted">Total</span><strong>{money(order.order.total_amount, order.order.currency)}</strong></div>
                <div className="mt-2 flex justify-between gap-3"><span className="text-muted">Statut</span><strong>{paymentStatus[order.order.payment_status] || order.order.payment_status}</strong></div>
              </div>

              {!paid && (
                <>
                  <div className="mt-5 rounded-xl bg-surface-secondary p-4">
                    <h3 className="flex items-center gap-2 text-sm font-semibold"><Wallet size={16} /> Effectue ton transfert</h3>
                    <p className="mt-2 text-xs leading-5 text-muted">
                      {order.order.payment_method === "airtel_money" ? "Airtel Money" : "Moov Money"} · Montant exact : <strong>{money(order.order.total_amount, order.order.currency)}</strong>
                    </p>
                    <div className="mt-3 rounded-lg border border-border bg-background p-3">
                      <p className="text-[10px] uppercase tracking-wide text-muted">Numéro destinataire</p>
                      <p className="mt-1 text-lg font-semibold">{paymentNumber || "Le numéro de paiement n'est pas configuré. Contacte l'organisateur."}</p>
                    </div>
                    {event.payment_instructions && <p className="mt-3 whitespace-pre-wrap text-xs leading-5 text-muted">{event.payment_instructions}</p>}
                  </div>
                  {order.order.payment_status !== "payment_submitted" && (
                    <div className="mt-5 grid gap-3">
                      {order.order.payer_name && order.order.payer_phone ? (
                        <div className="rounded-xl border border-border p-3">
                          <p className="text-[10px] font-semibold uppercase tracking-wide text-muted">Compte payeur enregistré à la réservation</p>
                          <p className="mt-2 text-sm font-semibold">{order.order.payer_name}</p>
                          <p className="mt-0.5 text-xs text-muted">{order.order.payer_phone}</p>
                        </div>
                      ) : (
                        <form onSubmit={submitPayment} className="grid gap-3 rounded-xl border border-amber-200 bg-amber-50 p-3">
                          <p className="text-xs leading-5 text-amber-900">Cette ancienne réservation ne contient pas encore les coordonnées du payeur. Complète-les pour continuer.</p>
                          <label className="grid gap-1.5 text-xs font-semibold">Nom exact du titulaire
                            <input required minLength={2} maxLength={160} value={payerName} onChange={e => setPayerName(e.target.value)} autoComplete="name" className="rounded-xl border border-border bg-background px-3 py-3 text-sm font-normal" />
                          </label>
                          <label className="grid gap-1.5 text-xs font-semibold">Numéro du compte payeur
                            <input required type="tel" minLength={9} maxLength={16} pattern="\\+[1-9][0-9]{7,14}" value={payerPhone} onChange={e => setPayerPhone(e.target.value)} className="rounded-xl border border-border bg-background px-3 py-3 text-sm font-normal" />
                          </label>
                          <button disabled={saving || payerName.trim().length < 2 || !/^\\+[1-9][0-9]{7,14}$/.test(payerPhone.trim())} className="rounded-xl bg-foreground px-4 py-3 text-sm font-semibold text-background disabled:opacity-40">Enregistrer les coordonnées</button>
                        </form>
                      )}
                      <button
                        type="button"
                        disabled={saving || !order.order.payer_name || !order.order.payer_phone}
                        onClick={() => void submitPayment()}
                        className="rounded-xl bg-foreground px-4 py-3 text-sm font-semibold text-background disabled:opacity-40"
                      >
                        {saving ? "Envoi…" : "J'ai effectué le transfert"}
                      </button>
                      <p className="text-[10px] leading-4 text-muted">En confirmant, tu indiques que le transfert a été effectué. Le billet reste en attente de la vérification par l&apos;organisateur.</p>
                    </div>
                  )}
                  <button disabled={saving} onClick={() => void refreshStatus()} className="mt-3 w-full rounded-xl border border-border px-4 py-3 text-xs font-semibold disabled:opacity-40">Actualiser le statut</button>
                </>
              )}

              {paid && (
                <div className="mt-5 rounded-xl border border-emerald-300 bg-emerald-50 p-4 text-emerald-900">
                  <h3 className="font-semibold">Paiement confirmé !</h3>
                  <p className="mt-1 text-xs leading-5">Tes billets électroniques sont prêts. Télécharge le PDF et présente le QR code à l&apos;entrée.</p>
                  <a href={`${API_URL}/public/commerce/orders/${encodeURIComponent(accessToken)}/tickets.pdf`} className="mt-4 inline-flex w-full items-center justify-center rounded-xl bg-emerald-800 px-4 py-3 text-sm font-semibold text-white">Télécharger mes billets PDF</a>
                  <a href={`${API_URL}/public/commerce/orders/${encodeURIComponent(accessToken)}/receipt.pdf`} className="mt-2 inline-flex w-full items-center justify-center rounded-xl border border-emerald-300 bg-white px-4 py-3 text-sm font-semibold text-emerald-900">Télécharger mon reçu de paiement</a>
                  <div className="mt-3 space-y-2">
                    {order.tickets.map(ticket => <div key={ticket.id} className="rounded-lg border border-emerald-200 bg-white px-3 py-2 text-xs"><strong>{ticket.ticket_code}</strong> · {ticket.holder_name}</div>)}
                  </div>
                </div>
              )}
              <button onClick={resetOrder} className="mt-5 w-full text-xs text-muted underline">Terminer / nouvelle commande</button>
            </div>
          )}
        </section>
      </div>
      <footer className="mx-auto mt-8 max-w-5xl text-center text-[10px] text-muted">Billetterie propulsée par ORIA Commerce.</footer>
    </main>
  );
}
