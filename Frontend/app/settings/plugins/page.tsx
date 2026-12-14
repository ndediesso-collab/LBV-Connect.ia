"use client";

import { useCallback, useEffect, useMemo, useState } from "react";
import Link from "next/link";
import {
  ArrowLeft,
  Check,
  ChevronRight,
  CircleAlert,
  ExternalLink,
  GitBranch,
  Loader2,
  Mail,
  PlugZap,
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
const GITHUB_WRITE_SCOPE = "public_repo";
const SUPABASE_DATABASE_WRITE_SCOPE = "database:write";

const PROVIDERS: Array<{
  id: Provider;
  title: string;
  subtitle: string;
  description: string;
  icon: typeof Mail;
}> = [
  {
    id: "google",
    title: "Gmail",
    subtitle: "Google",
    description:
      "Connectez Gmail en lecture seule. L'envoi peut être autorisé séparément, puis chaque e-mail préparé par ORIA devra être confirmé dans le chat.",
    icon: Mail,
  },
  {
    id: "github",
    title: "GitHub",
    subtitle: "Développement",
    description:
      "Connectez GitHub en lecture seule. Vous pouvez autoriser séparément l'écriture sur les dépôts publics ; chaque commit et chaque Pull Request nécessitent une confirmation.",
    icon: GitBranch,
  },
  {
    id: "supabase",
    title: "Supabase",
    subtitle: "Base de données",
    description:
      "Autorisez ORIA à consulter les projets Supabase. Database: Write peut être activé séparément pour des changements de structure SQL non destructifs, toujours confirmés.",
    icon: ShieldCheck,
  },
  {
    id: "render",
    title: "Render",
    subtitle: "Hébergement",
    description:
      "Ajoutez une clé API Render limitée à votre workspace. Les déploiements manuels peuvent être activés séparément avec le droit Deploys: Run et restent soumis à confirmation.",
    icon: PlugZap,
  },
];

function getLanguage(): "fr" | "en" {
  if (typeof window === "undefined") return "fr";
  return window.localStorage.getItem("oria_language") === "en" ? "en" : "fr";
}

export default function OriaPluginsSettingsPage() {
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
        back: "Paramètres",
        eyebrow: "CONNEXIONS EXTERNES",
        title: "Plugins ORIA",
        intro: "Reliez vos outils à ORIA et contrôlez les autorisations accordées.",
        security: "Vos identifiants restent chiffrés sur nos serveurs. Ils ne sont jamais transmis au navigateur ni à l'IA. Déconnecter un fournisseur supprime sa copie chez ORIA ; révoquez aussi l'accès depuis le compte du fournisseur pour l'invalider complètement.",
        connected: "Connecté",
        reconnect: "Reconnecter",
        connect: "Connecter",
        test: "Tester la connexion",
        testing: "Vérification…",
        disconnect: "Déconnecter",
        connecting: "Connexion…",
        saveKey: "Enregistrer la clé",
        keyLabel: "Clé API Render",
        keyPlaceholder: "Collez votre clé API Render",
        cancel: "Annuler",
        loading: "Chargement des connexions…",
        empty: "Aucun compte connecté",
        noKey: "Clé non enregistrée",
        verified: "Connexion vérifiée",
        disconnected: "Connexion supprimée.",
        connectedMessage: "Connexion établie.",
        testFailed: "Le test de connexion a échoué.",
        connectFailed: "Impossible de connecter ce fournisseur.",
        disconnectConfirm: "Voulez-vous vraiment déconnecter ce compte ?",
        noPermission:
          "Les actions sensibles restent bloquées sans permission dédiée et confirmation explicite.",
        authorizeSend: "Autoriser l'envoi Gmail",
        sendAllowed: "Permission d'envoi Gmail activée. Chaque e-mail restera soumis à confirmation dans le chat.",
        sendPermissionInfo: "Cette permission permet uniquement à ORIA d'envoyer un e-mail après confirmation explicite. Elle n'autorise pas la lecture ou la modification supplémentaire de la boîte.",
        authorizeGithubWrite: "Autoriser les écritures GitHub",
        githubWriteAllowed: "Écriture autorisée sur les dépôts publics. Chaque commit et chaque Pull Request attendent une confirmation.",
        githubWriteInfo: "L'accès en écriture est séparé et limité aux dépôts publics avec public_repo. Les dépôts privés restent exclus.",
        authorizeSupabaseWrite: "Autoriser Database: Write",
        supabaseWriteAllowed: "Permission Database: Write activée. ORIA ne propose que des changements de structure SQL non destructifs, avec confirmation.",
        supabaseWriteInfo: "La permission Database: Write doit être activée dans l'application OAuth Supabase, puis autorisée à nouveau ici.",
        renderDeploy: "Autoriser les déploiements manuels depuis ORIA",
        renderDeployInfo: "La clé Render doit inclure le droit Deploys: Run. Ce droit permet aussi l'annulation et le rollback côté Render ; ORIA ne propose actuellement que le lancement manuel, toujours confirmé.",
        renderDeployAllowed: "Les déploiements manuels sont activés et restent soumis à confirmation.",
        noConnections: "Aucune connexion n'est encore configurée.",
      }
    : {
        back: "Settings",
        eyebrow: "EXTERNAL CONNECTIONS",
        title: "ORIA Plugins",
        intro: "Connect your tools to ORIA and manage the permissions you grant.",
        security: "Your credentials stay encrypted on our servers. They are never sent to the browser or to the AI model. Disconnecting removes ORIA's copy; also revoke access from the provider account to invalidate it completely.",
        connected: "Connected",
        reconnect: "Reconnect",
        connect: "Connect",
        test: "Test connection",
        testing: "Checking…",
        disconnect: "Disconnect",
        connecting: "Connecting…",
        saveKey: "Save key",
        keyLabel: "Render API key",
        keyPlaceholder: "Paste your Render API key",
        cancel: "Cancel",
        loading: "Loading connections…",
        empty: "No account connected",
        noKey: "Key not saved",
        verified: "Connection verified",
        disconnected: "Connection removed.",
        connectedMessage: "Connection established.",
        testFailed: "Connection test failed.",
        connectFailed: "Unable to connect this provider.",
        disconnectConfirm: "Are you sure you want to disconnect this account?",
        noPermission:
          "Sensitive actions remain blocked without a dedicated permission and explicit confirmation.",
        authorizeSend: "Authorize Gmail sending",
        sendAllowed: "Gmail send permission is enabled. Every email will still require confirmation in chat.",
        sendPermissionInfo: "This permission only lets ORIA send an email after explicit confirmation. It does not add mailbox reading or editing access.",
        authorizeGithubWrite: "Authorize GitHub writes",
        githubWriteAllowed: "Public-repository writes are enabled. Every commit and pull request requires confirmation.",
        githubWriteInfo: "Write access is separate and limited to public repositories through public_repo. Private repositories remain excluded.",
        authorizeSupabaseWrite: "Authorize Database: Write",
        supabaseWriteAllowed: "Database: Write is enabled. ORIA only proposes non-destructive SQL schema changes with confirmation.",
        supabaseWriteInfo: "Enable Database: Write in your Supabase OAuth app, then authorize it again here.",
        renderDeploy: "Allow manual deploys from ORIA",
        renderDeployInfo: "Your Render API key must include Deploys: Run. This permission also allows cancellation and rollback on Render; ORIA currently exposes only confirmed manual deployment.",
        renderDeployAllowed: "Manual deploys are enabled and still require confirmation.",
        noConnections: "No connection has been configured yet.",
      };

  const request = useCallback(
    async <T,>(path: string, options: RequestInit = {}): Promise<T> => {
      const {
        data: { session },
        error: sessionError,
      } = await supabase.auth.getSession();

      if (sessionError || !session?.user || !session.access_token) {
        throw new Error(
          language === "fr"
            ? "Votre session ORIA a expiré. Reconnectez-vous."
            : "Your ORIA session has expired. Please sign in again.",
        );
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
      });
      const payload = await response.json().catch(() => null);
      if (!response.ok) {
        const message =
          payload && typeof payload.detail === "string"
            ? payload.detail
            : language === "fr"
              ? "La demande n'a pas pu aboutir."
              : "The request could not be completed.";
        throw new Error(message);
      }
      return payload as T;
    },
    [language, supabase],
  );

  const loadConnections = useCallback(async () => {
    setLoading(true);
    setError("");
    try {
      const result = await request<ApiResponse<{ connections: Connection[] }>>(
        "/connections",
      );
      setConnections(result.connections || []);
    } catch (err) {
      setError(err instanceof Error ? err.message : t.connectFailed);
    } finally {
      setLoading(false);
    }
  }, [request, t.connectFailed]);

  useEffect(() => {
    setLanguage(getLanguage());
    const params = new URLSearchParams(window.location.search);
    const status = params.get("status");
    if (status === "connected") setSuccess(t.connectedMessage);
    if (status === "error") {
      setError(
        language === "fr"
          ? "L'autorisation n'a pas abouti. Vérifiez votre compte et réessayez."
          : "Authorization failed. Check your account and try again.",
      );
    }
    if (status) {
      window.history.replaceState({}, "", window.location.pathname);
    }
  }, [language, t.connectedMessage]);

  useEffect(() => {
    void loadConnections();
  }, [loadConnections]);

  async function startOAuth(provider: Exclude<Provider, "render">) {
    setBusyProvider(provider);
    setError("");
    try {
      const result = await request<ApiResponse<{ authorization_url: string }>>(
        `/${provider}/oauth/start`,
        { method: "POST" },
      );
      window.location.assign(result.authorization_url);
    } catch (err) {
      setError(err instanceof Error ? err.message : t.connectFailed);
      setBusyProvider(null);
    }
  }

  async function upgradeGmailSend() {
    setBusyProvider("google");
    setError("");
    setSuccess("");
    try {
      const result = await request<ApiResponse<{ authorization_url: string }>>(
        "/google/send-scope/start",
        { method: "POST" },
      );
      window.location.assign(result.authorization_url);
    } catch (err) {
      setError(err instanceof Error ? err.message : t.connectFailed);
      setBusyProvider(null);
    }
  }

  async function upgradeGithubWrite() {
    setBusyProvider("github");
    setError("");
    setSuccess("");
    try {
      const result = await request<ApiResponse<{ authorization_url: string }>>(
        "/github/write-scope/start",
        { method: "POST" },
      );
      window.location.assign(result.authorization_url);
    } catch (err) {
      setError(err instanceof Error ? err.message : t.connectFailed);
      setBusyProvider(null);
    }
  }

  async function upgradeSupabaseWrite() {
    setBusyProvider("supabase");
    setError("");
    setSuccess("");
    try {
      const result = await request<ApiResponse<{ authorization_url: string }>>(
        "/supabase/write-scope/start",
        { method: "POST" },
      );
      window.location.assign(result.authorization_url);
    } catch (err) {
      setError(err instanceof Error ? err.message : t.connectFailed);
      setBusyProvider(null);
    }
  }

  async function saveRenderKey() {
    if (!renderKey.trim()) return;
    setBusyProvider("render");
    setError("");
    try {
      await request<ApiResponse<{ connection: Connection }>>(
        "/render/connect",
        {
          method: "POST",
          body: JSON.stringify({ api_key: renderKey.trim(), allow_deploys: renderDeployEnabled }),
        },
      );
      setRenderKey("");
      setShowRenderForm(false);
      setSuccess(t.connectedMessage);
      await loadConnections();
    } catch (err) {
      setError(err instanceof Error ? err.message : t.connectFailed);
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
      setError(err instanceof Error ? err.message : t.testFailed);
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
      setError(err instanceof Error ? err.message : t.connectFailed);
    } finally {
      setBusyProvider(null);
    }
  }

  const connectionByProvider = new Map<Provider, Connection>(
    connections.map((connection): [Provider, Connection] => [connection.provider, connection]),
  );

  return (
    <main className="min-h-dvh bg-background text-foreground oria-page-enter">
      <header className="border-b border-border/65 bg-background/95 backdrop-blur-md">
        <div className="mx-auto flex h-16 w-full max-w-5xl items-center justify-between px-5 sm:px-8">
          <Link
            href="/settings"
            className="inline-flex items-center gap-2 rounded-xl px-2.5 py-2 text-sm text-muted-strong transition hover:bg-surface-secondary"
          >
            <ArrowLeft size={17} />
            {t.back}
          </Link>
          <span className="text-sm font-semibold tracking-tight">Oria</span>
        </div>
      </header>

      <section className="mx-auto w-full max-w-3xl px-5 py-8 sm:px-8 sm:py-12">
        <p className="text-[11px] font-semibold tracking-[0.16em] text-muted">
          {t.eyebrow}
        </p>
        <h1 className="mt-2 text-3xl font-semibold tracking-[-0.035em] sm:text-4xl">
          {t.title}
        </h1>
        <p className="mt-2 max-w-2xl text-sm leading-7 text-muted">{t.intro}</p>

        <div className="mt-6 flex items-start gap-3 rounded-2xl border border-border/75 bg-surface-secondary/50 p-4">
          <ShieldCheck size={19} className="mt-0.5 shrink-0 text-muted-strong" />
          <p className="text-xs leading-6 text-muted-strong">{t.security}</p>
        </div>

        <Link
          href="/settings/plugins/mcp"
          className="mt-5 flex items-center gap-3 rounded-2xl border border-border/75 bg-surface/70 p-4 transition hover:bg-surface-secondary"
        >
          <span className="flex h-10 w-10 shrink-0 items-center justify-center rounded-xl border border-border/70 bg-surface-secondary">
            <PlugZap size={18} />
          </span>
          <span className="min-w-0 flex-1">
            <span className="block text-sm font-semibold">
              {language === "fr" ? "Gérer les serveurs MCP" : "Manage MCP servers"}
            </span>
            <span className="mt-1 block text-xs leading-5 text-muted">
              {language === "fr"
                ? "Connectez des services externes et choisissez les outils autorisés dans Oria."
                : "Connect external services and choose which tools ORIA may use."}
            </span>
          </span>
          <ChevronRight size={16} className="shrink-0 text-muted" />
        </Link>

        {error ? (
          <div role="alert" className="mt-5 flex items-start gap-2 rounded-xl border border-red-500/30 bg-red-500/5 p-3 text-sm text-red-600 dark:text-red-300">
            <CircleAlert size={17} className="mt-0.5 shrink-0" />
            <span>{error}</span>
            <button type="button" aria-label="Close" onClick={() => setError("")} className="ml-auto rounded-lg p-0.5">
              <X size={15} />
            </button>
          </div>
        ) : null}
        {success ? (
          <div role="status" className="mt-5 flex items-center gap-2 rounded-xl border border-border bg-surface-secondary p-3 text-sm">
            <Check size={17} />
            <span>{success}</span>
          </div>
        ) : null}

        {loading ? (
          <div className="mt-8 flex items-center gap-2 py-8 text-sm text-muted">
            <Loader2 size={17} className="animate-spin" />
            {t.loading}
          </div>
        ) : (
          <div className="mt-8 space-y-4">
            {PROVIDERS.map((provider) => {
              const connection = connectionByProvider.get(provider.id);
              const connected = connection?.status === "connected";
              const busy = busyProvider === provider.id;
              const gmailSendAllowed = connection?.provider === "google" &&
                connection.scopes?.includes(GMAIL_SEND_SCOPE) === true;
              const githubWriteAllowed = connection?.provider === "github" &&
                connection.scopes?.includes(GITHUB_WRITE_SCOPE) === true;
              const supabaseWriteAllowed = connection?.provider === "supabase" &&
                connection.scopes?.includes(SUPABASE_DATABASE_WRITE_SCOPE) === true;
              const renderDeployAllowed = connection?.provider === "render" &&
                connection.scopes?.includes("deploys:run") === true;
              const Icon = provider.icon;

              return (
                <article key={provider.id} className="rounded-3xl border border-border/80 bg-surface/70 p-5 shadow-sm sm:p-6">
                  <div className="flex items-start gap-4">
                    <div className="flex h-11 w-11 shrink-0 items-center justify-center rounded-2xl border border-border/70 bg-surface-secondary">
                      <Icon size={20} />
                    </div>
                    <div className="min-w-0 flex-1">
                      <div className="flex flex-wrap items-center gap-2">
                        <h2 className="text-base font-semibold">{provider.title}</h2>
                        <span className="text-xs text-muted">· {provider.subtitle}</span>
                        {connected ? (
                          <span className="ml-auto inline-flex items-center gap-1 rounded-full bg-surface-secondary px-2.5 py-1 text-[10px] font-semibold">
                            <span className="h-1.5 w-1.5 rounded-full bg-emerald-500" />
                            {t.connected}
                          </span>
                        ) : null}
                        {connection?.status === "reauth_required" ? (
                          <span className="ml-auto rounded-full bg-amber-500/10 px-2.5 py-1 text-[10px] font-semibold text-amber-700 dark:text-amber-300">
                            {language === "fr" ? "Autorisation requise" : "Reauthorization required"}
                          </span>
                        ) : null}
                      </div>
                      <p className="mt-1 text-xs leading-6 text-muted">{provider.description}</p>
                      {connection ? (
                        <p className="mt-2 text-xs font-medium text-muted-strong">
                          {connection.account_label}
                          {typeof connection.metadata?.project_count === "number"
                            ? ` · ${connection.metadata.project_count} projet(s)`
                            : ""}
                        </p>
                      ) : null}
                      {provider.id === "google" && connected ? (
                        <p className="mt-2 text-xs leading-5 text-muted">
                          {gmailSendAllowed ? t.sendAllowed : t.sendPermissionInfo}
                        </p>
                      ) : null}
                      {provider.id === "github" && connected ? (
                        <p className="mt-2 text-xs leading-5 text-muted">
                          {githubWriteAllowed ? t.githubWriteAllowed : t.githubWriteInfo}
                        </p>
                      ) : null}
                      {provider.id === "supabase" && connected ? (
                        <p className="mt-2 text-xs leading-5 text-muted">
                          {supabaseWriteAllowed ? t.supabaseWriteAllowed : t.supabaseWriteInfo}
                        </p>
                      ) : null}
                      {provider.id === "render" && connected && renderDeployAllowed ? (
                        <p className="mt-2 text-xs leading-5 text-muted">{t.renderDeployAllowed}</p>
                      ) : null}
                    </div>
                  </div>

                  {provider.id === "render" && (!connected || showRenderForm) ? (
                    <div className="mt-5 rounded-2xl border border-border/75 bg-background/60 p-4">
                      <label htmlFor="render-api-key" className="mb-2 block text-xs font-medium text-muted-strong">
                        {t.keyLabel}
                      </label>
                      <input
                        id="render-api-key"
                        type="password"
                        autoComplete="off"
                        value={renderKey}
                        onChange={(event) => setRenderKey(event.target.value)}
                        placeholder={t.keyPlaceholder}
                        className="h-11 w-full rounded-xl border border-border bg-background px-3.5 text-sm outline-none focus:border-border-strong"
                      />
                      <label className="mt-3 flex items-start gap-2 text-xs leading-5 text-muted-strong">
                        <input
                          type="checkbox"
                          checked={renderDeployEnabled}
                          onChange={(event) => setRenderDeployEnabled(event.target.checked)}
                          className="mt-1"
                        />
                        <span>
                          <span className="block font-medium text-foreground">{t.renderDeploy}</span>
                          <span>{t.renderDeployInfo}</span>
                        </span>
                      </label>
                      <div className="mt-3 flex flex-wrap gap-2">
                        <button
                          type="button"
                          disabled={!renderKey.trim() || busy}
                          onClick={() => void saveRenderKey()}
                          className="rounded-xl bg-foreground px-4 py-2.5 text-xs font-semibold text-background disabled:opacity-40"
                        >
                          {busy ? <Loader2 size={14} className="inline animate-spin" /> : null}
                          {" "}{t.saveKey}
                        </button>
                        {connected ? (
                          <button type="button" onClick={() => setShowRenderForm(false)} className="rounded-xl border border-border px-4 py-2.5 text-xs">
                            {t.cancel}
                          </button>
                        ) : null}
                      </div>
                    </div>
                  ) : null}

                  <div className="mt-5 flex flex-wrap items-center gap-2 border-t border-border/70 pt-4">
                    {!connected || connection?.status === "reauth_required" ? (
                      provider.id === "render" ? (
                        !showRenderForm ? (
                          <button type="button" onClick={() => setShowRenderForm(true)} className="rounded-xl bg-foreground px-4 py-2.5 text-xs font-semibold text-background">
                            {t.connect}
                          </button>
                        ) : null
                      ) : (
                        <button
                          type="button"
                          disabled={busy}
                          onClick={() => void startOAuth(provider.id as Exclude<Provider, "render">)}
                          className="inline-flex items-center gap-2 rounded-xl bg-foreground px-4 py-2.5 text-xs font-semibold text-background disabled:opacity-40"
                        >
                          {busy ? <Loader2 size={14} className="animate-spin" /> : <ExternalLink size={14} />}
                          {busy ? t.connecting : t.connect}
                        </button>
                      )
                    ) : (
                      <>
                        {provider.id === "google" && !gmailSendAllowed ? (
                          <button
                            type="button"
                            disabled={busy}
                            onClick={() => void upgradeGmailSend()}
                            className="inline-flex items-center gap-2 rounded-xl bg-foreground px-4 py-2.5 text-xs font-semibold text-background disabled:opacity-40"
                          >
                            {busy ? <Loader2 size={14} className="animate-spin" /> : <ShieldCheck size={14} />}
                            {t.authorizeSend}
                          </button>
                        ) : null}
                        {provider.id === "github" && !githubWriteAllowed ? (
                          <button
                            type="button"
                            disabled={busy}
                            onClick={() => void upgradeGithubWrite()}
                            className="inline-flex items-center gap-2 rounded-xl bg-foreground px-4 py-2.5 text-xs font-semibold text-background disabled:opacity-40"
                          >
                            {busy ? <Loader2 size={14} className="animate-spin" /> : <ShieldCheck size={14} />}
                            {t.authorizeGithubWrite}
                          </button>
                        ) : null}
                        {provider.id === "supabase" && !supabaseWriteAllowed ? (
                          <button
                            type="button"
                            disabled={busy}
                            onClick={() => void upgradeSupabaseWrite()}
                            className="inline-flex items-center gap-2 rounded-xl bg-foreground px-4 py-2.5 text-xs font-semibold text-background disabled:opacity-40"
                          >
                            {busy ? <Loader2 size={14} className="animate-spin" /> : <ShieldCheck size={14} />}
                            {t.authorizeSupabaseWrite}
                          </button>
                        ) : null}
                        <button
                          type="button"
                          disabled={busy}
                          onClick={() => void verify(provider.id)}
                          className="inline-flex items-center gap-2 rounded-xl border border-border px-4 py-2.5 text-xs font-medium transition hover:bg-surface-secondary disabled:opacity-40"
                        >
                          {busy ? <Loader2 size={14} className="animate-spin" /> : <RefreshCw size={14} />}
                          {busy ? t.testing : t.test}
                        </button>
                        {provider.id === "render" ? (
                          <button type="button" onClick={() => {
                            setRenderDeployEnabled(renderDeployAllowed);
                            setShowRenderForm(true);
                          }} className="rounded-xl border border-border px-4 py-2.5 text-xs">
                            {t.reconnect}
                          </button>
                        ) : null}
                        <button
                          type="button"
                          disabled={busy}
                          onClick={() => void disconnect(provider.id)}
                          className="inline-flex items-center gap-2 rounded-xl px-3 py-2.5 text-xs text-muted transition hover:bg-surface-secondary hover:text-foreground disabled:opacity-40"
                        >
                          <Unplug size={14} />
                          {t.disconnect}
                        </button>
                      </>
                    )}
                  </div>
                </article>
              );
            })}
          </div>
        )}

        <div className="mt-8 rounded-2xl border border-border/70 p-4">
          <p className="text-xs leading-6 text-muted">{t.noPermission}</p>
        </div>
        <div className="mt-6">
          <Link href="/chat" className="inline-flex items-center gap-1.5 text-xs font-medium text-muted transition hover:text-foreground">
            {language === "fr" ? "Retour au chat principal" : "Back to main chat"}
            <ChevronRight size={14} />
          </Link>
        </div>
      </section>
    </main>
  );
}
