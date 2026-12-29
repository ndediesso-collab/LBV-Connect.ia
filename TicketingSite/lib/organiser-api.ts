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

  const response = await fetch(API_URL + path, {
    ...init,
    headers,
    cache: "no-store"
  });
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