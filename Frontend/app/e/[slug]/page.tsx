"use client";

import { useCallback, useEffect, useState, type FormEvent } from "react";
import { useParams } from "next/navigation";
import { ArrowLeft, CalendarDays, CheckCircle2, Clock3, LoaderCircle, MapPin, Minus, Plus, ShieldCheck, Ticket, Wallet } from "lucide-react";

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
  payment_instructions: string | null; banner_url?: string | null; ticket_types: TicketType[];
};
type PublicOrder = {
  order: {
    reference: string; buyer_name: string; buyer_phone: string; quantity: number;
    total_amount: number; currency: string; payment_method: string; payment_status: string;
    payment_reference: string | null;
    payer_name?: string | null;
    payer_phone?: string | null;
    payment_provider?: string | null;
    provider_status?: string | null;
  };
  payment_attempt?: {
    status: string;
    provider_reference: string;
    provider_transaction_uuid: string | null;
    provider_mode?: "sandbox" | "live" | null;
    provider_network?: string | null;
  } | null;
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
function normalizePhone(value: string) {
  return value.trim().replace(/[\\s().-]/g, "");
}
const paymentStatus: Record<string, string> = {
  pending_payment: "En attente de paiement",
  payment_submitted: "Coordonnées du payeur envoyées — vérification en cours",
  paid: "Paiement confirmé",
  rejected: "Paiement refusé — vérifie les coordonnées du compte payeur",
  expired: "Délai de paiement expiré",
  cancelled: "Commande annulée",
};
const marzPayStatusLabels: Record<string, string> = {
  initiating: "Initialisation du paiement",
  pending: "Paiement en attente",
  processing: "Demande Airtel envoyée",
  completed: "Paiement confirmé",
  failed: "Paiement refusé",
  cancelled: "Paiement annulé",
  sandbox: "Mode test — aucun débit réel",
  initiation_unknown: "Vérification de la demande",
  review_required: "Vérification complémentaire nécessaire",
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
    setPayerName(current => current.trim() ? current : payload.order.payer_name || "");
    setPayerPhone(current => current.trim() ? current : payload.order.payer_phone || "");
    return payload;
  }, [api]);

  useEffect(() => {
    let active = true;
    void api<{ event: PublicEvent }>(`/public/commerce/events/${encodeURIComponent(slug)}`)
      .then(payload => {
        if (!active) return;
        setEvent(payload.event);
        setSelectedType(payload.event.ticket_types?.find(item => item.available > 0)?.id || payload.event.ticket_types?.[0]?.id || "");
        if (payload.event.currency !== "XAF" && !payload.event.airtel_money_number && payload.event.moov_money_number) {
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

  useEffect(() => {
    const providerStatus = order?.payment_attempt?.status || order?.order.provider_status || "";
    const terminalProviderStatuses = ["completed", "failed", "cancelled", "sandbox", "review_required"];
    if (
      !accessToken
      || order?.order.payment_provider !== "marzpay"
      || order.order.payment_status === "paid"
      || terminalProviderStatuses.includes(providerStatus)
    ) return;
    let active = true;
    const timer = window.setInterval(() => {
      void api(`/public/commerce/orders/${encodeURIComponent(accessToken)}/marzpay-status`)
        .then(() => active ? loadOrder(accessToken) : undefined)
        .catch(() => undefined);
    }, 10000);
    return () => { active = false; window.clearInterval(timer); };
  }, [accessToken, api, loadOrder, order?.order.payment_provider, order?.order.payment_status, order?.order.provider_status, order?.payment_attempt?.status]);

  const chosenType = event?.ticket_types.find(item => item.id === selectedType) || null;
  const total = (chosenType?.unit_price || 0) * quantity;
  const usesMarzPay = paymentMethod === "airtel_money" && event?.currency === "XAF";
  const paymentNumber = paymentMethod === "airtel_money"
    ? event?.airtel_money_number
    : event?.moov_money_number;
  const needsManualRecipient = !usesMarzPay;
  const maxQuantity = Math.min(8, chosenType?.available || 0);
  const orderPaymentNumber = order
    ? (order.order.payment_method === "airtel_money" ? event?.airtel_money_number : event?.moov_money_number)
    : paymentNumber;

  async function createOrder(formEvent: FormEvent<HTMLFormElement>) {
    formEvent.preventDefault();
    if (!event || !selectedType) return;
    if (needsManualRecipient && !paymentNumber) {
      setError("Aucun numéro de paiement n'est configuré pour cet événement.");
      return;
    }
    if (usesMarzPay && !/^\+241[0-9]{8}$/.test(payerPhone.trim())) {
      setError("Pour Airtel Money au Gabon, saisis le numéro du compte payeur au format +241XXXXXXXX.");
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
            buyer_phone: normalizePhone(buyer.phone),
            buyer_email: buyer.email.trim() || null,
            payer_name: payerName.trim(),
            payer_phone: normalizePhone(payerPhone),
            payment_method: paymentMethod,
          }),
        },
      );
      setAccessToken(payload.access_token);
      window.sessionStorage.setItem(`oria-ticket-order:${slug}`, payload.access_token);
      await loadOrder(payload.access_token);
      setPayerName(payerName.trim());
      setPayerPhone(payerPhone.trim());

      if (usesMarzPay) {
        try {
          const payment = await api<{ status: string; message?: string }>(
            "/public/commerce/orders/marzpay/collect",
            { method: "POST", body: JSON.stringify({ access_token: payload.access_token }) },
          );
          await loadOrder(payload.access_token);
          setNotice(payment.message || "Demande Airtel Money envoyée. Valide le paiement sur ton téléphone.");
        } catch (paymentError) {
          setError(paymentError instanceof Error ? paymentError.message : "Impossible d'initialiser le paiement MarzPay.");
          setNotice("Ta réservation est enregistrée. Tu peux vérifier le statut ou réessayer le paiement.");
        }
      } else {
        setNotice("Commande créée. Effectue le transfert vers le numéro indiqué, puis confirme le paiement.");
      }
    } catch (err) {
      setError(err instanceof Error ? err.message : "Impossible de créer la commande.");
    } finally { setSaving(false); }
  }

  async function submitPayment(formEvent?: FormEvent<HTMLFormElement>) {
    formEvent?.preventDefault();
    if (!accessToken) { setError("Lien de réservation introuvable. Rouvre le lien de ta commande."); return; }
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
    if (!accessToken) { setError("Lien de réservation introuvable. Rouvre le lien de ta commande."); return; }
    setSaving(true); setError("");
    try {
      const current = await loadOrder(accessToken);
      if (current.order.payment_provider === "marzpay") {
        await api(`/public/commerce/orders/${encodeURIComponent(accessToken)}/marzpay-status`);
        await loadOrder(accessToken);
      }
      setNotice("Statut actualisé.");
    } catch (err) {
      setError(err instanceof Error ? err.message : "Impossible d'actualiser la commande.");
    } finally { setSaving(false); }
  }

  async function retryMarzPayPayment() {
    if (!accessToken) return;
    setSaving(true); setError(""); setNotice("");
    try {
      const result = await api<{ status: string; message?: string }>(
        "/public/commerce/orders/marzpay/collect",
        { method: "POST", body: JSON.stringify({ access_token: accessToken }) },
      );
      await loadOrder(accessToken);
      setNotice(result.message || "Demande de paiement transmise à Airtel Money.");
    } catch (err) {
      setError(err instanceof Error ? err.message : "Impossible de relancer le paiement.");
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
    <main className="min-h-screen bg-background px-4 py-7 text-foreground sm:px-6 sm:py-10">
      <div className="mx-auto grid max-w-6xl items-start gap-5 lg:grid-cols-[minmax(0,1fr)_minmax(420px,0.92fr)] lg:gap-7">
        <div className="grid gap-4">
          {event.banner_url && (
            <div className="overflow-hidden rounded-[2rem] border border-border bg-surface shadow-sm">
              <img
                src={event.banner_url}
                alt={"Bannière de " + event.title}
                className="h-36 w-full object-cover sm:h-48 lg:h-56"
              />
            </div>
          )}
          <section className="relative isolate self-start overflow-hidden rounded-[2rem] bg-gradient-to-br from-neutral-950 via-neutral-900 to-amber-950 p-6 text-white shadow-xl sm:p-9">
            <div aria-hidden="true" className="pointer-events-none absolute -right-7 -top-8 -z-10 rotate-[-16deg] text-white/[0.07]">
              <Ticket size={230} strokeWidth={1.1} />
            </div>
            <div aria-hidden="true" className="pointer-events-none absolute -bottom-24 -left-16 -z-10 size-64 rounded-full bg-amber-400/10 blur-3xl" />
            <div className="inline-flex items-center gap-2 rounded-full border border-white/15 bg-white/10 px-3 py-1.5 text-[10px] font-bold uppercase tracking-[0.16em] text-white/80">
              <Ticket size={13} /> Billetterie officielle ORIA
            </div>
            <p className="mt-8 text-[10px] font-bold uppercase tracking-[0.24em] text-amber-300">Réservation en ligne</p>
            <h1 className="mt-3 max-w-xl text-3xl font-black leading-[1.08] tracking-tight sm:text-5xl">{event.title}</h1>
            {event.description && (
              <p className="mt-4 max-w-xl whitespace-pre-wrap text-sm leading-6 text-white/70 sm:text-base">{event.description}</p>
            )}
            <div className="mt-7 grid gap-2 sm:grid-cols-2">
              <div className="flex items-start gap-3 rounded-2xl border border-white/10 bg-white/[0.07] p-3.5">
                <CalendarDays size={18} className="mt-0.5 shrink-0 text-amber-300" />
                <div className="min-w-0">
                  <p className="text-[9px] font-bold uppercase tracking-[0.16em] text-white/45">Date et heure</p>
                  <p className="mt-1 text-xs font-semibold leading-5 text-white sm:text-sm">{dateLabel(event.starts_at)}</p>
                </div>
              </div>
              <div className="flex items-start gap-3 rounded-2xl border border-white/10 bg-white/[0.07] p-3.5">
                <MapPin size={18} className="mt-0.5 shrink-0 text-amber-300" />
                <div className="min-w-0">
                  <p className="text-[9px] font-bold uppercase tracking-[0.16em] text-white/45">Lieu</p>
                  <p className="mt-1 text-xs font-semibold leading-5 text-white sm:text-sm">{event.venue}</p>
                </div>
              </div>
            </div>
            <div className="mt-6 flex flex-wrap items-center gap-3 border-t border-white/10 pt-5 text-[11px] text-white/65">
              <span className="inline-flex items-center gap-1.5"><ShieldCheck size={14} className="text-amber-300" /> Réservation sans compte ORIA</span>
              <span className="hidden text-white/25 sm:inline">•</span>
              <span>Billet QR après confirmation du paiement</span>
            </div>
          </section>

          <section className="rounded-3xl border border-border bg-surface p-5 sm:p-6">
            <h2 className="text-sm font-bold">Comment ça marche ?</h2>
            <div className="mt-4 grid gap-4 sm:grid-cols-3">
              <div className="flex gap-3 sm:block">
                <span className="grid size-8 shrink-0 place-items-center rounded-xl bg-surface-secondary text-xs font-black">01</span>
                <div className="sm:mt-3">
                  <p className="text-xs font-bold">Choisis tes places</p>
                  <p className="mt-1 text-[11px] leading-5 text-muted">Sélectionne la catégorie et le nombre de billets souhaités.</p>
                </div>
              </div>
              <div className="flex gap-3 sm:block">
                <span className="grid size-8 shrink-0 place-items-center rounded-xl bg-surface-secondary text-xs font-black">02</span>
                <div className="sm:mt-3">
                  <p className="text-xs font-bold">Effectue le transfert</p>
                  <p className="mt-1 text-[11px] leading-5 text-muted">{event.currency === "XAF" ? "Valide la demande Airtel Money reçue sur ton téléphone." : "Paie avec Airtel Money ou Moov Money sur le numéro indiqué."}</p>
                </div>
              </div>
              <div className="flex gap-3 sm:block">
                <span className="grid size-8 shrink-0 place-items-center rounded-xl bg-surface-secondary text-xs font-black">03</span>
                <div className="sm:mt-3">
                  <p className="text-xs font-bold">Reçois tes billets</p>
                  <p className="mt-1 text-[11px] leading-5 text-muted">Après contrôle du paiement, télécharge tes billets et leurs QR codes.</p>
                </div>
              </div>
            </div>
          </section>
        </div>

        <section className="min-w-0 rounded-[2rem] border border-border bg-surface p-5 shadow-sm sm:p-7">
          {error && <div role="alert" className="mb-5 rounded-2xl border border-red-300 bg-red-50 px-4 py-3 text-xs leading-5 text-red-800">{error}</div>}
          {notice && <div role="status" className="mb-5 rounded-2xl border border-emerald-200 bg-emerald-50 px-4 py-3 text-xs leading-5 text-emerald-900">{notice}</div>}

          {!order ? (
            <form onSubmit={createOrder}>
              <div className="flex items-start justify-between gap-3">
                <div>
                  <p className="text-[10px] font-bold uppercase tracking-[0.18em] text-muted">Votre réservation</p>
                  <h2 className="mt-1 text-2xl font-black tracking-tight">Réserver mes billets</h2>
                  <p className="mt-1.5 text-xs leading-5 text-muted">Quelques informations suffisent. Aucun compte ORIA n&apos;est nécessaire.</p>
                </div>
                <span className="shrink-0 rounded-full bg-surface-secondary px-3 py-1.5 text-[10px] font-bold text-muted">Étape 1 / 2</span>
              </div>

              <div className="mt-7 border-t border-border pt-5">
                <div className="mb-3 flex items-center justify-between gap-3">
                  <h3 className="text-sm font-bold">1. Choisis ta catégorie</h3>
                  <span className="text-[10px] text-muted">{event.ticket_types.reduce((sum, item) => sum + item.available, 0)} place(s) disponible(s)</span>
                </div>
                {event.ticket_types.length > 0 ? (
                  <div className="grid gap-2">
                    {event.ticket_types.map(type => {
                      const active = type.id === selectedType;
                      return (
                        <button
                          key={type.id}
                          type="button"
                          disabled={type.available < 1}
                          aria-pressed={active}
                          onClick={() => { setSelectedType(type.id); setQuantity(1); }}
                          className={`flex w-full items-center justify-between gap-3 rounded-2xl border p-4 text-left transition focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-neutral-500 focus-visible:ring-offset-2 disabled:cursor-not-allowed disabled:opacity-45 ${active ? "border-neutral-950 bg-neutral-950 text-white shadow-md" : "border-border bg-background hover:border-foreground/40"}`}
                        >
                          <span className="min-w-0">
                            <span className="block text-sm font-bold">{type.name}</span>
                            {type.description && <span className={`mt-1 block text-[11px] leading-4 ${active ? "text-white/65" : "text-muted"}`}>{type.description}</span>}
                            <span className={`mt-2 inline-flex text-[10px] font-semibold ${active ? "text-amber-300" : "text-muted"}`}>{type.available > 0 ? `${type.available} restant(s)` : "Épuisé"}</span>
                          </span>
                          <span className="shrink-0 text-right">
                            <span className="block text-base font-black">{money(type.unit_price, event.currency)}</span>
                            <span className={`mt-0.5 block text-[9px] ${active ? "text-white/55" : "text-muted"}`}>par billet</span>
                          </span>
                        </button>
                      );
                    })}
                  </div>
                ) : (
                  <div className="rounded-2xl border border-dashed border-border bg-surface-secondary p-4 text-xs leading-5 text-muted">
                    Aucun billet n&apos;est actuellement disponible à la réservation.
                  </div>
                )}
              </div>

              <div className="mt-6 flex items-center justify-between gap-4 border-t border-border pt-5">
                <div>
                  <h3 className="text-sm font-bold">2. Nombre de billets</h3>
                  <p className="mt-1 text-[10px] text-muted">Maximum 8 billets par commande</p>
                </div>
                <div className="flex items-center gap-3 rounded-2xl border border-border bg-background p-1.5">
                  <button type="button" onClick={() => setQuantity(value => Math.max(1, value - 1))} disabled={quantity <= 1} aria-label="Retirer un billet" className="grid size-9 place-items-center rounded-xl text-foreground transition hover:bg-surface-secondary disabled:opacity-30"><Minus size={16} /></button>
                  <span aria-live="polite" className="min-w-5 text-center text-sm font-black tabular-nums">{quantity}</span>
                  <button type="button" onClick={() => setQuantity(value => Math.min(maxQuantity, value + 1))} disabled={!chosenType || quantity >= maxQuantity} aria-label="Ajouter un billet" className="grid size-9 place-items-center rounded-xl text-foreground transition hover:bg-surface-secondary disabled:opacity-30"><Plus size={16} /></button>
                </div>
              </div>

              <div className="mt-6 border-t border-border pt-5">
                <h3 className="text-sm font-bold">3. Tes coordonnées</h3>
                <div className="mt-3 grid gap-3 sm:grid-cols-2">
                  <label className="grid gap-1.5 text-[11px] font-bold sm:col-span-2">
                    Nom complet
                    <input required minLength={2} maxLength={160} autoComplete="name" value={buyer.name} onChange={e => setBuyer(v => ({ ...v, name: e.target.value }))} placeholder="Nom et prénom" className="h-12 w-full rounded-xl border border-border bg-background px-3.5 text-sm font-normal outline-none transition placeholder:text-muted/65 focus:border-foreground focus:ring-2 focus:ring-foreground/10" />
                  </label>
                  <label className="grid gap-1.5 text-[11px] font-bold">
                    Téléphone
                    <input required type="tel" minLength={9} maxLength={16} autoComplete="tel" value={buyer.phone} onChange={e => {
                      const value = normalizePhone(e.target.value);
                      setBuyer(v => ({ ...v, phone: value }));
                      setPayerPhone(current => current.trim() ? current : value);
                    }} placeholder="+241 06 00 00 00" className="h-12 w-full rounded-xl border border-border bg-background px-3.5 text-sm font-normal outline-none transition placeholder:text-muted/65 focus:border-foreground focus:ring-2 focus:ring-foreground/10" />
                  </label>
                  <label className="grid gap-1.5 text-[11px] font-bold">
                    E-mail <span className="font-normal text-muted">(facultatif)</span>
                    <input type="email" maxLength={320} autoComplete="email" value={buyer.email} onChange={e => setBuyer(v => ({ ...v, email: e.target.value }))} placeholder="nom@exemple.com" className="h-12 w-full rounded-xl border border-border bg-background px-3.5 text-sm font-normal outline-none transition placeholder:text-muted/65 focus:border-foreground focus:ring-2 focus:ring-foreground/10" />
                  </label>
                </div>
              </div>

              <div className="mt-6 border-t border-border pt-5">
                <h3 className="text-sm font-bold">4. Choisis ton moyen de paiement</h3>
                <div className="mt-3 grid gap-2 sm:grid-cols-2">
                  {(event.currency === "XAF" || event.airtel_money_number) && (
                    <button type="button" onClick={() => setPaymentMethod("airtel_money")} aria-pressed={paymentMethod === "airtel_money"} className={`flex min-h-14 items-center gap-3 rounded-2xl border px-4 py-3 text-left transition focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-neutral-500 focus-visible:ring-offset-2 ${paymentMethod === "airtel_money" ? "border-neutral-950 bg-neutral-950 text-white shadow-md" : "border-border bg-background hover:border-foreground/40"}`}>
                      <span className={`grid size-9 place-items-center rounded-xl text-sm font-black ${paymentMethod === "airtel_money" ? "bg-white text-neutral-950" : "bg-red-50 text-red-700"}`}>A</span>
                      <span><span className="block text-xs font-bold">Airtel Money</span><span className={`mt-0.5 block text-[9px] ${paymentMethod === "airtel_money" ? "text-white/60" : "text-muted"}`}>{event.currency === "XAF" ? "Paiement automatique via MarzPay" : "Paiement mobile"}</span></span>
                      {paymentMethod === "airtel_money" && <CheckCircle2 size={17} className="ml-auto text-amber-300" />}
                    </button>
                  )}
                  {event.moov_money_number && (
                    <button type="button" onClick={() => setPaymentMethod("moov_money")} aria-pressed={paymentMethod === "moov_money"} className={`flex min-h-14 items-center gap-3 rounded-2xl border px-4 py-3 text-left transition focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-neutral-500 focus-visible:ring-offset-2 ${paymentMethod === "moov_money" ? "border-neutral-950 bg-neutral-950 text-white shadow-md" : "border-border bg-background hover:border-foreground/40"}`}>
                      <span className={`grid size-9 place-items-center rounded-xl text-sm font-black ${paymentMethod === "moov_money" ? "bg-white text-neutral-950" : "bg-blue-50 text-blue-700"}`}>M</span>
                      <span><span className="block text-xs font-bold">Moov Money</span><span className={`mt-0.5 block text-[9px] ${paymentMethod === "moov_money" ? "text-white/60" : "text-muted"}`}>Paiement mobile</span></span>
                      {paymentMethod === "moov_money" && <CheckCircle2 size={17} className="ml-auto text-amber-300" />}
                    </button>
                  )}
                </div>
                {event.currency !== "XAF" && !event.airtel_money_number && !event.moov_money_number && (
                  <p className="mt-3 rounded-xl border border-amber-200 bg-amber-50 p-3 text-xs leading-5 text-amber-900">Le moyen de paiement de cet événement n&apos;est pas encore configuré. Contacte l&apos;organisateur.</p>
                )}
              </div>

              <div className="mt-6 rounded-2xl border border-border bg-surface-secondary p-4">
                <div className="flex items-center justify-between gap-3">
                  <div>
                    <p className="text-[10px] font-bold uppercase tracking-[0.16em] text-muted">Montant à régler</p>
                    <p className="mt-1 text-[10px] text-muted">{chosenType ? `${chosenType.name} × ${quantity}` : "Aucun billet sélectionné"}</p>
                  </div>
                  <strong className="text-xl font-black tracking-tight">{money(total, event.currency)}</strong>
                </div>
              </div>

              <div className="mt-5 rounded-2xl border border-border p-4">
                <h3 className="flex items-center gap-2 text-xs font-bold"><Wallet size={15} /> Coordonnées du compte qui paiera</h3>
                <p className="mt-1 text-[10px] leading-4 text-muted">{usesMarzPay ? "La demande de paiement sera envoyée sur ce compte Airtel Money." : "Le titulaire et le numéro doivent correspondre au compte Mobile Money qui effectuera réellement le transfert."}</p>
                <div className="mt-3 grid gap-3 sm:grid-cols-2">
                  <label className="grid gap-1.5 text-[11px] font-bold">
                    Nom exact du titulaire
                    <input required minLength={2} maxLength={160} autoComplete="name" value={payerName} onChange={e => setPayerName(e.target.value)} placeholder="Nom affiché sur le compte" className="h-12 w-full rounded-xl border border-border bg-background px-3.5 text-sm font-normal outline-none transition placeholder:text-muted/65 focus:border-foreground focus:ring-2 focus:ring-foreground/10" />
                  </label>
                  <label className="grid gap-1.5 text-[11px] font-bold">
                    Numéro du compte payeur
                    <input required type="tel" minLength={9} maxLength={16} pattern="\+[1-9][0-9]{7,14}" autoComplete="tel" value={payerPhone} onChange={e => setPayerPhone(normalizePhone(e.target.value))} placeholder="+241 06 00 00 00" className="h-12 w-full rounded-xl border border-border bg-background px-3.5 text-sm font-normal outline-none transition placeholder:text-muted/65 focus:border-foreground focus:ring-2 focus:ring-foreground/10" />
                  </label>
                </div>
                <p className="mt-2 text-[10px] leading-4 text-muted">{usesMarzPay ? "Vérifie le numéro : c'est ce compte qui recevra la demande de paiement." : "Tu n'auras pas à ressaisir ces informations après le transfert."}</p>
              </div>

              <button disabled={saving || !chosenType || chosenType.available < 1 || (needsManualRecipient && !paymentNumber) || (usesMarzPay && !/^\+241[0-9]{8}$/.test(payerPhone.trim())) || !buyer.name.trim() || !buyer.phone.trim() || payerName.trim().length < 2 || !/^\+[1-9][0-9]{7,14}$/.test(payerPhone.trim())} className="mt-5 inline-flex min-h-13 w-full items-center justify-center gap-2 rounded-2xl bg-neutral-950 px-5 py-4 text-sm font-bold text-white shadow-lg shadow-neutral-950/10 transition hover:bg-neutral-800 disabled:cursor-not-allowed disabled:opacity-40">
                {saving ? <LoaderCircle size={17} className="animate-spin" /> : <Ticket size={17} />}
                {saving ? "Création de la réservation…" : "Réserver mes billets"}
              </button>
              <p className="mt-3 flex items-center justify-center gap-1.5 text-center text-[10px] leading-4 text-muted"><ShieldCheck size={12} /> {usesMarzPay ? "Le billet QR sera émis après confirmation automatique du paiement." : "Le billet QR sera émis après vérification du paiement par l'organisateur."}</p>
            </form>
          ) : (
            <div>
              <div className="flex items-start justify-between gap-3">
                <div>
                  <p className="text-[10px] font-bold uppercase tracking-[0.18em] text-muted">Réservation enregistrée</p>
                  <h2 className="mt-1 text-2xl font-black tracking-tight">Commande {order.order.reference}</h2>
                </div>
                <span className={`shrink-0 rounded-full px-3 py-1.5 text-[10px] font-bold ${paid ? "bg-emerald-100 text-emerald-800" : order.order.payment_status === "payment_submitted" ? "bg-amber-100 text-amber-900" : order.order.payment_status === "rejected" ? "bg-red-100 text-red-800" : "bg-surface-secondary text-muted"}`}>
                  {order.order.payment_provider === "marzpay" && !paid
                    ? (marzPayStatusLabels[order.payment_attempt?.status || order.order.provider_status || ""] || "Paiement Airtel en cours")
                    : (paymentStatus[order.order.payment_status] || order.order.payment_status)}
                </span>
              </div>

              <div className="mt-5 rounded-2xl border border-border bg-background p-4">
                <div className="flex items-center justify-between gap-3 text-xs"><span className="text-muted">Catégorie</span><strong>{order.ticket_type.name} × {order.order.quantity}</strong></div>
                <div className="mt-3 flex items-center justify-between gap-3 text-xs"><span className="text-muted">Total</span><strong className="text-lg">{money(order.order.total_amount, order.order.currency)}</strong></div>
                <div className="mt-3 flex items-center justify-between gap-3 text-xs"><span className="text-muted">Acheteur</span><strong className="text-right">{order.order.buyer_name}</strong></div>
              </div>

              {!paid && (
                <>
                  {order.order.payment_provider === "marzpay" ? (
                    <div className="mt-5 rounded-2xl border border-amber-200 bg-amber-50 p-4 text-amber-950">
                      <h3 className="flex items-center gap-2 text-sm font-bold"><Wallet size={17} /> Confirme la demande Airtel Money</h3>
                      <p className="mt-2 text-xs leading-5">
                        MarzPay a envoyé une demande de paiement de <strong>{money(order.order.total_amount, order.order.currency)}</strong> au compte <strong>{payerPhone || order.order.payer_phone}</strong>. Ouvre la notification Airtel Money sur ton téléphone et valide-la.
                      </p>
                      <div className="mt-3 rounded-xl border border-amber-200 bg-white p-3">
                        <p className="text-[9px] font-bold uppercase tracking-[0.16em] text-amber-800/70">Statut du paiement</p>
                        <p className="mt-1 text-sm font-black">{marzPayStatusLabels[order.payment_attempt?.status || order.order.provider_status || ""] || "En attente de confirmation"}</p>
                        {order.payment_attempt?.provider_mode === "sandbox" && <p className="mt-1 text-xs text-amber-800">Mode test : aucun débit réel et aucun billet définitif ne sera émis.</p>}
                      </div>
                      <p className="mt-3 text-[10px] leading-4">Ne relance pas le paiement tant que la demande est en cours. Le statut se vérifie automatiquement.</p>
                      {["failed", "cancelled", "initiation_unknown"].includes(order.payment_attempt?.status || order.order.provider_status || "") && (
                        <button type="button" disabled={saving} onClick={() => void retryMarzPayPayment()} className="mt-3 inline-flex min-h-11 w-full items-center justify-center gap-2 rounded-xl bg-neutral-950 px-4 py-3 text-xs font-bold text-white disabled:opacity-40">
                          {saving ? <LoaderCircle size={15} className="animate-spin" /> : <CheckCircle2 size={15} />}
                          Réessayer le paiement
                        </button>
                      )}
                      <button type="button" disabled={saving} onClick={() => void refreshStatus()} className="mt-3 w-full rounded-xl border border-amber-300 bg-white px-4 py-3 text-xs font-bold transition hover:bg-amber-100 disabled:opacity-40">
                        {saving ? "Vérification…" : "Vérifier le statut"}
                      </button>
                    </div>
                  ) : (
                    <>
                  <div className="mt-5 rounded-2xl border border-amber-200 bg-amber-50 p-4 text-amber-950">
                    <h3 className="flex items-center gap-2 text-sm font-bold"><Wallet size={17} /> {order.order.payment_status === "payment_submitted" ? "Paiement à vérifier" : "Effectue ton transfert"}</h3>
                    <p className="mt-2 text-xs leading-5">
                      Transfère le montant exact de <strong>{money(order.order.total_amount, order.order.currency)}</strong> via {order.order.payment_method === "airtel_money" ? "Airtel Money" : "Moov Money"} vers le numéro ci-dessous.
                    </p>
                    <div className="mt-3 rounded-xl border border-amber-200 bg-white p-3">
                      <p className="text-[9px] font-bold uppercase tracking-[0.16em] text-amber-800/70">Numéro destinataire</p>
                      <p className="mt-1 text-xl font-black tracking-tight">{orderPaymentNumber || "Numéro non configuré — contacte l'organisateur."}</p>
                    </div>
                    {event.payment_instructions && <p className="mt-3 whitespace-pre-wrap text-xs leading-5">{event.payment_instructions}</p>}
                  </div>


                    </>
                  )}

                  {payerName.trim() && payerPhone.trim() && (
                    <div className="mt-4 rounded-2xl border border-border p-4">
                      <p className="text-[9px] font-bold uppercase tracking-[0.16em] text-muted">Compte payeur déclaré</p>
                      <p className="mt-2 text-sm font-bold">{payerName}</p>
                      <p className="mt-1 text-xs text-muted">{payerPhone}</p>
                    </div>
                  )}

                  {order.order.payment_provider !== "marzpay" && order.order.payment_status !== "payment_submitted" && (
                    <button type="button" disabled={saving || payerName.trim().length < 2 || !/^\+[1-9][0-9]{7,14}$/.test(payerPhone.trim())} onClick={() => void submitPayment()} className="mt-4 inline-flex min-h-12 w-full items-center justify-center gap-2 rounded-2xl bg-neutral-950 px-4 py-3 text-sm font-bold text-white transition hover:bg-neutral-800 disabled:opacity-40">
                      {saving ? <LoaderCircle size={16} className="animate-spin" /> : <CheckCircle2 size={17} />}
                      {saving ? "Transmission…" : "J'ai effectué le transfert"}
                    </button>
                  )}

                  {order.order.payment_provider !== "marzpay" && (
                  <div className="mt-4 rounded-xl bg-surface-secondary p-3 text-[10px] leading-5 text-muted">
                    <p className="flex items-center gap-2 font-bold text-foreground"><Clock3 size={13} /> {order.order.payment_status === "payment_submitted" ? "Vérification par l'organisateur" : "Après ton transfert"}</p>
                    <p className="mt-1">{order.order.payment_status === "payment_submitted" ? "Ta déclaration a été transmise. L'organisateur doit vérifier l'encaissement réel avant d'émettre les billets." : "Une fois le transfert effectué, confirme-le ci-dessus. L'organisateur vérifiera son compte avant de valider tes billets."}</p>
                  </div>
                  )}
                  {order.order.payment_provider !== "marzpay" && <button type="button" disabled={saving} onClick={() => void refreshStatus()} className="mt-3 w-full rounded-xl border border-border px-4 py-3 text-xs font-bold transition hover:bg-surface-secondary disabled:opacity-40">
                    {saving ? "Actualisation…" : "Actualiser le statut"}
                  </button>}
                </>
              )}

              {paid && (
                <div className="mt-5 rounded-2xl border border-emerald-300 bg-emerald-50 p-4 text-emerald-950">
                  <div className="flex items-center gap-2"><CheckCircle2 size={19} /><h3 className="font-bold">Paiement confirmé !</h3></div>
                  <p className="mt-2 text-xs leading-5">Tes billets électroniques sont prêts. Télécharge le PDF et présente les QR codes à l&apos;entrée.</p>
                  <a
                    href={`/api/commerce-proxy/public/commerce/orders/${encodeURIComponent(accessToken)}/tickets.pdf?inline=true`}
                    onClick={event => {
                      if (/iPhone|iPad|iPod|Android/i.test(navigator.userAgent)) {
                        event.preventDefault();
                        window.open(`/api/commerce-proxy/public/commerce/orders/${encodeURIComponent(accessToken)}/tickets.pdf?inline=true`, "_blank", "noopener,noreferrer");
                      }
                    }}
                    className="mt-4 inline-flex min-h-12 w-full items-center justify-center rounded-xl bg-emerald-800 px-4 py-3 text-sm font-bold text-white transition hover:bg-emerald-900"
                  >Ouvrir / télécharger mes billets PDF</a>
                  <a
                    href={`/api/commerce-proxy/public/commerce/orders/${encodeURIComponent(accessToken)}/receipt.pdf?inline=true`}
                    onClick={event => {
                      if (/iPhone|iPad|iPod|Android/i.test(navigator.userAgent)) {
                        event.preventDefault();
                        window.open(`/api/commerce-proxy/public/commerce/orders/${encodeURIComponent(accessToken)}/receipt.pdf?inline=true`, "_blank", "noopener,noreferrer");
                      }
                    }}
                    className="mt-2 inline-flex min-h-12 w-full items-center justify-center rounded-xl border border-emerald-300 bg-white px-4 py-3 text-sm font-bold text-emerald-900"
                  >Ouvrir / télécharger mon reçu de paiement</a>
                  <p className="mt-2 text-center text-[11px] leading-5 text-emerald-900/75">Sur téléphone, le PDF s&apos;ouvre dans un nouvel onglet. Utilise le bouton de partage pour l&apos;enregistrer dans tes fichiers.</p>
                  <div className="mt-3 space-y-2">
                    {order.tickets.map(ticket => <div key={ticket.id} className="rounded-xl border border-emerald-200 bg-white px-3 py-2.5 text-xs"><strong>{ticket.ticket_code}</strong> · {ticket.holder_name}</div>)}
                  </div>
                </div>
              )}

              <button type="button" onClick={resetOrder} className="mt-5 inline-flex w-full items-center justify-center gap-2 rounded-xl border border-border px-4 py-3 text-xs font-bold text-muted transition hover:bg-surface-secondary">
                <ArrowLeft size={14} /> Terminer / nouvelle commande
              </button>
            </div>
          )}
        </section>
      </div>
      <footer className="mx-auto mt-8 max-w-6xl text-center text-[10px] text-muted">
        Billetterie sécurisée propulsée par <strong>ORIA Commerce</strong> · Paiement vérifié par l&apos;organisateur
      </footer>
    </main>
  );
}
