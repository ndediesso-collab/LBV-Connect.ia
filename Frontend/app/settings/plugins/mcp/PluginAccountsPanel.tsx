"use client";

import { useCallback, useEffect, useMemo, useState } from "react";
import {
  Check,
  Cloud,
  Database,
  ExternalLink,
  GitBranch,
  Loader2,
  Mail,
  RefreshCw,
  ShieldCheck,
  Unplug,
  X,
} from "lucide-react";

import { createClient } from "@/lib/supabase/client";

type Provider = "google" | "github" | "supabase" | "render";
type Connection = {
  provider: Provider;
  account_label: string;
  status: "connected" | "error" | "reauth_required";
  scopes: string[];
  last_checked_at: string | null;
  created_at: string | null;
  metadata?: Record<string, unknown>;
};
type ApiResponse<T> = T & { success: boolean };

const API_URL =
  process.env.NEXT_PUBLIC_API_URL?.replace(/\/$/, "") ||
  "https://lbv-connect-api.onrender.com";
const GMAIL_SEND_SCOPE = "https://www.googleapis.com/auth/gmail.send";
const GOOGLE_WORKSPACE_READ_SCOPES = [
  "https://www.googleapis.com/auth/drive.readonly",
  "https://www.googleapis.com/auth/documents.readonly",
  "https://www.googleapis.com/auth/spreadsheets.readonly",
  "https://www.googleapis.com/auth/presentations.readonly",
  "https://www.googleapis.com/auth/calendar.calendarlist.readonly",
  "https://www.googleapis.com/auth/calendar.events.freebusy",
  "https://www.googleapis.com/auth/calendar.events.readonly",
  "https://www.googleapis.com/auth/chat.spaces.readonly",
  "https://www.googleapis.com/auth/chat.memberships.readonly",
  "https://www.googleapis.com/auth/chat.messages.readonly",
  "https://www.googleapis.com/auth/tasks.readonly",
  "https://www.googleapis.com/auth/contacts.readonly",
  "https://www.googleapis.com/auth/userinfo.profile",
] as const;
const GITHUB_WRITE_SCOPE = "public_repo";
const SUPABASE_DATABASE_WRITE_SCOPE = "database:write";

const PROVIDERS: Array<{
  id: Provider;
  title: string;
  subtitle: string;
  description: string;
}> = [
  {
    id: "google",
    title: "Google Workspace",
    subtitle: "Gmail · Drive · Docs · Sheets · Slides · Calendar · Chat · Tasks · Contacts",
    description:
      "Un seul compte Google pour les connecteurs Workspace. ORIA demande des accès de lecture seule ; l'envoi Gmail reste une autorisation séparée.",
  },
  {
    id: "github",
    title: "GitHub",
    subtitle: "Dépôts et développement",
    description:
      "Alimente le connecteur GitHub. L'accès aux dépôts publics en écriture reste séparé et chaque action sensible demande confirmation.",
  },
  {
    id: "supabase",
    title: "Supabase",
    subtitle: "Intégration native ORIA",
    description:
      "Permet à ORIA de consulter vos projets et leur structure. Les changements SQL nécessitent une autorisation distincte et une confirmation.",
  },
  {
    id: "render",
    title: "Render",
    subtitle: "Intégration native ORIA",
    description:
      "Relie votre workspace Render. Les déploiements manuels restent facultatifs et nécessitent une confirmation.",
  },
];

function getLanguage(): "fr" | "en" {
  if (typeof window === "undefined") return "fr";
  return window.localStorage.getItem("oria_language") === "en" ? "en" : "fr";
}

export default function PluginAccountsPanel() {
  const supabase = useMemo(() => createClient(), []);
  const [language, setLanguage] = useState<"fr" | "en">("fr");
  const [connections, setConnections] = useState<Connection[]>([]);
  const [loading, setLoading] = useState(true);
  const [busyProvider, setBusyProvider] = useState<Provider | null>(null);
  const [renderKey, setRenderKey] = useState("");
  const [renderDeployEnabled, setRenderDeployEnabled] = useState(false);
  const [showRenderForm, setShowRenderForm] = useState(false);
  const [error, setError] = useState("");
  const [success, setSuccess] = useState("");

  const t = language === "fr"
    ? {
        title: "Comptes et accès",
        intro: "Connectez ici les comptes nécessaires aux connecteurs officiels. Une connexion peut alimenter plusieurs outils ORIA.",
        security: "Les identifiants restent chiffrés côté serveur. Les outils MCP de ce catalogue ne proposent que des opérations de lecture approuvées ; les permissions d'écriture des intégrations natives sont séparées.",
        connected: "Connecté",
        reconnectRequired: "À reconnecter",
        connect: "Connecter",
        reconnect: "Reconnecter",
        test: "Tester",
        testing: "Test…",
        disconnect: "Déconnecter",
        connecting: "Redirection…",
        authorizeWorkspace: "Autoriser Google Workspace",
        workspaceScopesReady: "Les accès de lecture Google Workspace sont activés.",
        workspaceScopesMissing: "Ce compte Google doit encore autoriser les accès de lecture nécessaires aux connecteurs Workspace.",
        authorizeGmail: "Autoriser l'envoi Gmail",
        gmailAllowed: "L'envoi Gmail est autorisé séparément. Chaque e-mail doit encore être confirmé dans le chat.",
        gmailInfo: "Gmail est connecté en lecture seule. L'envoi peut être activé séparément.",
        authorizeGithub: "Autoriser l'écriture GitHub",
        githubAllowed: "Écriture autorisée sur les dépôts publics ; chaque action nécessite une confirmation.",
        githubInfo: "Lecture seule. L'écriture publique peut être autorisée séparément.",
        authorizeSupabase: "Autoriser Database: Write",
        supabaseAllowed: "Les changements de structure SQL non destructifs nécessitent encore une confirmation.",
        supabaseInfo: "Consultation des projets. L'accès Database: Write peut être accordé séparément.",
        renderKey: "Clé API Render",
        renderPlaceholder: "Collez votre clé API Render",
        renderDeploy: "Autoriser le lancement de déploiements manuels",
        renderDeployInfo: "La clé doit inclure Deploys: Run. Chaque déploiement reste soumis à confirmation.",
        saveKey: "Enregistrer la clé",
        saving: "Enregistrement…",
        cancel: "Annuler",
        noSession: "Votre session ORIA a expiré. Reconnectez-vous.",
        genericError: "La demande n'a pas pu aboutir.",
        connectError: "Impossible de connecter ce service.",
        connectedMessage: "Compte connecté. Vous pouvez maintenant configurer ses connecteurs dans le catalogue.",
        verified: "Connexion vérifiée.",
        disconnected: "Compte déconnecté.",
        disconnectConfirm: "Déconnecter ce compte d'ORIA ? Les connecteurs qui en dépendent ne pourront plus s'authentifier.",
        oauthError: "L'autorisation n'a pas abouti. Vérifiez votre compte et réessayez.",
        close: "Fermer",
      }
    : {
        title: "Accounts and access",
        intro: "Connect the accounts needed by official connectors here. One account can power several ORIA tools.",
        security: "Credentials stay encrypted server-side. MCP tools in this catalog expose only approved read operations; write permissions for native integrations are separate.",
        connected: "Connected",
        reconnectRequired: "Reconnect required",
        connect: "Connect",
        reconnect: "Reconnect",
        test: "Test",
        testing: "Testing…",
        disconnect: "Disconnect",
        connecting: "Redirecting…",
        authorizeWorkspace: "Authorize Google Workspace access",
        workspaceScopesReady: "Google Workspace read access is enabled.",
        workspaceScopesMissing: "This Google account still needs to authorize the read access required by Workspace connectors.",
        authorizeGmail: "Authorize Gmail sending",
        gmailAllowed: "Gmail sending is separately enabled. Every email still requires confirmation in chat.",
        gmailInfo: "Gmail is connected read-only. Sending can be enabled separately.",
        authorizeGithub: "Authorize GitHub writes",
        githubAllowed: "Public-repository writes are enabled; every action requires confirmation.",
        githubInfo: "Read-only. Public-repository writes can be enabled separately.",
        authorizeSupabase: "Authorize Database: Write",
        supabaseAllowed: "Non-destructive SQL schema changes still require confirmation.",
        supabaseInfo: "Project access is connected. Database: Write can be granted separately.",
        renderKey: "Render API key",
        renderPlaceholder: "Paste your Render API key",
        renderDeploy: "Allow manual deploys",
        renderDeployInfo: "The key must include Deploys: Run. Every deployment still requires confirmation.",
        saveKey: "Save key",
        saving: "Saving…",
        cancel: "Cancel",
        noSession: "Your ORIA session has expired. Please sign in again.",
        genericError: "The request could not be completed.",
        connectError: "Unable to connect this service.",
        connectedMessage: "Account connected. You can now configure its connectors in the catalog.",
        verified: "Connection verified.",
        disconnected: "Account disconnected.",
        disconnectConfirm: "Disconnect this account from ORIA? Connectors that rely on it will no longer authenticate.",
        oauthError: "Authorization failed. Check your account and try again.",
        close: "Close",
      };

  const request = useCallback(
    async <T,>(path: string, options: RequestInit = {}): Promise<T> => {
      const {
        data: { session },
        error: sessionError,
      } = await supabase.auth.getSession();
      if (sessionError || !session?.user || !session.access_token) {
        throw new Error(t.noSession);
      }

      const headers = new Headers(options.headers);
      headers.set("user-id", session.user.id);
      headers.set("authorization", `Bearer ${session.access_token}`);
      if (options.body && !(options.body instanceof FormData)) {
        headers.set("Content-Type", "application/json");
      }

      const response = await fetch(`${API_URL}/plugins${path}`, {
        ...options,
        headers,
        cache: "no-store",
      });
      const payload = await response.json().catch(() => null);
      if (!response.ok) {
        const detail =
          payload && typeof payload.detail === "string"
            ? payload.detail
            : t.genericError;
        throw new Error(detail);
      }
      return payload as T;
    },
    [supabase, t.genericError, t.noSession],
  );

  const loadConnections = useCallback(async () => {
    setLoading(true);
    try {
      const result = await request<ApiResponse<{ connections: Connection[] }>>("/connections");
      setConnections(result.connections || []);
      setError("");
    } catch (err) {
      setError(err instanceof Error ? err.message : t.connectError);
    } finally {
      setLoading(false);
    }
  }, [request, t.connectError]);

  useEffect(() => {
    setLanguage(getLanguage());
  }, []);

  useEffect(() => {
    const params = new URLSearchParams(window.location.search);
    const status = params.get("status");
    if (status === "connected") setSuccess(t.connectedMessage);
    if (status === "error") setError(t.oauthError);
    if (status) {
      window.history.replaceState({}, "", window.location.pathname);
      void loadConnections();
    }
  }, [language, loadConnections, t.connectedMessage, t.oauthError]);

  useEffect(() => {
    void loadConnections();
  }, [loadConnections]);

  async function startOAuth(provider: Exclude<Provider, "render">) {
    setBusyProvider(provider);
    setError("");
    setSuccess("");
    try {
      const result = await request<ApiResponse<{ authorization_url: string }>>(
        `/${provider}/oauth/start`,
        { method: "POST" },
      );
      window.location.assign(result.authorization_url);
    } catch (err) {
      setError(err instanceof Error ? err.message : t.connectError);
      setBusyProvider(null);
    }
  }

  async function upgradeScope(
    provider: "google" | "github" | "supabase",
    path: string,
  ) {
    setBusyProvider(provider);
    setError("");
    setSuccess("");
    try {
      const result = await request<ApiResponse<{ authorization_url: string }>>(
        path,
        { method: "POST" },
      );
      window.location.assign(result.authorization_url);
    } catch (err) {
      setError(err instanceof Error ? err.message : t.connectError);
      setBusyProvider(null);
    }
  }

  async function saveRenderKey() {
    if (!renderKey.trim()) return;
    setBusyProvider("render");
    setError("");
    setSuccess("");
    try {
      await request<ApiResponse<{ connection: Connection }>>(
        "/render/connect",
        {
          method: "POST",
          body: JSON.stringify({
            api_key: renderKey.trim(),
            allow_deploys: renderDeployEnabled,
          }),
        },
      );
      setRenderKey("");
      setShowRenderForm(false);
      setSuccess(t.connectedMessage);
      await loadConnections();
    } catch (err) {
      setError(err instanceof Error ? err.message : t.connectError);
    } finally {
      setBusyProvider(null);
    }
  }

  async function verify(provider: Provider) {
    setBusyProvider(provider);
    setError("");
    setSuccess("");
    try {
      await request<ApiResponse<{ connection: Connection }>>(
        `/${provider}/test`,
        { method: "POST" },
      );
      setSuccess(t.verified);
      await loadConnections();
    } catch (err) {
      setError(err instanceof Error ? err.message : t.genericError);
    } finally {
      setBusyProvider(null);
    }
  }

  async function disconnect(provider: Provider) {
    if (!window.confirm(t.disconnectConfirm)) return;
    setBusyProvider(provider);
    setError("");
    setSuccess("");
    try {
      await request<ApiResponse<{ disconnected: Provider }>>(
        `/${provider}`,
        { method: "DELETE" },
      );
      setSuccess(t.disconnected);
      await loadConnections();
    } catch (err) {
      setError(err instanceof Error ? err.message : t.genericError);
    } finally {
      setBusyProvider(null);
    }
  }

  const connectionByProvider = new Map<Provider, Connection>(
    connections.map((connection): [Provider, Connection] => [connection.provider, connection]),
  );

  return (
    <section id="oria-accounts" className="mt-8 rounded-3xl border border-border/80 bg-surface/65 p-5 shadow-sm sm:p-6">
      <div className="flex flex-wrap items-start justify-between gap-3">
        <div>
          <h2 className="text-base font-semibold">{t.title}</h2>
          <p className="mt-1 max-w-3xl text-xs leading-6 text-muted">{t.intro}</p>
        </div>
        <button
          type="button"
          onClick={() => void loadConnections()}
          disabled={loading}
          className="inline-flex items-center gap-1.5 rounded-xl border border-border px-3 py-2 text-xs font-medium hover:bg-surface-secondary disabled:opacity-50"
        >
          {loading ? <Loader2 size={13} className="animate-spin" /> : <RefreshCw size={13} />}
          {language === "fr" ? "Actualiser" : "Refresh"}
        </button>
      </div>

      <div className="mt-4 flex items-start gap-2 rounded-2xl bg-surface-secondary/65 p-3">
        <ShieldCheck size={16} className="mt-0.5 shrink-0 text-muted-strong" />
        <p className="text-[11px] leading-5 text-muted-strong">{t.security}</p>
      </div>

      {error ? (
        <div role="alert" className="mt-4 flex items-start gap-2 rounded-xl border border-red-500/30 bg-red-500/5 p-3 text-xs text-red-600 dark:text-red-300">
          <span className="flex-1">{error}</span>
          <button type="button" aria-label={t.close} onClick={() => setError("")}><X size={14} /></button>
        </div>
      ) : null}
      {success ? (
        <div role="status" className="mt-4 flex items-start gap-2 rounded-xl border border-border bg-surface-secondary p-3 text-xs">
          <Check size={15} className="mt-0.5 shrink-0" />
          <span className="flex-1">{success}</span>
          <button type="button" aria-label={t.close} onClick={() => setSuccess("")}><X size={14} /></button>
        </div>
      ) : null}

      {loading ? (
        <div className="mt-5 flex items-center gap-2 py-5 text-sm text-muted">
          <Loader2 size={16} className="animate-spin" />
          {language === "fr" ? "Chargement des comptes…" : "Loading accounts…"}
        </div>
      ) : (
        <div className="mt-5 grid gap-3 md:grid-cols-2">
          {PROVIDERS.map((provider) => {
            const connection = connectionByProvider.get(provider.id);
            const connected = connection?.status === "connected";
            const needsReconnect = connection?.status === "reauth_required";
            const busy = busyProvider === provider.id;
            const gmailSendAllowed =
              provider.id === "google" && connection?.scopes?.includes(GMAIL_SEND_SCOPE) === true;
            const googleWorkspaceScopesReady =
              provider.id !== "google" ||
              GOOGLE_WORKSPACE_READ_SCOPES.every((scope) => connection?.scopes?.includes(scope) === true);
            const githubWriteAllowed =
              provider.id === "github" && connection?.scopes?.includes(GITHUB_WRITE_SCOPE) === true;
            const supabaseWriteAllowed =
              provider.id === "supabase" && connection?.scopes?.includes(SUPABASE_DATABASE_WRITE_SCOPE) === true;
            const renderDeployAllowed =
              provider.id === "render" && connection?.scopes?.includes("deploys:run") === true;
            const Icon =
              provider.id === "google" ? Mail
                : provider.id === "github" ? GitBranch
                  : provider.id === "supabase" ? Database : Cloud;

            return (
              <article key={provider.id} className="rounded-2xl border border-border/75 bg-background/65 p-4">
                <div className="flex items-start gap-3">
                  <span className="flex h-10 w-10 shrink-0 items-center justify-center rounded-xl border border-border bg-surface-secondary">
                    <Icon size={18} />
                  </span>
                  <div className="min-w-0 flex-1">
                    <div className="flex flex-wrap items-center gap-2">
                      <h3 className="text-sm font-semibold">{provider.title}</h3>
                      {connected ? (
                        <span className="inline-flex items-center gap-1 rounded-full bg-emerald-500/10 px-2 py-1 text-[10px] font-semibold text-emerald-700 dark:text-emerald-300">
                          <span className="h-1.5 w-1.5 rounded-full bg-emerald-500" /> {t.connected}
                        </span>
                      ) : needsReconnect ? (
                        <span className="rounded-full bg-amber-500/10 px-2 py-1 text-[10px] font-semibold text-amber-700 dark:text-amber-300">{t.reconnectRequired}</span>
                      ) : null}
                    </div>
                    <p className="mt-1 text-[10px] font-medium text-muted">{provider.subtitle}</p>
                    <p className="mt-2 text-xs leading-5 text-muted">{provider.description}</p>
                    {connection?.account_label ? (
                      <p className="mt-2 break-all text-[11px] font-medium text-muted-strong">{connection.account_label}</p>
                    ) : null}
                  </div>
                </div>

                {provider.id === "google" && connected ? (
                  <>
                    <p className="mt-3 text-[11px] leading-5 text-muted">
                      {googleWorkspaceScopesReady ? t.workspaceScopesReady : t.workspaceScopesMissing}
                    </p>
                    <p className="mt-2 text-[11px] leading-5 text-muted">
                      {gmailSendAllowed ? t.gmailAllowed : t.gmailInfo}
                    </p>
                  </>
                ) : null}
                {provider.id === "github" && connected ? (
                  <p className="mt-3 text-[11px] leading-5 text-muted">
                    {githubWriteAllowed ? t.githubAllowed : t.githubInfo}
                  </p>
                ) : null}
                {provider.id === "supabase" && connected ? (
                  <p className="mt-3 text-[11px] leading-5 text-muted">
                    {supabaseWriteAllowed ? t.supabaseAllowed : t.supabaseInfo}
                  </p>
                ) : null}
                {provider.id === "render" && connected && renderDeployAllowed ? (
                  <p className="mt-3 text-[11px] leading-5 text-muted">{t.renderDeployInfo}</p>
                ) : null}

                {provider.id === "render" && (!connected || showRenderForm) ? (
                  <div className="mt-4 rounded-xl border border-border/70 bg-surface-secondary/45 p-3">
                    <label className="block text-xs font-medium">
                      {t.renderKey}
                      <input
                        type="password"
                        autoComplete="off"
                        value={renderKey}
                        onChange={(event) => setRenderKey(event.target.value)}
                        placeholder={t.renderPlaceholder}
                        className="mt-2 h-10 w-full rounded-lg border border-border bg-background px-3 text-xs outline-none focus:border-border-strong"
                      />
                    </label>
                    <label className="mt-3 flex items-start gap-2 text-[11px] leading-5 text-muted">
                      <input
                        type="checkbox"
                        checked={renderDeployEnabled}
                        onChange={(event) => setRenderDeployEnabled(event.target.checked)}
                        className="mt-1"
                      />
                      <span>{t.renderDeploy} <span className="block">{t.renderDeployInfo}</span></span>
                    </label>
                    <div className="mt-3 flex flex-wrap gap-2">
                      <button
                        type="button"
                        disabled={!renderKey.trim() || busy}
                        onClick={() => void saveRenderKey()}
                        className="rounded-lg bg-foreground px-3 py-2 text-[11px] font-semibold text-background disabled:opacity-40"
                      >
                        {busy ? <Loader2 size={12} className="mr-1 inline animate-spin" /> : null}{t.saveKey}
                      </button>
                      {connected ? (
                        <button type="button" onClick={() => setShowRenderForm(false)} className="rounded-lg border border-border px-3 py-2 text-[11px]">{t.cancel}</button>
                      ) : null}
                    </div>
                  </div>
                ) : null}

                <div className="mt-4 flex flex-wrap items-center gap-2 border-t border-border/70 pt-3">
                  {!connected ? (
                    provider.id === "render" ? (
                      !showRenderForm ? (
                        <button type="button" onClick={() => setShowRenderForm(true)} className="rounded-lg bg-foreground px-3 py-2 text-[11px] font-semibold text-background">
                          {t.connect}
                        </button>
                      ) : null
                    ) : (
                      <button
                        type="button"
                        disabled={busy}
                        onClick={() => void startOAuth(provider.id as Exclude<Provider, "render">)}
                        className="inline-flex items-center gap-1.5 rounded-lg bg-foreground px-3 py-2 text-[11px] font-semibold text-background disabled:opacity-40"
                      >
                        {busy ? <Loader2 size={12} className="animate-spin" /> : <ExternalLink size={12} />}
                        {needsReconnect ? t.reconnect : t.connect}
                      </button>
                    )
                  ) : (
                    <>
                      {provider.id === "google" && !googleWorkspaceScopesReady ? (
                        <button type="button" disabled={busy} onClick={() => void startOAuth("google")} className="rounded-lg border border-border px-3 py-2 text-[11px] font-medium disabled:opacity-40">
                          {busy ? <Loader2 size={12} className="mr-1 inline animate-spin" /> : null}{t.authorizeWorkspace}
                        </button>
                      ) : null}
                      {provider.id === "google" && !gmailSendAllowed ? (
                        <button type="button" disabled={busy} onClick={() => void upgradeScope("google", "/google/send-scope/start")} className="rounded-lg border border-border px-3 py-2 text-[11px] font-medium disabled:opacity-40">
                          {t.authorizeGmail}
                        </button>
                      ) : null}
                      {provider.id === "github" && !githubWriteAllowed ? (
                        <button type="button" disabled={busy} onClick={() => void upgradeScope("github", "/github/write-scope/start")} className="rounded-lg border border-border px-3 py-2 text-[11px] font-medium disabled:opacity-40">
                          {t.authorizeGithub}
                        </button>
                      ) : null}
                      {provider.id === "supabase" && !supabaseWriteAllowed ? (
                        <button type="button" disabled={busy} onClick={() => void upgradeScope("supabase", "/supabase/write-scope/start")} className="rounded-lg border border-border px-3 py-2 text-[11px] font-medium disabled:opacity-40">
                          {t.authorizeSupabase}
                        </button>
                      ) : null}
                      <button type="button" disabled={busy} onClick={() => void verify(provider.id)} className="inline-flex items-center gap-1.5 rounded-lg border border-border px-3 py-2 text-[11px] font-medium disabled:opacity-40">
                        {busy ? <Loader2 size={12} className="animate-spin" /> : <RefreshCw size={12} />}{t.test}
                      </button>
                      {provider.id === "render" ? (
                        <button type="button" onClick={() => { setRenderDeployEnabled(renderDeployAllowed); setShowRenderForm(true); }} className="rounded-lg border border-border px-3 py-2 text-[11px]">{t.reconnect}</button>
                      ) : null}
                      <button type="button" disabled={busy} onClick={() => void disconnect(provider.id)} className="inline-flex items-center gap-1.5 rounded-lg px-2 py-2 text-[11px] text-muted hover:bg-surface-secondary disabled:opacity-40">
                        <Unplug size={12} />{t.disconnect}
                      </button>
                    </>
                  )}
                </div>
              </article>
            );
          })}
        </div>
      )}
    </section>
  );
}
