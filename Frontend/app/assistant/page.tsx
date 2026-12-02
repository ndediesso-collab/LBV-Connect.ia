"use client";

import Link from "next/link";
import { useCallback, useEffect, useMemo, useState, type FormEvent } from "react";
import { Archive, BellRing, Bot, Check, Copy, ExternalLink, LoaderCircle, MessageCircle, Plus, RotateCcw, RotateCw, Save, Smartphone, Unplug } from "lucide-react";
import { createClient } from "@/lib/supabase/client";

const API_URL = (process.env.NEXT_PUBLIC_API_URL || "https://lbv-connect-api.onrender.com").replace(/\/$/, "");
type Assistant = {
  id: string;
  name: string;
  description: string;
  instructions: string;
  welcome_message: string;
  business_name: string | null;
  business_email: string | null;
  business_phone: string | null;
  whatsapp_number: string | null;
  collection_instructions: string | null;
  slug: string;
  public_url?: string | null;
  is_public: boolean;
  created_at: string;
  archived_at?: string | null;
};
type Editor = Pick<Assistant, "name" | "description" | "instructions" | "welcome_message" | "is_public"> & {
  business_name: string;
  business_email: string;
  business_phone: string;
  whatsapp_number: string;
  collection_instructions: string;
};

function decodeVapidPublicKey(value: string): ArrayBuffer {
  const normalized = value.replace(/-/g, "+").replace(/_/g, "/");
  const padded = normalized + "=".repeat((4 - normalized.length % 4) % 4);
  const raw = atob(padded);
  const bytes = new Uint8Array(raw.length);
  for (let index = 0; index < raw.length; index += 1) bytes[index] = raw.charCodeAt(index);
  return bytes.buffer;
}


type CommerceBusinessOption = { id: string; name: string; member_role?: string };
type WhatsAppSignupConfig = {
  ready: boolean;
  app_id: string;
  config_id: string;
  graph_version: string;
};
type WhatsAppConnectionStatus = {
  connected: boolean;
  status: "connected" | "pending_pin" | "disconnected";
  display_phone_number?: string | null;
  verified_name?: string | null;
  assistant_id?: string | null;
  business_id?: string | null;
  is_on_biz_app?: boolean;
  connected_at?: string | null;
  requires_pin?: boolean;
  message?: string;
};
type AssistantApi = (path: string, init?: RequestInit) => Promise<Record<string, unknown>>;

declare global {
  interface Window {
    FB?: {
      init: (options: { appId: string; cookie: boolean; xfbml: boolean; version: string }) => void;
      login: (
        callback: (response: { authResponse?: { code?: string } | null }) => void,
        options: {
          config_id: string;
          response_type: "code";
          override_default_response_type: boolean;
          extras: { version: "v5" };
        },
      ) => void;
    };
    fbAsyncInit?: () => void;
  }
}

let facebookSdkPromise: Promise<void> | null = null;

function ensureFacebookSdk(appId: string, graphVersion: string): Promise<void> {
  if (typeof window === "undefined") return Promise.reject(new Error("Connexion indisponible sur ce navigateur."));
  if (window.FB) {
    window.FB.init({ appId, cookie: true, xfbml: false, version: graphVersion });
    return Promise.resolve();
  }
  if (!facebookSdkPromise) {
    facebookSdkPromise = new Promise<void>((resolve, reject) => {
      const timeout = window.setTimeout(() => {
        facebookSdkPromise = null;
        reject(new Error("Meta ne répond pas. Recharge la page puis réessaie."));
      }, 15000);
      window.fbAsyncInit = () => {
        window.clearTimeout(timeout);
        if (!window.FB) {
          reject(new Error("Impossible de charger la connexion Meta."));
          return;
        }
        window.FB.init({ appId, cookie: true, xfbml: false, version: graphVersion });
        resolve();
      };
      let script = document.getElementById("facebook-jssdk") as HTMLScriptElement | null;
      if (!script) {
        script = document.createElement("script");
        script.id = "facebook-jssdk";
        script.async = true;
        script.defer = true;
        script.crossOrigin = "anonymous";
        script.src = "https://connect.facebook.net/en_US/sdk.js";
        script.onerror = () => {
          window.clearTimeout(timeout);
          facebookSdkPromise = null;
          reject(new Error("Impossible de charger la connexion Meta."));
        };
        document.head.appendChild(script);
      }
    });
  }
  return facebookSdkPromise.then(() => {
    if (!window.FB) throw new Error("La connexion Meta n'est pas prête.");
    window.FB.init({ appId, cookie: true, xfbml: false, version: graphVersion });
  });
}

async function launchMetaWhatsAppSignup(config: WhatsAppSignupConfig): Promise<{
  code: string;
  phone_number_id: string;
  messaging_account_id: string;
  meta_business_id: string | null;
  is_on_biz_app: boolean;
}> {
  await ensureFacebookSdk(config.app_id, config.graph_version);
  if (!window.FB) throw new Error("La connexion Meta n'est pas prête.");

  return new Promise((resolve, reject) => {
    let authorizationCode = "";
    let signup: {
      phone_number_id: string;
      messaging_account_id: string;
      meta_business_id: string | null;
      is_on_biz_app: boolean;
    } | null = null;
    let settled = false;

    const cleanup = () => {
      window.removeEventListener("message", onMessage);
      window.clearTimeout(timeout);
    };
    const fail = (message: string) => {
      if (settled) return;
      settled = true;
      cleanup();
      reject(new Error(message));
    };
    const finishIfReady = () => {
      if (settled || !authorizationCode || !signup) return;
      settled = true;
      cleanup();
      resolve({ code: authorizationCode, ...signup });
    };
    const onMessage = (event: MessageEvent) => {
      let host = "";
      try {
        host = new URL(event.origin).hostname;
      } catch {
        return;
      }
      if (host !== "facebook.com" && !host.endsWith(".facebook.com")) return;
      let parsed: unknown = event.data;
      if (typeof parsed === "string") {
        try { parsed = JSON.parse(parsed) as unknown; } catch { return; }
      }
      if (!parsed || typeof parsed !== "object") return;
      const message = parsed as Record<string, unknown>;
      if (message.type !== "WA_EMBEDDED_SIGNUP") return;
      const eventName = String(message.event || "");
      if (eventName === "CANCEL") {
        fail("Connexion WhatsApp annulée.");
        return;
      }
      if (eventName === "ERROR") {
        fail("Meta n'a pas pu terminer la connexion WhatsApp.");
        return;
      }
      if (eventName !== "FINISH" && eventName !== "FINISH_WHATSAPP_BUSINESS_APP_ONBOARDING") return;
      const data = message.data && typeof message.data === "object"
        ? message.data as Record<string, unknown>
        : {};
      const messagingIds = Array.isArray(data.messaging_account_ids)
        ? data.messaging_account_ids.map(value => String(value))
        : data.waba_id ? [String(data.waba_id)] : [];
      if (!data.phone_number_id || messagingIds.length !== 1) {
        fail("Sélectionne un seul compte WhatsApp Business et un numéro pour cette entreprise ORIA.");
        return;
      }
      const messagingId = messagingIds[0];
      signup = {
        phone_number_id: String(data.phone_number_id),
        messaging_account_id: String(messagingId),
        meta_business_id: data.business_id ? String(data.business_id) : null,
        is_on_biz_app: Boolean(data.is_on_biz_app || eventName === "FINISH_WHATSAPP_BUSINESS_APP_ONBOARDING"),
      };
      finishIfReady();
    };
    const timeout = window.setTimeout(() => fail("La connexion Meta a pris trop de temps. Recommence."), 180000);
    window.addEventListener("message", onMessage);
    window.FB?.login(
      response => {
        const code = response.authResponse?.code;
        if (!code) {
          fail("La connexion Meta n'a pas été autorisée ou a été annulée.");
          return;
        }
        authorizationCode = code;
        finishIfReady();
      },
      {
        config_id: config.config_id,
        response_type: "code",
        override_default_response_type: true,
        extras: { version: "v5" },
      },
    );
  });
}

function WhatsAppBusinessPanel({
  assistant,
  api,
}: {
  assistant: Assistant;
  api: AssistantApi;
}) {
  const [businesses, setBusinesses] = useState<CommerceBusinessOption[]>([]);
  const [businessId, setBusinessId] = useState("");
  const [config, setConfig] = useState<WhatsAppSignupConfig | null>(null);
  const [connection, setConnection] = useState<WhatsAppConnectionStatus | null>(null);
  const [pin, setPin] = useState("");
  const [loading, setLoading] = useState(true);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");
  const [notice, setNotice] = useState("");

  useEffect(() => {
    let active = true;
    Promise.all([
      api("/assistant/whatsapp/config"),
      api("/commerce/businesses"),
    ]).then(([configPayload, businessPayload]) => {
      if (!active) return;
      setConfig(configPayload as WhatsAppSignupConfig);
      const businessRows = businessPayload.businesses;
      const rows = Array.isArray(businessRows)
        ? (businessRows as (CommerceBusinessOption & { archived_at?: string | null })[])
            .filter(row => row.member_role === "owner" && !row.archived_at)
        : [];
      setBusinesses(rows);
      setBusinessId(current => current && rows.some(row => row.id === current) ? current : rows[0]?.id || "");
    }).catch(err => {
      if (active) setError(err instanceof Error ? err.message : "Impossible de préparer la connexion WhatsApp.");
    }).finally(() => {
      if (active) setLoading(false);
    });
    return () => { active = false; };
  }, [api]);

  useEffect(() => {
    if (!businessId) {
      setConnection(null);
      return;
    }
    let active = true;
    api("/assistant/whatsapp/connection?business_id=" + encodeURIComponent(businessId))
      .then(payload => {
        if (active) {
          setConnection(payload as WhatsAppConnectionStatus);
          setPin("");
        }
      })
      .catch(err => {
        if (active) setError(err instanceof Error ? err.message : "État WhatsApp indisponible.");
      });
    return () => { active = false; };
  }, [api, businessId]);

  const connect = async () => {
    if (!config?.ready) {
      setError("La connexion WhatsApp n'est pas encore activée sur ORIA.");
      return;
    }
    if (!businessId) {
      setError("Crée d'abord ton entreprise dans ORIA Commerce.");
      return;
    }
    if (!assistant.is_public) {
      setError("Publie d'abord cet assistant pour le connecter à WhatsApp.");
      return;
    }
    setBusy(true);
    setError("");
    setNotice("");
    try {
      const signup = await launchMetaWhatsAppSignup(config);
      const result = await api("/assistant/whatsapp/connect", {
        method: "POST",
        body: JSON.stringify({
          business_id: businessId,
          assistant_id: assistant.id,
          ...signup,
        }),
      }) as WhatsAppConnectionStatus;
      setConnection(result);
      setNotice(result.message || (result.connected ? "WhatsApp est connecté." : "Presque terminé."));
    } catch (err) {
      setError(err instanceof Error ? err.message : "Connexion WhatsApp impossible.");
    } finally {
      setBusy(false);
    }
  };

  const finishRegistration = async () => {
    if (!businessId || !/^[0-9]{6}$/.test(pin)) {
      setError("Entre un code de sécurité à 6 chiffres.");
      return;
    }
    setBusy(true);
    setError("");
    setNotice("");
    try {
      const result = await api("/assistant/whatsapp/complete-registration", {
        method: "POST",
        body: JSON.stringify({ business_id: businessId, pin }),
      }) as WhatsAppConnectionStatus;
      setConnection(result);
      setPin("");
      setNotice("Ton WhatsApp Business est maintenant connecté à ORIA.");
    } catch (err) {
      setError(err instanceof Error ? err.message : "Activation WhatsApp impossible.");
    } finally {
      setBusy(false);
    }
  };

  const disconnect = async () => {
    if (!businessId) return;
    setBusy(true);
    setError("");
    setNotice("");
    try {
      await api("/assistant/whatsapp/connection?business_id=" + encodeURIComponent(businessId), { method: "DELETE" });
      setConnection({ connected: false, status: "disconnected", business_id: businessId });
      setNotice("WhatsApp a été déconnecté de cette entreprise.");
    } catch (err) {
      setError(err instanceof Error ? err.message : "Déconnexion WhatsApp impossible.");
    } finally {
      setBusy(false);
    }
  };

  const connectedHere = Boolean(connection?.connected && connection.assistant_id === assistant.id);
  const connectedToAnotherAssistant = Boolean(
    connection?.connected && connection.assistant_id && connection.assistant_id !== assistant.id
  );

  return (
    <section className="rounded-2xl border border-border bg-surface-secondary p-4 sm:p-5" aria-label="Connexion WhatsApp Business">
      <div className="flex flex-wrap items-start justify-between gap-3">
        <div className="flex items-start gap-3">
          <span className="grid size-10 shrink-0 place-items-center rounded-xl bg-surface"><MessageCircle size={19} /></span>
          <div>
            <h3 className="text-sm font-semibold">WhatsApp Business</h3>
            <p className="mt-1 max-w-xl text-xs leading-5 text-muted">
              Connecte le numéro professionnel de ton entreprise. Ton assistant répondra à tes clients depuis ce numéro.
            </p>
          </div>
        </div>
        {connectedHere && <span className="rounded-full border border-emerald-200 bg-emerald-50 px-3 py-1 text-xs font-semibold text-emerald-700 dark:border-emerald-900 dark:bg-emerald-950/40 dark:text-emerald-300">Connecté</span>}
      </div>

      {loading ? (
        <div className="mt-4 flex items-center gap-2 text-xs text-muted"><LoaderCircle size={14} className="animate-spin" /> Préparation…</div>
      ) : businesses.length === 0 ? (
        <p className="mt-4 rounded-xl border border-border bg-surface p-3 text-xs leading-5 text-muted">
          Crée d'abord ton entreprise dans ORIA Commerce pour connecter son WhatsApp Business.
        </p>
      ) : (
        <>
          {businesses.length > 1 && (
            <label className="mt-4 grid gap-2 text-xs font-medium">
              Entreprise à connecter
              <select value={businessId} onChange={event => { setBusinessId(event.target.value); setConnection(null); setError(""); setNotice(""); }} className="w-full rounded-xl border border-border bg-surface px-3 py-2.5 text-sm outline-none focus:border-foreground">
                {businesses.map(business => <option key={business.id} value={business.id}>{business.name}</option>)}
              </select>
            </label>
          )}

          {!assistant.is_public && !connection?.connected && (
            <p className="mt-4 rounded-xl border border-border bg-surface p-3 text-xs leading-5 text-muted">
              Publie d'abord cet assistant pour pouvoir le connecter à WhatsApp Business.
            </p>
          )}

          {connectedHere ? (
            <div className="mt-4 flex flex-wrap items-center justify-between gap-3 rounded-xl border border-border bg-surface p-3">
              <div className="min-w-0">
                <p className="text-sm font-semibold">{connection.verified_name || assistant.business_name || assistant.name}</p>
                <p className="mt-1 text-xs text-muted">{connection.display_phone_number || "Numéro WhatsApp connecté"}</p>
                <p className="mt-1 text-[11px] text-muted">Cet assistant est associé à cette entreprise.</p>
              </div>
              <button type="button" disabled={busy} onClick={() => void disconnect()} className="inline-flex items-center gap-2 rounded-lg border border-border px-3 py-2 text-xs font-semibold transition hover:bg-surface-secondary disabled:opacity-50">
                {busy ? <LoaderCircle size={14} className="animate-spin" /> : <Unplug size={14} />} Déconnecter
              </button>
            </div>
          ) : connectedToAnotherAssistant ? (
            <p className="mt-4 rounded-xl border border-border bg-surface p-3 text-xs leading-5 text-muted">
              Ce WhatsApp Business est déjà associé à un autre assistant de cette entreprise. Déconnecte-le depuis cet assistant avant de le rattacher ici.
            </p>
          ) : connection?.status === "pending_pin" ? (
            <div className="mt-4 rounded-xl border border-border bg-surface p-3">
              <p className="text-sm font-semibold">Dernière étape de sécurité</p>
              <p className="mt-1 text-xs leading-5 text-muted">Choisis un code PIN de 6 chiffres pour la vérification en deux étapes de ton numéro WhatsApp. Garde-le en lieu sûr.</p>
              <div className="mt-3 flex flex-wrap gap-2">
                <input aria-label="Code PIN WhatsApp à 6 chiffres" inputMode="numeric" autoComplete="one-time-code" maxLength={6} value={pin} onChange={event => setPin(event.target.value.replace(/\D/g, "").slice(0, 6))} onKeyDown={event => { if (event.key === "Enter") { event.preventDefault(); void finishRegistration(); } }} placeholder="000000" className="w-36 rounded-xl border border-border bg-background px-3 py-2.5 text-center text-base tracking-[0.25em] outline-none focus:border-foreground" />
                <button type="button" disabled={busy || pin.length !== 6} onClick={() => void finishRegistration()} className="rounded-xl bg-foreground px-4 py-2.5 text-xs font-semibold text-background disabled:opacity-50">
                  {busy ? "Activation…" : "Finaliser"}
                </button>
              </div>
            </div>
          ) : (
            <div className="mt-4 flex flex-wrap items-center justify-between gap-3">
              <p className="max-w-lg text-xs leading-5 text-muted">
                {config?.ready
                  ? "La connexion sécurisée s'ouvre sur Meta. Tu sélectionnes ton compte et ton numéro, puis tu reviens automatiquement dans ORIA."
                  : "La connexion sera disponible dès que l'intégration Meta d'ORIA aura été activée."}
              </p>
              <button type="button" disabled={busy || !config?.ready || !assistant.is_public} onClick={() => void connect()} className="inline-flex items-center gap-2 rounded-xl bg-foreground px-4 py-2.5 text-xs font-semibold text-background transition hover:opacity-85 disabled:cursor-not-allowed disabled:opacity-50">
                {busy ? <LoaderCircle size={14} className="animate-spin" /> : <MessageCircle size={14} />} Connecter mon WhatsApp
              </button>
            </div>
          )}
        </>
      )}

      {error && <p role="alert" className="mt-3 rounded-lg border border-border bg-surface px-3 py-2 text-xs leading-5 text-foreground">{error}</p>}
      {notice && <p role="status" className="mt-3 rounded-lg border border-border bg-surface px-3 py-2 text-xs leading-5 text-muted">{notice}</p>}
    </section>
  );
}

const emptyEditor: Editor = {
  name: "",
  description: "",
  instructions: "Tu es un assistant utile, précis et professionnel. Tu aides les utilisateurs dans le domaine que je t'ai confié.",
  welcome_message: "Bonjour ! Comment puis-je vous aider ?",
  business_name: "",
  business_email: "",
  business_phone: "",
  whatsapp_number: "",
  collection_instructions: "",
  is_public: false,
};

export default function AssistantWorkspacePage() {
  const supabase = useMemo(() => createClient(), []);
  const [assistants, setAssistants] = useState<Assistant[]>([]);
  const [archivedAssistants, setArchivedAssistants] = useState<Assistant[]>([]);
  const [archivedLoading, setArchivedLoading] = useState(false);
  const [archiveError, setArchiveError] = useState("");
  const [showArchived, setShowArchived] = useState(false);
  const [selected, setSelected] = useState<Assistant | null>(null);
  const [editor, setEditor] = useState<Editor>(emptyEditor);
  const [creating, setCreating] = useState(false);
  const [loading, setLoading] = useState(true);
  const [saving, setSaving] = useState(false);
  const [error, setError] = useState("");
  const [notice, setNotice] = useState("");
  const [pushStatus, setPushStatus] = useState({ ready: false, push_enabled: false, device_count: 0, vapid_public_key: "" });
  const [pushBusy, setPushBusy] = useState(false);
  const [pushNotice, setPushNotice] = useState("");
  const [pushError, setPushError] = useState("");

  const api = useCallback(async (path: string, init: RequestInit = {}) => {
    const { data: { session } } = await supabase.auth.getSession();
    if (!session?.user?.id || !session.access_token) throw new Error("Session ORIA expirée. Reconnecte-toi.");
    const headers = new Headers(init.headers);
    headers.set("Content-Type", "application/json");
    headers.set("user-id", session.user.id);
    headers.set("authorization", `Bearer ${session.access_token}`);
    let response: Response;
    try {
      response = await fetch(`${API_URL}${path}`, {
        ...init,
        headers,
        cache: "no-store",
      });
    } catch {
      throw new Error(`Backend ORIA inaccessible (${API_URL}). Vérifie le déploiement Render, CORS et NEXT_PUBLIC_API_URL.`);
    }
    const payload = await response.json().catch(() => ({}));
    if (!response.ok) throw new Error(payload.detail || "Une erreur est survenue.");
    return payload;
  }, [supabase]);

  useEffect(() => {
    let active = true;
    void api("/assistant/push/status")
      .then(payload => { if (active) setPushStatus(payload); })
      .catch(err => { if (active) setPushError(err instanceof Error ? err.message : "État des notifications indisponible."); });
    return () => { active = false; };
  }, [api]);

  useEffect(() => {
    let active = true;

    void api("/assistant/assistants")
      .then(payload => {
        if (!active) return;
        const rows = Array.isArray(payload.assistants) ? payload.assistants as Assistant[] : [];
        setAssistants(rows);
        setSelected(current => current ? (rows.find(item => item.id === current.id) || null) : null);
      })
      .catch(err => {
        if (active) {
          setError(err instanceof Error ? err.message : "Impossible de charger Assistant ORIA.");
        }
      })
      .finally(() => {
        if (active) setLoading(false);
      });

    return () => {
      active = false;
    };
  }, [api]);

  const beginCreate = () => {
    setSelected(null);
    setEditor(emptyEditor);
    setCreating(true);
    setNotice("");
    setError("");
  };

  const openAssistant = (assistant: Assistant) => {
    setSelected(assistant);
    setCreating(false);
    setEditor({
      name: assistant.name,
      description: assistant.description || "",
      instructions: assistant.instructions,
      welcome_message: assistant.welcome_message,
      business_name: assistant.business_name || "",
      business_email: assistant.business_email || "",
      business_phone: assistant.business_phone || "",
      whatsapp_number: assistant.whatsapp_number || "",
      collection_instructions: assistant.collection_instructions || "",
      is_public: assistant.is_public,
    });
    setNotice("");
    setError("");
  };

  const save = async (event: FormEvent) => {
    event.preventDefault();
    setSaving(true);
    setError("");
    setNotice("");
    try {
      const payload = creating
        ? await api("/assistant/assistants", { method: "POST", body: JSON.stringify(editor) })
        : await api(`/assistant/assistants/${selected?.id}`, { method: "PATCH", body: JSON.stringify(editor) });
      const assistant = payload.assistant as Assistant;
      setSelected(assistant);
      setCreating(false);
      setEditor({
        name: assistant.name,
        description: assistant.description || "",
        instructions: assistant.instructions,
        welcome_message: assistant.welcome_message,
        business_name: assistant.business_name || "",
        business_email: assistant.business_email || "",
        business_phone: assistant.business_phone || "",
        whatsapp_number: assistant.whatsapp_number || "",
        collection_instructions: assistant.collection_instructions || "",
        is_public: assistant.is_public,
      });
      setNotice(creating ? "Assistant créé." : "Modifications enregistrées.");
      const latest = await api("/assistant/assistants");
      setAssistants(Array.isArray(latest.assistants) ? latest.assistants : []);
    } catch (err) {
      setError(err instanceof Error ? err.message : "Enregistrement impossible.");
    } finally {
      setSaving(false);
    }
  };

  const enablePhonePush = async () => {
    setPushBusy(true);
    setPushError("");
    setPushNotice("");
    try {
      if (!("serviceWorker" in navigator) || !("PushManager" in window) || !("Notification" in window)) {
        throw new Error("Les notifications Push ne sont pas prises en charge par ce navigateur.");
      }
      const isAppleMobile = /iphone|ipad|ipod/i.test(navigator.userAgent);
      const isStandalone = window.matchMedia("(display-mode: standalone)").matches
        || Boolean((navigator as Navigator & { standalone?: boolean }).standalone);
      if (isAppleMobile && !isStandalone) {
        throw new Error("Sur iPhone, ajoute d'abord ORIA à l'écran d'accueil depuis Safari, ouvre l'application ORIA installée, puis active les notifications ici.");
      }
      if (!pushStatus.ready || !pushStatus.vapid_public_key) {
        throw new Error("Le serveur Push n'est pas encore prêt. Vérifie les variables VAPID et les deux flags Push sur Render.");
      }
      const permission = await Notification.requestPermission();
      if (permission !== "granted") throw new Error("Autorise les notifications ORIA dans les réglages de ton téléphone ou de ton navigateur.");

      const registration = await navigator.serviceWorker.register("/oria-assistant-push-sw.js", { scope: "/" });
      await navigator.serviceWorker.ready;
      const existing = await registration.pushManager.getSubscription();
      const subscription = existing || await registration.pushManager.subscribe({
        userVisibleOnly: true,
        applicationServerKey: decodeVapidPublicKey(pushStatus.vapid_public_key),
      });
      await api("/assistant/push/subscriptions", {
        method: "POST",
        body: JSON.stringify(subscription.toJSON()),
      });
      const refreshed = await api("/assistant/push/status");
      setPushStatus(refreshed);
      const test = await api("/assistant/push/test", { method: "POST" });
      setPushNotice(`Appareil enregistré. Le service Push a accepté l'envoi du test (${test.sent} appareil${test.sent > 1 ? "s" : ""}). Vérifie ton écran.`);
    } catch (err) {
      setPushError(err instanceof Error ? err.message : "Impossible d'activer les notifications sur cet appareil.");
    } finally {
      setPushBusy(false);
    }
  };

  const sendPhonePushTest = async () => {
    setPushBusy(true);
    setPushError("");
    setPushNotice("");
    try {
      const result = await api("/assistant/push/test", { method: "POST" });
      setPushNotice(`Le service Push a accepté le test pour ${result.sent} appareil${result.sent > 1 ? "s" : ""}. Vérifie ton écran.`);
    } catch (err) {
      setPushError(err instanceof Error ? err.message : "Envoi de test impossible.");
    } finally {
      setPushBusy(false);
    }
  };

  const getPublicUrl = (assistant: Assistant) =>
    assistant.public_url || `https://www.myoriaai.com/a/${encodeURIComponent(assistant.slug)}`;

  const loadArchivedAssistants = async () => {
    setArchivedLoading(true);
    setArchiveError("");
    try {
      const payload = await api("/assistant/assistants/archived");
      setArchivedAssistants(Array.isArray(payload.assistants) ? payload.assistants as Assistant[] : []);
    } catch (err) {
      setArchiveError(err instanceof Error ? err.message : "Impossible de charger les assistants archivés.");
    } finally {
      setArchivedLoading(false);
    }
  };

  const toggleArchived = () => {
    const next = !showArchived;
    setShowArchived(next);
    if (next) void loadArchivedAssistants();
  };

  const restoreArchivedAssistant = async (assistant: Assistant) => {
    const confirmed = window.confirm(
      `Restaurer « ${assistant.name} » ?${assistant.is_public ? " Son lien public redeviendra accessible." : ""}`
    );
    if (!confirmed) return;

    setSaving(true);
    setArchiveError("");
    setError("");
    setNotice("");
    try {
      const payload = await api(`/assistant/assistants/${assistant.id}/restore`, { method: "POST" });
      const restored = payload.assistant as Assistant;
      setArchivedAssistants(current => current.filter(item => item.id !== restored.id));
      setAssistants(current => [restored, ...current.filter(item => item.id !== restored.id)]);
      openAssistant(restored);
      setNotice("Assistant restauré. Son identifiant, son lien et son historique ont été conservés.");
    } catch (err) {
      setArchiveError(err instanceof Error ? err.message : "Impossible de restaurer cet assistant.");
    } finally {
      setSaving(false);
    }
  };

  const copyPublicLink = async (assistant: Assistant) => {
    const url = getPublicUrl(assistant);
    try {
      await navigator.clipboard.writeText(url);
      setNotice("Lien public copié.");
      setError("");
    } catch {
      setNotice(url);
    }
  };

  const regeneratePublicLink = async () => {
    if (!selected) return;
    const confirmed = window.confirm(
      "Créer un nouveau lien public ? L'ancien lien cessera immédiatement de fonctionner pour tous les visiteurs."
    );
    if (!confirmed) return;
    setSaving(true);
    setError("");
    setNotice("");
    try {
      const payload = await api(`/assistant/assistants/${selected.id}/regenerate-link`, { method: "POST" });
      const updated = payload.assistant as Assistant;
      setSelected(updated);
      setAssistants(current => current.map(item => item.id === updated.id ? updated : item));
      setNotice("Nouveau lien généré et enregistré. L'ancien lien est désormais invalide.");
    } catch (err) {
      setError(err instanceof Error ? err.message : "Impossible de renouveler le lien public.");
    } finally {
      setSaving(false);
    }
  };

  const archiveSelected = async () => {
    if (!selected) return;
    const assistant = selected;
    const confirmed = window.confirm(
      `Archiver « ${assistant.name} » ?\n\nIl ne sera plus accessible via son lien public, mais ses conversations et ses données seront conservées. Tu pourras le restaurer depuis les archives.`
    );
    if (!confirmed) return;

    setSaving(true);
    setError("");
    setNotice("");
    try {
      await api(`/assistant/assistants/${assistant.id}/archive`, { method: "POST" });
      setSelected(null);
      setCreating(false);
      setAssistants(current => current.filter(item => item.id !== assistant.id));
      setNotice("Assistant archivé. Ses conversations et ses données sont conservées.");
      setShowArchived(true);
      await loadArchivedAssistants();
    } catch (err) {
      setError(err instanceof Error ? err.message : "Archivage impossible.");
    } finally {
      setSaving(false);
    }
  };

  return (
    <main className="min-h-screen bg-background text-foreground">
      <header className="sticky top-0 z-20 border-b border-border bg-background/90 backdrop-blur-xl">
        <div className="mx-auto flex max-w-7xl items-center justify-between px-4 py-3 sm:px-6">
          <Link href="/chat" className="flex items-center gap-3 font-semibold tracking-tight">
            <span className="grid size-9 place-items-center rounded-xl bg-foreground text-background"><Bot size={20} /></span>
            <span>ORIA <span className="font-normal text-muted">/ Assistant</span></span>
          </Link>
          <div className="flex items-center gap-2">
            <Link href="/assistant/bilan-commercial" className="rounded-full border border-border px-4 py-2 text-sm font-semibold transition hover:bg-surface-secondary">Bilan commercial</Link>
            <Link href="/commerce" className="rounded-full border border-border px-4 py-2 text-sm font-semibold transition hover:bg-surface-secondary">ORIA Commerce</Link>
            <Link href="/assistant/demandes" className="rounded-full border border-border px-4 py-2 text-sm font-semibold transition hover:bg-surface-secondary">Demandes reçues</Link>
            <Link href="/chat" className="rounded-full border border-border px-4 py-2 text-sm font-medium transition hover:bg-surface-secondary">Retour au Chat</Link>
          </div>
        </div>
      </header>

      <div className="mx-auto grid max-w-7xl gap-6 px-4 py-7 sm:px-6 lg:grid-cols-[320px_minmax(0,1fr)] lg:py-10">
        <aside className="space-y-4">
          <div>
            <p className="text-xs font-semibold uppercase tracking-[0.18em] text-muted">Espace de création</p>
            <h1 className="mt-2 text-2xl font-semibold tracking-tight">Mes assistants</h1>
            <p className="mt-2 text-sm leading-6 text-muted">Crée un assistant spécialisé, définis son comportement et partage-le avec un lien public.</p>
          </div>
          <section className="rounded-2xl border border-border bg-surface p-4" aria-label="Notifications Push ORIA Assistant">
            <div className="flex items-center gap-2">
              <span className="grid size-9 place-items-center rounded-xl bg-surface-secondary"><BellRing size={18} /></span>
              <div className="min-w-0">
                <h2 className="text-sm font-semibold">Notifications sur ton téléphone</h2>
                <p className="text-[11px] text-muted">Alertes pour les nouvelles demandes clients</p>
              </div>
            </div>
            <p className="mt-3 text-xs leading-5 text-muted">
              {pushStatus.push_enabled && pushStatus.device_count > 0
                ? `${pushStatus.device_count} appareil(s) enregistré(s) pour ce compte.`
                : "Enregistre cet appareil pour recevoir les alertes ORIA, même lorsque le site n'est pas ouvert."}
            </p>
            {!pushStatus.ready && <p className="mt-2 text-xs leading-5 text-amber-700">Le service Push du serveur doit être activé pour terminer l'inscription.</p>}
            {pushError && <p role="alert" className="mt-2 text-xs leading-5 text-red-600">{pushError}</p>}
            {pushNotice && <p role="status" className="mt-2 text-xs leading-5 text-emerald-700">{pushNotice}</p>}
            <div className="mt-3 flex flex-wrap gap-2">
              <button type="button" onClick={() => void enablePhonePush()} disabled={pushBusy || !pushStatus.ready} className="inline-flex items-center justify-center gap-2 rounded-xl bg-foreground px-3 py-2.5 text-xs font-semibold text-background disabled:cursor-not-allowed disabled:opacity-50">
                {pushBusy ? <LoaderCircle size={14} className="animate-spin" /> : <Smartphone size={14} />}
                Activer sur cet appareil
              </button>
              {pushStatus.push_enabled && pushStatus.device_count > 0 && <button type="button" onClick={() => void sendPhonePushTest()} disabled={pushBusy || !pushStatus.ready} className="rounded-xl border border-border px-3 py-2.5 text-xs font-semibold disabled:opacity-50">Tester la notification</button>}
            </div>
          </section>
          <button onClick={beginCreate} className="flex w-full items-center justify-center gap-2 rounded-xl bg-foreground px-4 py-3 text-sm font-semibold text-background transition hover:opacity-85">
            <Plus size={17} /> Créer un assistant
          </button>
          <div className="overflow-hidden rounded-2xl border border-border">
            {loading ? <div className="flex items-center gap-2 p-4 text-sm text-muted"><LoaderCircle size={16} className="animate-spin" /> Chargement…</div> : assistants.length === 0 ? (
              <p className="p-4 text-sm leading-6 text-muted">Tu n&apos;as pas encore créé d&apos;assistant.</p>
            ) : assistants.map(assistant => (
              <button key={assistant.id} onClick={() => openAssistant(assistant)} className={`block w-full border-b border-border p-4 text-left last:border-b-0 hover:bg-surface-secondary ${selected?.id === assistant.id ? "bg-surface-secondary" : "bg-surface"}`}>
                <span className="flex items-center justify-between gap-2">
                  <span className="truncate text-sm font-semibold">{assistant.name}</span>
                  <span className={`size-2 shrink-0 rounded-full ${assistant.is_public ? "bg-foreground" : "bg-border-strong"}`} />
                </span>
                <span className="mt-1 block truncate text-xs text-muted">{assistant.description || "Sans description"}</span>
                <span className="mt-2 block text-[11px] text-muted">{assistant.is_public ? "Publié" : "Privé"}</span>
              </button>
            ))}
          </div>
          <section className="overflow-hidden rounded-2xl border border-border bg-surface" aria-label="Assistants archivés">
            <button
              type="button"
              onClick={toggleArchived}
              aria-expanded={showArchived}
              className="flex w-full items-center justify-between gap-3 px-4 py-3 text-left transition hover:bg-surface-secondary"
            >
              <span className="flex min-w-0 items-center gap-2">
                <Archive size={16} className="shrink-0 text-muted" />
                <span className="text-sm font-semibold">Archives</span>
                <span className="rounded-full bg-surface-secondary px-2 py-0.5 text-[11px] text-muted">{archivedAssistants.length}</span>
              </span>
              <span className="text-xs font-medium text-muted">{showArchived ? "Masquer" : "Afficher"}</span>
            </button>
            {showArchived && (
              <div className="border-t border-border">
                {archiveError && <p role="alert" className="px-4 py-3 text-xs leading-5 text-red-600">{archiveError}</p>}
                {archivedLoading ? (
                  <div className="flex items-center gap-2 px-4 py-4 text-sm text-muted"><LoaderCircle size={15} className="animate-spin" /> Chargement des archives…</div>
                ) : archivedAssistants.length === 0 ? (
                  <p className="px-4 py-4 text-xs leading-5 text-muted">Aucun assistant archivé pour le moment.</p>
                ) : archivedAssistants.map(assistant => (
                  <div key={assistant.id} className="flex items-center justify-between gap-3 border-b border-border p-4 last:border-b-0">
                    <div className="min-w-0">
                      <p className="truncate text-sm font-semibold">{assistant.name}</p>
                      <p className="mt-1 truncate text-xs text-muted">{assistant.description || "Sans description"}</p>
                      <p className="mt-2 text-[11px] leading-4 text-muted">
                        {assistant.archived_at ? `Archivé le ${new Date(assistant.archived_at).toLocaleDateString("fr-FR")}` : "Assistant archivé"}
                        {assistant.is_public ? " · Lien public suspendu" : " · Assistant privé"}
                      </p>
                    </div>
                    <button
                      type="button"
                      disabled={saving || archivedLoading}
                      onClick={() => void restoreArchivedAssistant(assistant)}
                      className="inline-flex shrink-0 items-center gap-1.5 rounded-lg border border-border px-3 py-2 text-xs font-semibold transition hover:bg-surface-secondary disabled:cursor-not-allowed disabled:opacity-50"
                    >
                      <RotateCcw size={13} /> Restaurer
                    </button>
                  </div>
                ))}
              </div>
            )}
          </section>
          <div className="rounded-2xl border border-border bg-surface-secondary p-4 text-xs leading-5 text-muted">
            <strong className="text-foreground">Facturation des conversations</strong>
            <p className="mt-1">Les réponses envoyées par les visiteurs sont déduites des crédits du propriétaire. Un pack Pro ou Business actif est requis.</p>
          </div>
        </aside>

        <section className="min-w-0">
          {!creating && !selected && (error || notice) && (
            <div className="mb-4 rounded-xl border border-border bg-surface-secondary px-4 py-3 text-sm">
              {error ? <p role="alert">{error}</p> : <p role="status">{notice}</p>}
            </div>
          )}
          {!creating && !selected ? (
            <div className="flex min-h-[480px] flex-col items-center justify-center rounded-3xl border border-dashed border-border p-8 text-center">
              <span className="grid size-16 place-items-center rounded-2xl bg-surface-secondary"><Bot size={30} /></span>
              <h2 className="mt-5 text-xl font-semibold">Un assistant à ton image</h2>
              <p className="mt-2 max-w-md text-sm leading-6 text-muted">Configure des instructions dédiées, teste ton assistant et partage son accès public quand tu es prêt.</p>
              <button onClick={beginCreate} className="mt-6 rounded-xl bg-foreground px-5 py-3 text-sm font-semibold text-background">Créer mon premier assistant</button>
            </div>
          ) : (
            <form onSubmit={save} className="rounded-3xl border border-border bg-surface p-5 shadow-sm sm:p-8">
              <div className="flex flex-wrap items-start justify-between gap-3">
                <div>
                  <p className="text-xs font-semibold uppercase tracking-[0.18em] text-muted">{creating ? "Nouvelle configuration" : "Configuration"}</p>
                  <h2 className="mt-2 text-xl font-semibold">{creating ? "Créer un assistant" : selected?.name}</h2>
                </div>
                {selected && <span className="rounded-full border border-border px-3 py-1.5 text-xs text-muted">{selected.is_public ? "Public" : "Privé"}</span>}
              </div>

              {selected && !creating && (
                <div className="mt-6">
                  <WhatsAppBusinessPanel assistant={selected} api={api} />
                </div>
              )}

              <div className="mt-7 grid gap-5">
                <label className="grid gap-2 text-sm font-medium">Nom public de la boutique ou du service
                  <input required minLength={2} maxLength={80} value={editor.name} onChange={e => setEditor(v => ({ ...v, name: e.target.value }))} placeholder="Ex. Gabon Drive Location" className="w-full rounded-xl border border-border bg-background px-4 py-3 font-normal outline-none focus:border-foreground" />
                  <span className="text-xs font-normal leading-5 text-muted">Indique le nom de ton entreprise, boutique, marque, association ou service. C’est le nom que les visiteurs verront lorsqu’ils discuteront avec l’assistant.</span>
                </label>
                <label className="grid gap-2 text-sm font-medium">Description affichée aux visiteurs
                  <textarea rows={2} maxLength={300} value={editor.description} onChange={e => setEditor(v => ({ ...v, description: e.target.value }))} placeholder="Ex. Nous proposons la location de véhicules à Libreville et dans ses environs." className="w-full resize-y rounded-xl border border-border bg-background px-4 py-3 font-normal outline-none focus:border-foreground" />
                  <span className="text-xs font-normal leading-5 text-muted">Présente brièvement ton activité et ce que les visiteurs peuvent demander. Cette description apparaît sur la page publique de ton assistant ; elle doit être compréhensible dès la première lecture.</span>
                </label>
                <label className="grid gap-2 text-sm font-medium">Instructions et rôle
                  <textarea required minLength={10} maxLength={12000} rows={11} value={editor.instructions} onChange={e => setEditor(v => ({ ...v, instructions: e.target.value }))} placeholder="Décris ton activité, tes produits ou services, tes tarifs, horaires, zones desservies, conditions, étapes de réservation ou d'achat, questions fréquentes et règles à respecter…" className="w-full resize-y rounded-xl border border-border bg-background px-4 py-3 font-normal leading-6 outline-none focus:border-foreground" />
                  <span className="text-xs font-normal leading-5 text-muted">C’est ici que tu transmets à l’IA les informations qui lui permettront de comprendre ton activité : ce que tu proposes, à qui, à quels tarifs, comment cela fonctionne, tes horaires, tes conditions et les réponses aux questions fréquentes. Plus les informations sont précises, concrètes et à jour, plus l’assistant pourra répondre de façon pertinente aux clients, sans devoir deviner. Tu peux aussi préciser le ton à adopter et les sujets sur lesquels il doit demander une confirmation ou rester prudent.</span>
                </label>
                <div className="rounded-2xl border border-border p-4 sm:p-5">
                  <div>
                    <h3 className="text-sm font-semibold">Coordonnées officielles de l&apos;entreprise</h3>
                    <p className="mt-1 text-xs leading-5 text-muted">Ces coordonnées peuvent être communiquées aux visiteurs. Elles sont propres à cet assistant.</p>
                  </div>
                  <div className="mt-4 grid gap-4 sm:grid-cols-2">
                    <label className="grid gap-2 text-sm font-medium sm:col-span-2">Nom de l'entreprise
                      <input type="text" maxLength={120} value={editor.business_name} onChange={e => setEditor(v => ({ ...v, business_name: e.target.value }))} placeholder="Ex. Société Exemple" className="w-full rounded-xl border border-border bg-background px-4 py-3 font-normal outline-none focus:border-foreground" />
                      <span className="text-xs font-normal leading-5 text-muted">Renseigne le nom officiel ou commercial de l’organisation. Il permet d’identifier clairement l’entreprise dans les informations communiquées et le suivi interne.</span>
                    </label>
                    <label className="grid gap-2 text-sm font-medium">E-mail professionnel
                      <input type="email" maxLength={254} value={editor.business_email} onChange={e => setEditor(v => ({ ...v, business_email: e.target.value }))} placeholder="contact@entreprise.com" className="w-full rounded-xl border border-border bg-background px-4 py-3 font-normal outline-none focus:border-foreground" />
                      <span className="text-xs font-normal leading-5 text-muted">Adresse à laquelle ORIA peut transmettre les nouvelles demandes et que l’assistant peut communiquer aux visiteurs.</span>
                    </label>
                    <label className="grid gap-2 text-sm font-medium">Téléphone de l&apos;entreprise
                      <input type="tel" maxLength={40} value={editor.business_phone} onChange={e => setEditor(v => ({ ...v, business_phone: e.target.value }))} placeholder="+241 01 23 45 67" className="w-full rounded-xl border border-border bg-background px-4 py-3 font-normal outline-none focus:border-foreground" />
                      <span className="text-xs font-normal leading-5 text-muted">Numéro professionnel que les clients peuvent utiliser pour joindre directement ton équipe. Ajoute l’indicatif pays.</span>
                    </label>
                    <label className="grid gap-2 text-sm font-medium sm:col-span-2">WhatsApp (facultatif)
                      <input type="tel" maxLength={40} value={editor.whatsapp_number} onChange={e => setEditor(v => ({ ...v, whatsapp_number: e.target.value }))} placeholder="+241 06 12 34 56" className="w-full rounded-xl border border-border bg-background px-4 py-3 font-normal outline-none focus:border-foreground" />
                      <span className="text-xs font-normal leading-5 text-muted">Ajoute le numéro WhatsApp de l’activité si tu souhaites proposer ce canal de contact. Utilise un numéro avec son indicatif pays.</span>
                    </label>
                  </div>
                </div>
                <label className="grid gap-2 text-sm font-medium">Consignes de collecte des demandes
                  <textarea rows={7} maxLength={8000} value={editor.collection_instructions} onChange={e => setEditor(v => ({ ...v, collection_instructions: e.target.value }))} placeholder="Exemple : Pour une demande de carte bancaire, demande le type de carte, puis les renseignements utiles prévus par l’entreprise. Termine par le nom et le numéro de téléphone. Ne demande aucun document ni code secret." className="w-full resize-y rounded-xl border border-border bg-background px-4 py-3 font-normal leading-6 outline-none focus:border-foreground" />
                  <span className="text-xs font-normal leading-5 text-muted">Explique dans quels cas l’assistant doit transmettre une demande à ton équipe et quelles informations il doit recueillir avant de l’envoyer. Par exemple : date souhaitée, produit ou service recherché, quantité, budget ou lieu. ORIA demandera aussi le nom et le téléphone du client. Ne demande jamais de mot de passe, code secret, numéro de carte ou autre donnée bancaire sensible.</span>
                </label>
                <label className="grid gap-2 text-sm font-medium">Message d&apos;accueil
                  <textarea rows={2} maxLength={500} value={editor.welcome_message} onChange={e => setEditor(v => ({ ...v, welcome_message: e.target.value }))} placeholder="Ex. Bonjour et bienvenue ! Que puis-je faire pour vous aujourd’hui ?" className="w-full resize-y rounded-xl border border-border bg-background px-4 py-3 font-normal outline-none focus:border-foreground" />
                  <span className="text-xs font-normal leading-5 text-muted">C’est le premier message que les visiteurs verront en ouvrant l’assistant. Accueille-les simplement et indique comment il peut les aider.</span>
                </label>
                <label className="flex cursor-pointer items-start gap-3 rounded-2xl border border-border p-4">
                  <input type="checkbox" checked={editor.is_public} onChange={e => setEditor(v => ({ ...v, is_public: e.target.checked }))} className="mt-1 size-4 accent-current" />
                  <span><span className="block text-sm font-semibold">Rendre cet assistant public</span><span className="mt-1 block text-xs leading-5 text-muted">Active cette option pour permettre à toute personne disposant du lien de discuter avec l’assistant. Les réponses consomment les crédits de ton portefeuille ORIA. Si l’assistant reste privé, les visiteurs ne pourront pas utiliser son lien public.</span></span>
                </label>
              </div>

              {error && <p role="alert" className="mt-5 rounded-xl border border-border-strong bg-surface-secondary px-4 py-3 text-sm text-foreground">{error}</p>}
              {notice && <p role="status" className="mt-5 rounded-xl border border-border bg-surface-secondary px-4 py-3 text-sm">{notice}</p>}

              <div className="mt-7 flex flex-wrap items-center gap-3">
                <button disabled={saving} type="submit" className="inline-flex items-center gap-2 rounded-xl bg-foreground px-5 py-3 text-sm font-semibold text-background disabled:opacity-50"><Save size={16} />{saving ? "Enregistrement…" : creating ? "Créer l'assistant" : "Enregistrer"}</button>
                {selected && <button type="button" disabled={saving} onClick={() => void archiveSelected()} className="ml-auto inline-flex items-center gap-2 rounded-xl px-3 py-3 text-sm text-muted hover:bg-surface-secondary hover:text-foreground disabled:opacity-50"><Archive size={16} /> Archiver</button>}
              </div>
              {selected && selected.is_public && (
                <div className="mt-6 rounded-2xl border border-violet-200 bg-gradient-to-br from-violet-50 via-white to-sky-50 p-4 dark:border-violet-900/60 dark:from-violet-950/30 dark:via-surface dark:to-sky-950/20 sm:p-5">
                  <div className="flex flex-wrap items-center justify-between gap-2">
                    <div>
                      <p className="text-sm font-semibold">Lien public de votre assistant</p>
                      <p className="mt-1 text-xs text-muted">Enregistré dans Supabase · Identifiant unique et durable</p>
                    </div>
                    <span className="rounded-full border border-emerald-200 bg-emerald-50 px-2.5 py-1 text-[11px] font-semibold text-emerald-700 dark:border-emerald-900 dark:bg-emerald-950/50 dark:text-emerald-300">En ligne</span>
                  </div>
                  <div className="mt-3 flex flex-col gap-2 sm:flex-row">
                    <input readOnly value={getPublicUrl(selected)} aria-label="Lien public de l'assistant" className="min-w-0 flex-1 rounded-xl border border-violet-200 bg-white/90 px-3 py-3 text-xs text-slate-700 outline-none dark:border-border dark:bg-background dark:text-foreground" />
                    <button type="button" onClick={() => void copyPublicLink(selected)} className="inline-flex shrink-0 items-center justify-center gap-2 rounded-xl bg-violet-700 px-4 py-3 text-sm font-semibold text-white transition hover:bg-violet-800"><Copy size={15}/> Copier</button>
                    <Link href={getPublicUrl(selected)} target="_blank" rel="noopener noreferrer" className="inline-flex shrink-0 items-center justify-center gap-2 rounded-xl border border-violet-200 bg-white/70 px-4 py-3 text-sm font-semibold text-violet-800 transition hover:bg-white dark:border-border dark:bg-surface dark:text-foreground"><ExternalLink size={15}/> Ouvrir</Link>
                  </div>
                  <div className="mt-3 flex flex-wrap items-center justify-between gap-3">
                    <p className="max-w-2xl text-xs leading-5 text-muted">Le lien reste identique même après modification du nom ou des instructions. Le renouveler invalide immédiatement l&apos;ancien lien.</p>
                    <button type="button" disabled={saving} onClick={() => void regeneratePublicLink()} className="inline-flex items-center gap-2 rounded-xl border border-violet-200 bg-white/70 px-3 py-2.5 text-xs font-semibold text-violet-800 transition hover:bg-white disabled:opacity-50 dark:border-border dark:bg-surface dark:text-foreground"><RotateCw size={14}/> Changer le lien</button>
                  </div>
                </div>
              )}
            </form>
          )}
          <p className="mt-5 flex items-center gap-2 text-xs leading-5 text-muted"><Check size={14} /> Le modèle et le fournisseur sont sélectionnés automatiquement par ORIA. Aucun choix de modèle n&apos;est exposé aux visiteurs.</p>
        </section>
      </div>
    </main>
  );
}

// ORIA_ASSISTANT_CHANTIER3: company name field
