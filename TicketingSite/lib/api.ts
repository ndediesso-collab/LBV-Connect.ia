export const API_URL = (
  process.env.NEXT_PUBLIC_API_URL || "https://lbv-connect-api.onrender.com"
).replace(/\/$/, "");

export type TicketType = {
  id: string;
  name: string;
  description: string | null;
  unit_price: number;
  quantity_total: number;
  available: number;
};

export type EventSummary = {
  id: string;
  slug: string;
  title: string;
  description: string | null;
  venue: string;
  starts_at: string;
  ends_at: string | null;
  timezone: string;
  currency: string;
  banner_url: string | null;
};

export type PublicEvent = EventSummary & {
  sales_open_at: string | null;
  sales_close_at: string | null;
  airtel_money_number: string | null;
  moov_money_number: string | null;
  payment_instructions: string | null;
  payment_mode?: "manual_transfer" | "ussd_push";
  payment_provider?: "manual_mobile_money" | "marzpay" | "monerails";
  payment_provider?: "manual_mobile_money" | "marzpay" | "monerails";
  payment_methods?: Array<"airtel_money" | "moov_money">;
  ticket_types: TicketType[];
};

export async function publicApi<T>(path: string, init: RequestInit = {}): Promise<T> {
  const headers = new Headers(init.headers);
  headers.set("Content-Type", "application/json");

  let response: Response;
  try {
    response = await fetch(API_URL + path, {
      ...init,
      headers,
      cache: "no-store"
    });
  } catch (error) {
    console.error("[ORIA TICKET] Échec réseau vers le backend public.", { path, error });
    throw new Error("Le backend Oria Commerce est injoignable depuis le serveur ORIA TICKET.");
  }

  const payload = await response.json().catch(() => ({}));
  if (!response.ok) {
    console.error("[ORIA TICKET] Réponse API en erreur.", { path, status: response.status, payload });
    const detail = typeof payload.detail === "string"
      ? payload.detail
      : "Une erreur est survenue. Réessaie dans un instant.";
    throw new Error(detail);
  }
  return payload as T;
}

export function formatDate(value: string, withTime = true) {
  const date = new Date(value);
  if (Number.isNaN(date.getTime())) return value;
  return new Intl.DateTimeFormat("fr-GA", {
    timeZone: "Africa/Libreville",
    weekday: "long",
    day: "2-digit",
    month: "long",
    year: "numeric",
    ...(withTime ? { hour: "2-digit", minute: "2-digit" } : {})
  }).format(date);
}

export function formatMoney(value: number, currency: string) {
  const amount = new Intl.NumberFormat("fr-GA").format(value);
  return currency === "XAF" ? amount + " FCFA" : amount + " " + currency;
}