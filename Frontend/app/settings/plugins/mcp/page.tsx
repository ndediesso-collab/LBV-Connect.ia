"use client";

import Link from "next/link";
import {
  ArrowLeft,
  Check,
  ChevronRight,
  CircleAlert,
  Clock3,
  ExternalLink,
  Loader2,
  PlugZap,
  Plus,
  RefreshCw,
  Save,
  ShieldCheck,
  Trash2,
  Wrench,
  X,
} from "lucide-react";
import { useCallback, useEffect, useMemo, useState } from "react";
import type { FormEvent } from "react";

import { createClient } from "@/lib/supabase/client";
import PluginAccountsPanel from "./PluginAccountsPanel";

type AuthType = "none" | "bearer" | "github_oauth" | "google_oauth";
type ConnectionStatus = "pending_test" | "connected" | "connected_no_read_tools" | "error";

type CatalogEntry = {
  id: string;
  name: string;
  slug: string;
  server_url: string;
  auth_type: AuthType;
  description: string;
  vendor?: string;
};

type MCPTool = {
  name: string;
  title?: string;
  description?: string;
  read_only?: boolean;
  risk?: "read" | "write" | "sensitive" | "unknown";
  approved?: boolean;
  action_approved?: boolean;
  direct?: boolean;
  input_schema?: Record<string, unknown>;
};

type MCPConnection = {
  id: string;
  name: string;
  slug: string;
  server_url: string;
  auth_type: AuthType;
  status: ConnectionStatus;
  tool_count: number;
  approved_tool_count: number;
  approved_tools: string[];
  approved_action_tools: string[];
  direct_action_tools: string[];
  tools: MCPTool[];
  server_info?: Record<string, unknown>;
  created_at?: string | null;
  updated_at?: string | null;
};

type ApiResponse<T> = T & { success: boolean };

type FormState = {
  name: string;
  slug: string;
  server_url: string;
  auth_type: AuthType;
  bearer_token: string;
};

const API_URL =
  process.env.NEXT_PUBLIC_API_URL?.replace(/\/$/, "") ||
  "https://lbv-connect-api.onrender.com";

const EMPTY_FORM: FormState = {
  name: "",
  slug: "",
  server_url: "",
  auth_type: "none",
  bearer_token: "",
};

function getLanguage(): "fr" | "en" {
  if (typeof window === "undefined") return "fr";
  return window.localStorage.getItem("oria_language") === "en" ? "en" : "fr";
}

function slugify(value: string): string {
  return value
    .normalize("NFD")
    .replace(/[\u0300-\u036f]/g, "")
    .toLowerCase()
    .replace(/[^a-z0-9]+/g, "-")
    .replace(/^-+|-+$/g, "")
    .slice(0, 48)
    .replace(/-+$/g, "");
}

function messageForStatus(status: ConnectionStatus, language: "fr" | "en"): string {
  const messages = {
    fr: {
      pending_test: "À tester",
      connected: "Connecté",
      connected_no_read_tools: "Connecté · aucun outil de lecture",
      error: "Erreur de connexion",
    },
    en: {
      pending_test: "Needs testing",
      connected: "Connected",
      connected_no_read_tools: "Connected · no read tools",
      error: "Connection error",
    },
  };
  return messages[language][status] || status;
}

export default function OriaMCPSettingsPage() {
  const supabase = useMemo(() => createClient(), []);
  const [language, setLanguage] = useState<"fr" | "en">("fr");
  const [catalog, setCatalog] = useState<CatalogEntry[]>([]);
  const [connections, setConnections] = useState<MCPConnection[]>([]);
  const [toolsByConnection, setToolsByConnection] = useState<Record<string, MCPTool[]>>({});
  const [selectedByConnection, setSelectedByConnection] = useState<Record<string, string[]>>({});
  const [selectedActionByConnection, setSelectedActionByConnection] = useState<Record<string, string[]>>({});
  const [directActionByConnection, setDirectActionByConnection] = useState<Record<string, string[]>>({});
  const [form, setForm] = useState<FormState>(EMPTY_FORM);
  const [formOpen, setFormOpen] = useState(false);
  const [customServer, setCustomServer] = useState(false);
  const [loading, setLoading] = useState(true);
  const [busy, setBusy] = useState<string | null>(null);
  const [loadingTools, setLoadingTools] = useState<string | null>(null);
  const [error, setError] = useState("");
  const [success, setSuccess] = useState("");

  const t = language === "fr" ? {
    eyebrow: "CONNEXIONS ORIA",
    title: "Connectez vos outils",
    intro: "Tous vos services au même endroit. Reliez un compte, ajoutez les services que vous utilisez et choisissez les outils qu'ORIA peut consulter.",
    back: "Paramètres Plugins",
    catalog: "Services disponibles",    catalogInfo: "Connecteurs prêts à configurer. Les comptes Google et GitHub se relient une seule fois dans la section Comptes et accès.",
    add: "Configurer",
    custom: "Ajouter un serveur personnalisé",
    customInfo: "Ajoutez l'URL publique de votre serveur MCP. Il doit utiliser Streamable HTTP, HTTPS sur le port 443 et une authentification absente ou Bearer. Les adresses privées et réseaux locaux sont bloqués automatiquement.",
    formTitle: "Nouvelle connexion MCP",
    name: "Nom de la connexion",
    slug: "Identifiant",
    url: "URL du serveur MCP",
    auth: "Authentification",
    noAuth: "Aucune authentification",
    bearer: "Jeton Bearer",
    google: "Compte Google déjà connecté",
    github: "Compte GitHub déjà connecté",
    token: "Jeton Bearer (secret)",
    tokenPlaceholder: "Collez le jeton du serveur",
    tokenInfo: "Le jeton est envoyé directement au backend et chiffré. Il ne sera plus affiché après l'enregistrement.",
    oauthInfo: "Reliez d'abord le compte correspondant dans la section Comptes et accès.",
    create: "Enregistrer la connexion",
    creating: "Enregistrement…",
    cancel: "Annuler",
    connections: "Services connectés",
    connectionsInfo: "Retrouvez ici l'état de chaque service, ses outils découverts et les autorisations accordées.",
    loading: "Chargement des serveurs…",
    empty: "Aucune connexion MCP pour le moment.",
    test: "Tester et découvrir les outils",
    testing: "Test en cours…",
    tools: "Outils découverts",
    showTools: "Voir les outils et autorisations",
    hideTools: "Masquer les outils",
    readOnly: "Lecture seule",
    approve: "Autoriser les outils sélectionnés",
    saving: "Enregistrement…",
    approved: "Autorisé",
    notApproved: "Non autorisé",
    noTools: "Aucun outil compatible n'a été découvert sur ce serveur.",
    toolsHint: "Choisissez les outils de lecture et les outils d'action. Une nouvelle découverte réinitialise toutes les autorisations.",
    actionToolsHint: "Autoriser un outil d'action permet à ORIA de l'utiliser après votre demande. « Direct » autorise les créations/modifications identifiées à s'exécuter sans confirmation ; les actions sensibles ou non classifiées demandent toujours votre accord.",
    readLabel: "Lecture",
    writeLabel: "Création / modification",
    sensitiveLabel: "Sensible · confirmation obligatoire",
    unknownLabel: "Non classifié · confirmation obligatoire",
    directLabel: "Laisser ORIA agir directement",
    directNote: "Sans activer Direct, ORIA prépare une action à confirmer dans le chat.",
    actionsSection: "Outils d'action",
    readsSection: "Outils de lecture",
    delete: "Supprimer",
    deleteConfirm: "Supprimer cette connexion MCP ? Les outils autorisés seront également retirés.",
    deleteSuccess: "Connexion supprimée.",
    createSuccess: "Connexion enregistrée. Testez-la pour découvrir les outils.",
    testSuccess: "Connexion testée. Les nouveaux outils restent désactivés jusqu'à votre approbation.",
    approvalSuccess: "Autorisations mises à jour.",
    refresh: "Actualiser",
    security: "Sécurité : ajoutez uniquement des serveurs de confiance. ORIA accepte les endpoints MCP publics en HTTPS/443, bloque les adresses privées et épingle l'adresse IP après validation DNS. Les permissions de lecture, d'action et d'exécution directe sont distinctes ; les actions sensibles ou non classifiées demandent toujours une confirmation.",
    noSession: "Votre session ORIA a expiré. Reconnectez-vous.",
    genericError: "La demande n'a pas pu aboutir.",
    toolsCount: "outils découverts",
    approvedCount: "autorisés",
    customBadge: "Personnalisé",
    connectedProvider: "Compte requis",
    openPlugins: "Voir les comptes",
    serverVersion: "Version du serveur",
  } : {
    eyebrow: "ORIA CONNECTIONS",
    title: "Connect your tools",
    intro: "All your services in one place. Link an account, add the services you use, and choose which tools ORIA may access.",
    back: "Plugin settings",
    catalog: "Available services",    catalogInfo: "Ready-to-configure connectors. Link Google and GitHub accounts once in the Accounts and access section.",
    add: "Configure",
    custom: "Add a custom server",
    customInfo: "Add your public MCP server URL. It must use Streamable HTTP, HTTPS on port 443, and no authentication or Bearer authentication. Private addresses and local networks are blocked automatically.",
    formTitle: "New MCP connection",
    name: "Connection name",
    slug: "Identifier",
    url: "MCP server URL",
    auth: "Authentication",
    noAuth: "No authentication",
    bearer: "Bearer token",
    google: "Already-connected Google account",
    github: "Already-connected GitHub account",
    token: "Bearer token (secret)",
    tokenPlaceholder: "Paste the server token",
    tokenInfo: "The token is sent directly to the backend and encrypted. It will not be displayed again after saving.",
    oauthInfo: "First link the corresponding account in the Accounts and access section.",
    create: "Save connection",
    creating: "Saving…",
    cancel: "Cancel",
    connections: "Connected services",
    connectionsInfo: "See each service's status, discovered tools, and the permissions you have granted.",
    loading: "Loading servers…",
    empty: "No MCP connection yet.",
    test: "Test and discover tools",
    testing: "Testing…",
    tools: "Discovered tools",
    showTools: "View tools and permissions",
    hideTools: "Hide tools",
    readOnly: "Read only",
    approve: "Authorize selected tools",
    saving: "Saving…",
    approved: "Authorized",
    notApproved: "Not authorized",
    noTools: "No compatible tools were discovered on this server.",
    toolsHint: "Choose read tools and action tools. A new discovery resets every permission.",
    actionToolsHint: "Approving an action tool lets ORIA use it after your request. Direct allows identified create/update operations to run without a prompt; sensitive or unclassified actions always require confirmation.",
    readLabel: "Read",
    writeLabel: "Create / update",
    sensitiveLabel: "Sensitive · confirmation required",
    unknownLabel: "Unclassified · confirmation required",
    directLabel: "Let ORIA act directly",
    directNote: "Without Direct, ORIA prepares an action for confirmation in chat.",
    actionsSection: "Action tools",
    readsSection: "Read tools",
    delete: "Delete",
    deleteConfirm: "Delete this MCP connection? Its tool approvals will also be removed.",
    deleteSuccess: "Connection deleted.",
    createSuccess: "Connection saved. Test it to discover tools.",
    testSuccess: "Connection tested. New tools remain disabled until you approve them.",
    approvalSuccess: "Approvals updated.",
    refresh: "Refresh",
    security: "Security: only add trusted servers. ORIA accepts public MCP endpoints over HTTPS/443, blocks private addresses, and pins the IP after DNS validation. Read, action, and direct-execution permissions are separate; sensitive or unclassified actions always require confirmation.",
    noSession: "Your ORIA session has expired. Please sign in again.",
    genericError: "The request could not be completed.",
    toolsCount: "tools discovered",
    approvedCount: "approved",
    customBadge: "Custom",
    connectedProvider: "Account required",
    openPlugins: "View accounts",
    serverVersion: "Server version",
  };

  const request = useCallback(async <T,>(path: string, options: RequestInit = {}): Promise<T> => {
    const { data: { session }, error: sessionError } = await supabase.auth.getSession();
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
      const detail = payload && typeof payload.detail === "string" ? payload.detail : t.genericError;
      throw new Error(detail);
    }
    return payload as T;
  }, [supabase, t.genericError, t.noSession]);

  const loadData = useCallback(async () => {
    setLoading(true);
    setError("");
    try {
      const [catalogResult, connectionResult] = await Promise.all([
        request<ApiResponse<{ catalog: CatalogEntry[] }>>("/mcp/catalog"),
        request<ApiResponse<{ connections: MCPConnection[] }>>("/mcp/connections"),
      ]);
      setCatalog(catalogResult.catalog || []);
      setConnections(connectionResult.connections || []);
    } catch (err) {
      setError(err instanceof Error ? err.message : t.genericError);
    } finally {
      setLoading(false);
    }
  }, [request, t.genericError]);

  useEffect(() => {
    setLanguage(getLanguage());
  }, []);

  useEffect(() => {
    void loadData();
  }, [loadData]);

  function chooseCatalog(item: CatalogEntry) {
    setCustomServer(false);
    setForm({
      name: item.name,
      slug: item.slug,
      server_url: item.server_url,
      auth_type: item.auth_type,
      bearer_token: "",
    });
    setFormOpen(true);
    setError("");
    setSuccess("");
  }

  function openCustomForm() {
    setCustomServer(true);
    setForm(EMPTY_FORM);
    setFormOpen(true);
    setError("");
    setSuccess("");
  }

  function updateForm<K extends keyof FormState>(key: K, value: FormState[K]) {
    setForm((current) => ({ ...current, [key]: value }));
  }

  async function createConnection(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    setBusy("create");
    setError("");
    setSuccess("");
    try {
      const body = {
        name: form.name.trim(),
        slug: form.slug.trim() || slugify(form.name),
        server_url: form.server_url.trim(),
        auth_type: form.auth_type,
        ...(form.auth_type === "bearer" ? { bearer_token: form.bearer_token.trim() } : {}),
      };
      await request<ApiResponse<{ connection: MCPConnection }>>("/mcp/connections", {
        method: "POST",
        body: JSON.stringify(body),
      });
      setForm(EMPTY_FORM);
      setFormOpen(false);
      setSuccess(t.createSuccess);
      await loadData();
    } catch (err) {
      setError(err instanceof Error ? err.message : t.genericError);
    } finally {
      setBusy(null);
    }
  }

  async function loadTools(connectionId: string) {
    setLoadingTools(connectionId);
    setError("");
    try {
      const result = await request<ApiResponse<{
        tools: MCPTool[];
        approved_tools?: string[];
        approved_action_tools?: string[];
        direct_action_tools?: string[];
      }>>(`/mcp/connections/${connectionId}/tools`);
      const tools = result.tools || [];
      const approved = result.approved_tools || tools.filter((tool) => tool.risk === "read" && tool.approved).map((tool) => tool.name);
      const approvedActions = result.approved_action_tools || tools.filter((tool) => tool.risk !== "read" && tool.action_approved).map((tool) => tool.name);
      const directActions = result.direct_action_tools || tools.filter((tool) => tool.direct).map((tool) => tool.name);
      setToolsByConnection((current) => ({ ...current, [connectionId]: tools }));
      setSelectedByConnection((current) => ({ ...current, [connectionId]: approved }));
      setSelectedActionByConnection((current) => ({ ...current, [connectionId]: approvedActions }));
      setDirectActionByConnection((current) => ({ ...current, [connectionId]: directActions }));
    } catch (err) {
      setError(err instanceof Error ? err.message : t.genericError);
    } finally {
      setLoadingTools(null);
    }
  }

  async function testConnection(connectionId: string) {
    setBusy(`test:${connectionId}`);
    setError("");
    setSuccess("");
    try {
      await request<ApiResponse<{ success: boolean }>>(`/mcp/connections/${connectionId}/test`, {
        method: "POST",
      });
      await loadData();
      await loadTools(connectionId);
      setSuccess(t.testSuccess);
    } catch (err) {
      setError(err instanceof Error ? err.message : t.genericError);
      await loadData();
    } finally {
      setBusy(null);
    }
  }

  function toggleTool(connectionId: string, toolName: string, checked: boolean) {
    setSelectedByConnection((current) => {
      const selected = current[connectionId] || [];
      const next = checked
        ? Array.from(new Set([...selected, toolName]))
        : selected.filter((name) => name !== toolName);
      return { ...current, [connectionId]: next.slice(0, 60) };
    });
  }

  function toggleActionTool(connectionId: string, toolName: string, checked: boolean) {
    setSelectedActionByConnection((current) => {
      const selected = current[connectionId] || [];
      const next = checked
        ? Array.from(new Set([...selected, toolName]))
        : selected.filter((name) => name !== toolName);
      return { ...current, [connectionId]: next.slice(0, 60) };
    });
    if (!checked) {
      setDirectActionByConnection((current) => ({
        ...current,
        [connectionId]: (current[connectionId] || []).filter((name) => name !== toolName),
      }));
    }
  }

  function toggleDirectAction(connectionId: string, toolName: string, checked: boolean) {
    setDirectActionByConnection((current) => {
      const selected = current[connectionId] || [];
      const next = checked
        ? Array.from(new Set([...selected, toolName]))
        : selected.filter((name) => name !== toolName);
      return { ...current, [connectionId]: next.slice(0, 60) };
    });
  }

  async function saveApprovals(connectionId: string) {
    setBusy(`approve:${connectionId}`);
    setError("");
    setSuccess("");
    try {
      const approved_tools = (selectedByConnection[connectionId] || []).slice(0, 60);
      const approved_action_tools = (selectedActionByConnection[connectionId] || []).slice(0, 60);
      const direct_action_tools = (directActionByConnection[connectionId] || []).filter((name) => approved_action_tools.includes(name)).slice(0, 60);
      await request<ApiResponse<{
        approved_tools: string[];
        approved_action_tools: string[];
        direct_action_tools: string[];
      }>>(
        `/mcp/connections/${connectionId}/tools/approvals`,
        { method: "PUT", body: JSON.stringify({ approved_tools, approved_action_tools, direct_action_tools }) },
      );
      setSuccess(t.approvalSuccess);
      await loadData();
      await loadTools(connectionId);
    } catch (err) {
      setError(err instanceof Error ? err.message : t.genericError);
    } finally {
      setBusy(null);
    }
  }

  async function deleteConnection(connection: MCPConnection) {
    if (!window.confirm(t.deleteConfirm)) return;
    setBusy(`delete:${connection.id}`);
    setError("");
    setSuccess("");
    try {
      await request<ApiResponse<{ deleted: boolean }>>(`/mcp/connections/${connection.id}`, {
        method: "DELETE",
      });
      setToolsByConnection((current) => {
        const next = { ...current };
        delete next[connection.id];
        return next;
      });
      setSelectedByConnection((current) => {
        const next = { ...current };
        delete next[connection.id];
        return next;
      });
      setSelectedActionByConnection((current) => {
        const next = { ...current };
        delete next[connection.id];
        return next;
      });
      setDirectActionByConnection((current) => {
        const next = { ...current };
        delete next[connection.id];
        return next;
      });
      setSuccess(t.deleteSuccess);
      await loadData();
    } catch (err) {
      setError(err instanceof Error ? err.message : t.genericError);
    } finally {
      setBusy(null);
    }
  }

  const connectedCount = connections.filter((item) => item.status === "connected" || item.status === "connected_no_read_tools").length;

  return (
    <main className="min-h-dvh bg-background text-foreground oria-page-enter">
      <header className="border-b border-border/65 bg-background/95 backdrop-blur-md">
        <div className="mx-auto flex h-16 w-full max-w-5xl items-center justify-between px-5 sm:px-8">
          <Link href="/settings/plugins" className="inline-flex items-center gap-2 rounded-xl px-2.5 py-2 text-sm text-muted-strong transition hover:bg-surface-secondary">
            <ArrowLeft size={17} /> {t.back}
          </Link>
          <span className="text-sm font-semibold tracking-tight">Oria</span>
        </div>
      </header>

      <section className="mx-auto w-full max-w-4xl px-5 py-8 sm:px-8 sm:py-12">
        <p className="text-[11px] font-semibold tracking-[0.16em] text-muted">{t.eyebrow}</p>
        <div className="mt-2 flex flex-wrap items-start justify-between gap-4">
          <div>
            <h1 className="text-3xl font-semibold tracking-[-0.035em] sm:text-4xl">{t.title}</h1>
            <p className="mt-2 max-w-2xl text-sm leading-7 text-muted">{t.intro}</p>
          </div>
          <div className="rounded-2xl border border-border bg-surface-secondary/70 px-4 py-3 text-xs">
            <div className="font-semibold">{connectedCount} / {connections.length}</div>
            <div className="mt-1 text-muted">{language === "fr" ? "connexions actives" : "active connections"}</div>
          </div>
        </div>

        <div className="mt-5 grid gap-2 sm:grid-cols-3">
          <div className="rounded-2xl border border-border/70 bg-surface/60 p-3">
            <p className="text-[10px] font-semibold tracking-[0.12em] text-muted">{language === "fr" ? "ÉTAPE 1" : "STEP 1"}</p>
            <p className="mt-1 text-xs font-semibold">{language === "fr" ? "Reliez vos comptes" : "Link your accounts"}</p>
            <p className="mt-1 text-[11px] leading-5 text-muted">{language === "fr" ? "Google, GitHub et services natifs." : "Google, GitHub and native services."}</p>
          </div>
          <div className="rounded-2xl border border-border/70 bg-surface/60 p-3">
            <p className="text-[10px] font-semibold tracking-[0.12em] text-muted">{language === "fr" ? "ÉTAPE 2" : "STEP 2"}</p>
            <p className="mt-1 text-xs font-semibold">{language === "fr" ? "Ajoutez un service" : "Add a service"}</p>
            <p className="mt-1 text-[11px] leading-5 text-muted">{language === "fr" ? "Choisissez le catalogue ou votre serveur MCP." : "Choose the catalog or your own MCP server."}</p>
          </div>
          <div className="rounded-2xl border border-border/70 bg-surface/60 p-3">
            <p className="text-[10px] font-semibold tracking-[0.12em] text-muted">{language === "fr" ? "ÉTAPE 3" : "STEP 3"}</p>
            <p className="mt-1 text-xs font-semibold">{language === "fr" ? "Testez et autorisez" : "Test and approve"}</p>
            <p className="mt-1 text-[11px] leading-5 text-muted">{language === "fr" ? "ORIA découvre les outils ; vous choisissez ceux qui sont activés." : "ORIA discovers tools; you choose which ones are enabled."}</p>
          </div>
        </div>

        <div className="mt-6 flex items-start gap-3 rounded-2xl border border-border/75 bg-surface-secondary/50 p-4">
          <ShieldCheck size={19} className="mt-0.5 shrink-0 text-muted-strong" />
          <p className="text-xs leading-6 text-muted-strong">{t.security}</p>
        </div>

        <PluginAccountsPanel />

        {error ? (
          <div role="alert" className="mt-5 flex items-start gap-2 rounded-xl border border-red-500/30 bg-red-500/5 p-3 text-sm text-red-600 dark:text-red-300">
            <CircleAlert size={17} className="mt-0.5 shrink-0" />
            <span>{error}</span>
            <button type="button" aria-label="Close" onClick={() => setError("")} className="ml-auto rounded-lg p-0.5"><X size={15} /></button>
          </div>
        ) : null}
        {success ? (
          <div role="status" className="mt-5 flex items-center gap-2 rounded-xl border border-border bg-surface-secondary p-3 text-sm">
            <Check size={17} /> <span>{success}</span>
          </div>
        ) : null}

        <section className="mt-9">
          <div className="flex flex-wrap items-end justify-between gap-3">
            <div>
              <h2 className="text-lg font-semibold">{t.catalog}</h2>
              <p className="mt-1 text-xs leading-6 text-muted">{t.catalogInfo}</p>
            </div>
            <button type="button" onClick={openCustomForm} className="inline-flex items-center gap-2 rounded-xl border border-border px-3.5 py-2.5 text-xs font-semibold transition hover:bg-surface-secondary">
              <Plus size={15} /> {t.custom}
            </button>
          </div>

          {loading ? (
            <div className="mt-5 flex items-center gap-2 py-6 text-sm text-muted"><Loader2 size={17} className="animate-spin" />{t.loading}</div>
          ) : (
            <div className="mt-4 grid gap-3 sm:grid-cols-2">
              {catalog.map((item) => (
                <article key={item.id} className="rounded-2xl border border-border/80 bg-surface/70 p-4">
                  <div className="flex items-start gap-3">
                    <div className="flex h-10 w-10 shrink-0 items-center justify-center rounded-xl border border-border/70 bg-surface-secondary"><PlugZap size={18} /></div>
                    <div className="min-w-0 flex-1">
                      <div className="flex flex-wrap items-center gap-2">
                        <h3 className="text-sm font-semibold">{item.name}</h3>
                        {item.vendor ? <span className="text-[10px] text-muted">{item.vendor}</span> : null}
                        {item.auth_type === "google_oauth" ? <span className="rounded-full bg-surface-secondary px-2 py-0.5 text-[10px] text-muted">{language === "fr" ? "Compte Google" : "Google account"}</span> : null}
                        {item.auth_type === "github_oauth" ? <span className="rounded-full bg-surface-secondary px-2 py-0.5 text-[10px] text-muted">{language === "fr" ? "Compte GitHub" : "GitHub account"}</span> : null}
                      </div>
                      <p className="mt-1 text-xs leading-5 text-muted">{item.description}</p>
                      <p className="mt-2 break-all font-mono text-[10px] text-muted">{item.server_url}</p>
                    </div>
                  </div>
                  <button type="button" onClick={() => chooseCatalog(item)} className="mt-4 inline-flex items-center gap-1.5 rounded-xl bg-foreground px-3.5 py-2.5 text-xs font-semibold text-background transition hover:opacity-90">
                    <Plus size={14} /> {t.add}
                  </button>
                </article>
              ))}
            </div>
          )}
        </section>

        {formOpen ? (
          <section className="mt-6 rounded-3xl border border-border/80 bg-surface/80 p-5 shadow-sm sm:p-6">
            <div className="flex items-start justify-between gap-3">
              <div>
                <h2 className="text-base font-semibold">{t.formTitle}</h2>
                {customServer ? <p className="mt-1 text-xs leading-5 text-muted">{t.customInfo}</p> : null}
              </div>
              <button type="button" onClick={() => setFormOpen(false)} aria-label={t.cancel} className="rounded-lg p-2 text-muted hover:bg-surface-secondary"><X size={16} /></button>
            </div>
            <form onSubmit={createConnection} className="mt-5 space-y-4">
              <div className="grid gap-4 sm:grid-cols-2">
                <label className="block text-xs font-medium">
                  {t.name}
                  <input required minLength={2} maxLength={80} value={form.name} onChange={(event) => {
                    const name = event.target.value;
                    setForm((current) => ({ ...current, name, slug: customServer ? slugify(name) : current.slug }));
                  }} className="mt-2 h-11 w-full rounded-xl border border-border bg-background px-3.5 text-sm outline-none focus:border-border-strong" />
                </label>
                <label className="block text-xs font-medium">
                  {t.slug}
                  <input required minLength={1} maxLength={48} pattern="[a-z0-9]([a-z0-9-]{0,46}[a-z0-9])?" value={form.slug} onChange={(event) => updateForm("slug", event.target.value)} className="mt-2 h-11 w-full rounded-xl border border-border bg-background px-3.5 text-sm outline-none focus:border-border-strong" />
                </label>
              </div>
              <label className="block text-xs font-medium">
                {t.url}
                <input required type="url" minLength={12} maxLength={1000} value={form.server_url} onChange={(event) => updateForm("server_url", event.target.value)} placeholder="https://mcp.example.org/mcp" className="mt-2 h-11 w-full rounded-xl border border-border bg-background px-3.5 text-sm outline-none focus:border-border-strong" />
              </label>
              <div className="grid gap-4 sm:grid-cols-2">
                <label className="block text-xs font-medium">
                  {t.auth}
                  <select value={form.auth_type} onChange={(event) => updateForm("auth_type", event.target.value as AuthType)} className="mt-2 h-11 w-full rounded-xl border border-border bg-background px-3.5 text-sm outline-none focus:border-border-strong">
                    <option value="none">{t.noAuth}</option>
                    <option value="bearer">{t.bearer}</option>
                    {!customServer ? <option value="google_oauth">{t.google}</option> : null}
                    {!customServer ? <option value="github_oauth">{t.github}</option> : null}
                  </select>
                </label>
                {form.auth_type === "bearer" ? (
                  <label className="block text-xs font-medium">
                    {t.token}
                    <input required type="password" autoComplete="new-password" minLength={20} maxLength={4096} value={form.bearer_token} onChange={(event) => updateForm("bearer_token", event.target.value)} placeholder={t.tokenPlaceholder} className="mt-2 h-11 w-full rounded-xl border border-border bg-background px-3.5 text-sm outline-none focus:border-border-strong" />
                  </label>
                ) : null}
              </div>
              {form.auth_type === "bearer" ? <p className="text-[11px] leading-5 text-muted">{t.tokenInfo}</p> : null}
              {form.auth_type === "google_oauth" || form.auth_type === "github_oauth" ? (
                <div className="rounded-xl border border-border bg-surface-secondary/60 p-3 text-xs text-muted">{t.oauthInfo} <Link href="#oria-accounts" className="ml-1 inline-flex items-center gap-1 font-semibold text-foreground underline underline-offset-2">{t.openPlugins}<ExternalLink size={12} /></Link></div>
              ) : null}
              <div className="flex flex-wrap gap-2 pt-1">
                <button type="submit" disabled={busy === "create"} className="inline-flex items-center gap-2 rounded-xl bg-foreground px-4 py-2.5 text-xs font-semibold text-background disabled:opacity-50">
                  {busy === "create" ? <Loader2 size={14} className="animate-spin" /> : <Check size={14} />} {busy === "create" ? t.creating : t.create}
                </button>
                <button type="button" onClick={() => setFormOpen(false)} className="rounded-xl border border-border px-4 py-2.5 text-xs">{t.cancel}</button>
              </div>
            </form>
          </section>
        ) : null}

        <section className="mt-10">
          <div className="flex flex-wrap items-end justify-between gap-3">
            <div>
              <h2 className="text-lg font-semibold">{t.connections}</h2>
              <p className="mt-1 text-xs leading-6 text-muted">{t.connectionsInfo}</p>
            </div>
            <button type="button" onClick={() => void loadData()} disabled={loading} className="inline-flex items-center gap-1.5 rounded-xl border border-border px-3 py-2 text-xs font-medium hover:bg-surface-secondary disabled:opacity-50">
              {loading ? <Loader2 size={14} className="animate-spin" /> : <RefreshCw size={14} />} {t.refresh}
            </button>
          </div>

          {loading ? null : connections.length === 0 ? (
            <div className="mt-4 rounded-2xl border border-dashed border-border p-6 text-center text-sm text-muted">{t.empty}</div>
          ) : (
            <div className="mt-4 space-y-4">
              {connections.map((connection) => {
                const tools = toolsByConnection[connection.id];
                const selected = selectedByConnection[connection.id] || [];
                const selectedActions = selectedActionByConnection[connection.id] || [];
                const selectedDirectActions = directActionByConnection[connection.id] || [];
                const isTesting = busy === `test:${connection.id}`;
                const isApproving = busy === `approve:${connection.id}`;
                const isDeleting = busy === `delete:${connection.id}`;
                const serverName = typeof connection.server_info?.name === "string" ? connection.server_info.name : "";
                const serverVersion = typeof connection.server_info?.version === "string" ? connection.server_info.version : "";
                return (
                  <article key={connection.id} className="rounded-3xl border border-border/80 bg-surface/70 p-5 shadow-sm sm:p-6">
                    <div className="flex flex-wrap items-start justify-between gap-4">
                      <div className="min-w-0 flex-1">
                        <div className="flex flex-wrap items-center gap-2">
                          <h3 className="text-base font-semibold">{connection.name}</h3>
                          <span className={`rounded-full px-2.5 py-1 text-[10px] font-semibold ${connection.status === "connected" ? "bg-emerald-500/10 text-emerald-700 dark:text-emerald-300" : "bg-surface-secondary text-muted-strong"}`}>
                            {messageForStatus(connection.status, language)}
                          </span>
                        </div>
                        <p className="mt-1 text-xs text-muted">{connection.slug} · {connection.auth_type}</p>
                        <p className="mt-2 break-all font-mono text-[11px] text-muted">{connection.server_url}</p>
                        {serverName ? <p className="mt-2 text-xs text-muted">{serverName}{serverVersion ? ` · ${t.serverVersion} ${serverVersion}` : ""}</p> : null}
                        <div className="mt-3 flex flex-wrap gap-3 text-[11px] text-muted">
                          <span className="inline-flex items-center gap-1"><Wrench size={12} /> {connection.tool_count || 0} {t.toolsCount}</span>
                          <span className="inline-flex items-center gap-1"><ShieldCheck size={12} /> {connection.approved_tool_count || 0} {t.approvedCount}</span>
                        </div>
                      </div>
                      <div className="flex flex-wrap gap-2">
                        <button type="button" disabled={isTesting || isDeleting} onClick={() => void testConnection(connection.id)} className="inline-flex items-center gap-1.5 rounded-xl bg-foreground px-3.5 py-2.5 text-xs font-semibold text-background disabled:opacity-50">
                          {isTesting ? <Loader2 size={14} className="animate-spin" /> : <RefreshCw size={14} />} {isTesting ? t.testing : t.test}
                        </button>
                        <button type="button" disabled={isDeleting || isTesting} onClick={() => void deleteConnection(connection)} className="inline-flex items-center gap-1.5 rounded-xl border border-border px-3 py-2.5 text-xs text-muted hover:bg-surface-secondary hover:text-foreground disabled:opacity-50">
                          {isDeleting ? <Loader2 size={14} className="animate-spin" /> : <Trash2 size={14} />} {t.delete}
                        </button>
                      </div>
                    </div>

                    {connection.status === "connected" || connection.status === "connected_no_read_tools" ? (
                      <div className="mt-5 border-t border-border/70 pt-4">
                        <button type="button" disabled={loadingTools === connection.id} onClick={() => tools ? setToolsByConnection((current) => { const next = { ...current }; delete next[connection.id]; return next; }) : void loadTools(connection.id)} className="inline-flex items-center gap-2 text-xs font-semibold text-foreground hover:underline disabled:opacity-50">
                          {loadingTools === connection.id ? <Loader2 size={14} className="animate-spin" /> : <Wrench size={14} />}
                          {tools ? t.hideTools : t.showTools}
                          {!tools ? <ChevronRight size={13} /> : null}
                        </button>

                        {tools ? (
                          <div className="mt-4 space-y-3">
                            <div className="rounded-xl border border-border bg-surface-secondary/50 p-3 text-[11px] leading-5 text-muted">{t.toolsHint} {t.actionToolsHint}</div>
                            {tools.length === 0 ? <p className="rounded-xl border border-dashed border-border p-4 text-xs text-muted">{t.noTools}</p> : (
                              <div className="space-y-4">
                                <div className="space-y-2">
                                  <h4 className="text-xs font-semibold">{t.readsSection}</h4>
                                  {tools.filter((tool) => (tool.risk || (tool.read_only ? "read" : "unknown")) === "read").map((tool) => {
                                    const checked = selected.includes(tool.name);
                                    return (
                                      <label key={tool.name} className="flex cursor-pointer items-start gap-3 rounded-xl border border-border/80 p-3 transition hover:bg-surface-secondary/50">
                                        <input type="checkbox" checked={checked} onChange={(event) => toggleTool(connection.id, tool.name, event.target.checked)} className="mt-1 h-4 w-4 accent-current" />
                                        <span className="min-w-0 flex-1">
                                          <span className="flex flex-wrap items-center gap-2 text-xs font-semibold">
                                            {tool.title || tool.name}
                                            <span className="rounded-full bg-surface-secondary px-2 py-0.5 text-[9px] font-medium text-muted">{t.readLabel}</span>
                                            <span className="text-[10px] font-normal text-muted">{checked ? t.approved : t.notApproved}</span>
                                          </span>
                                          <span className="mt-1 block break-all font-mono text-[10px] text-muted">{tool.name}</span>
                                          {tool.description ? <span className="mt-1 block text-[11px] leading-5 text-muted">{tool.description}</span> : null}
                                        </span>
                                      </label>
                                    );
                                  })}
                                </div>
                                <div className="space-y-2">
                                  <h4 className="text-xs font-semibold">{t.actionsSection}</h4>
                                  {tools.filter((tool) => (tool.risk || (tool.read_only ? "read" : "unknown")) !== "read").map((tool) => {
                                    const risk = tool.risk || "unknown";
                                    const checked = selectedActions.includes(tool.name);
                                    const directChecked = selectedDirectActions.includes(tool.name);
                                    const riskLabel = risk === "write" ? t.writeLabel : risk === "sensitive" ? t.sensitiveLabel : t.unknownLabel;
                                    return (
                                      <div key={tool.name} className="rounded-xl border border-border/80 p-3 transition hover:bg-surface-secondary/50">
                                        <label className="flex cursor-pointer items-start gap-3">
                                          <input type="checkbox" checked={checked} onChange={(event) => toggleActionTool(connection.id, tool.name, event.target.checked)} className="mt-1 h-4 w-4 accent-current" />
                                          <span className="min-w-0 flex-1">
                                            <span className="flex flex-wrap items-center gap-2 text-xs font-semibold">
                                              {tool.title || tool.name}
                                              <span className="rounded-full bg-surface-secondary px-2 py-0.5 text-[9px] font-medium text-muted">{riskLabel}</span>
                                              <span className="text-[10px] font-normal text-muted">{checked ? t.approved : t.notApproved}</span>
                                            </span>
                                            <span className="mt-1 block break-all font-mono text-[10px] text-muted">{tool.name}</span>
                                            {tool.description ? <span className="mt-1 block text-[11px] leading-5 text-muted">{tool.description}</span> : null}
                                          </span>
                                        </label>
                                        {risk === "write" && checked ? (
                                          <label className="mt-3 ml-7 flex cursor-pointer items-start gap-2 text-[11px] leading-5 text-muted-strong">
                                            <input type="checkbox" checked={directChecked} onChange={(event) => toggleDirectAction(connection.id, tool.name, event.target.checked)} className="mt-1 h-4 w-4 accent-current" />
                                            <span>
                                              <span className="block font-semibold">{t.directLabel}</span>
                                              <span>{t.directNote}</span>
                                            </span>
                                          </label>
                                        ) : null}
                                      </div>
                                    );
                                  })}
                                </div>
                              </div>
                            )}
                            <div className="flex flex-wrap items-center justify-between gap-3 pt-1">
                              <span className="text-[11px] text-muted">
                                {selected.length + selectedActions.length} / 60 · {selectedDirectActions.length} {language === "fr" ? "en direct" : "direct"}
                              </span>
                              <button type="button" disabled={isApproving || tools.length === 0 || selected.length + selectedActions.length > 60} onClick={() => void saveApprovals(connection.id)} className="inline-flex items-center gap-2 rounded-xl bg-foreground px-3.5 py-2.5 text-xs font-semibold text-background disabled:opacity-50">
                                {isApproving ? <Loader2 size={14} className="animate-spin" /> : <Save size={14} />} {isApproving ? t.saving : t.approve}
                              </button>
                            </div>
                          </div>
                        ) : null}
                      </div>
                    ) : (
                      <p className="mt-4 inline-flex items-center gap-2 border-t border-border/70 pt-4 text-[11px] leading-5 text-muted"><Clock3 size={13} /> {language === "fr" ? "Testez cette connexion pour découvrir les outils disponibles." : "Test this connection to discover available tools."}</p>
                    )}
                  </article>
                );
              })}
            </div>
          )}
        </section>

        <div className="mt-8 flex flex-wrap gap-2 border-t border-border/70 pt-5">
          <Link href="/settings/plugins" className="inline-flex items-center gap-1.5 text-xs font-medium text-muted hover:text-foreground"><ArrowLeft size={14} /> {t.back}</Link>
          <Link href="/chat" className="inline-flex items-center gap-1.5 text-xs font-medium text-muted hover:text-foreground">{language === "fr" ? "Retour au chat" : "Back to chat"} <ChevronRight size={14} /></Link>
        </div>
      </section>
    </main>
  );
}
