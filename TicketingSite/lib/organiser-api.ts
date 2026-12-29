import { API_URL } from "@/lib/api";
import { createClient } from "@/lib/supabase";

export async function organiserApi<T>(path: string, init: RequestInit = {}): Promise<T> {
  const supabase = createClient();
  const { data: { session } } = await supabase.auth.getSession();

  if (!session?.access_token) {
    throw new Error("Votre session a expiré. Reconnectez-vous.");
  }

  const headers = new Headers(init.headers);
  headers.set("Content-Type", "application/json");
  headers.set("Authorization", "Bearer " + session.access_token);

  let response: Response;
  try {
    response = await fetch(API_URL + path, {
      ...init,
      headers,
      cache: "no-store"
    });
  } catch (error) {
    console.error("[ORIA TICKET] Échec réseau de l'espace organisateur.", {
      endpoint: path,
      apiUrl: API_URL,
      origin: typeof window !== "undefined" ? window.location.origin : "server",
      error
    });
    throw new Error(
      "Le backend Oria Commerce n'a pas répondu. Le service Render doit être disponible et autoriser https://oria-ticket.vercel.app dans CORS."
    );
  }
  const payload = await response.json().catch(() => ({}));

  if (!response.ok) {
    throw new Error(
      typeof payload.detail === "string"
        ? payload.detail
        : "Une erreur est survenue. Réessayez."
    );
  }

  return payload as T;
}

export type EventBannerResult = {
  success: boolean;
  banner_storage_path: string;
  banner_url: string;
};

async function eventBannerRequest(
  eventId: string,
  method: "PUT" | "DELETE",
  file?: File
): Promise<EventBannerResult> {
  const supabase = createClient();
  const { data: { session } } = await supabase.auth.getSession();
  if (!session?.access_token) {
    throw new Error("Votre session a expiré. Reconnectez-vous.");
  }
  const headers = new Headers({ Authorization: "Bearer " + session.access_token });
  if (file) headers.set("Content-Type", file.type);

  let response: Response;
  try {
    response = await fetch(API_URL + "/commerce/events/" + encodeURIComponent(eventId) + "/banner", {
      method,
      headers,
      body: file || undefined,
      cache: "no-store"
    });
  } catch {
    throw new Error("Le service de billetterie ne répond pas. Vérifiez votre connexion puis réessayez.");
  }

  const payload = await response.json().catch(() => ({}));
  if (!response.ok) {
    throw new Error(typeof payload.detail === "string" ? payload.detail : "Impossible de modifier la bannière de cet événement.");
  }
  return payload as EventBannerResult;
}

export function uploadOrganiserEventBanner(eventId: string, file: File) {
  return eventBannerRequest(eventId, "PUT", file);
}

export function deleteOrganiserEventBanner(eventId: string) {
  return eventBannerRequest(eventId, "DELETE");
}
