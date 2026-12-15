"use client";

import { useCallback, useEffect, useMemo, useState } from "react";
import {
  AlertCircle,
  Check,
  CheckCircle2,
  Clock3,
  Database,
  GitBranch,
  Mail,
  RefreshCw,
  Server,
  ShieldCheck,
  X,
} from "lucide-react";
import { createClient } from "@/lib/supabase/client";

type Language = "fr" | "en";
type Provider = "google" | "github" | "supabase" | "render" | "mcp";
type ActionStatus = "pending" | "approved" | "executing" | "uncertain";

type PendingAction = {
  id: string;
  provider: Provider;
  action_name: string;
  status: ActionStatus;
  created_at: string | null;
  expires_at: string;
  approved_at?: string | null;
  preview: Record<string, unknown>;
};

type ApiPayload<T> = T & { success: boolean };

const API_URL =
  process.env.NEXT_PUBLIC_API_URL?.replace(/\/$/, "") ||
  "https://lbv-connect-api.onrender.com";

const PROVIDERS: Record<Provider, { fr: string; en: string; icon: typeof Mail }> = {
  google: { fr: "Gmail", en: "Gmail", icon: Mail },
  github: { fr: "GitHub", en: "GitHub", icon: GitBranch },
  supabase: { fr: "Supabase", en: "Supabase", icon: Database },
  render: { fr: "Render", en: "Render", icon: Server },
  mcp: { fr: "Serveur MCP", en: "MCP server", icon: Server },
};

const ACTION_LABELS: Record<string, { fr: string; en: string }> = {
  "gmail.send_email": { fr: "Envoyer un e-mail", en: "Send an email" },
  "github.push_branch_changes": { fr: "Publier des modifications GitHub", en: "Publish GitHub changes" },
  "github.create_pull_request": { fr: "Ouvrir une Pull Request", en: "Open a pull request" },
  "supabase.execute_ddl": { fr: "Modifier la structure Supabase", en: "Change Supabase schema" },
  "render.deploy_service": { fr: "Déployer un service Render", en: "Deploy a Render service" },
  "mcp.execute_tool": { fr: "Exécuter une action sur un serveur MCP", en: "Run an action on an MCP server" },
};

const ACTION_CONFIRM_LABELS: Record<string, { fr: string; en: string }> = {
  "gmail.send_email": { fr: "Confirmer et envoyer", en: "Confirm and send" },
  "github.push_branch_changes": { fr: "Confirmer et publier", en: "Confirm and publish" },
  "github.create_pull_request": { fr: "Confirmer et ouvrir la Pull Request", en: "Confirm and open pull request" },
  "supabase.execute_ddl": { fr: "Confirmer l'exécution SQL", en: "Confirm SQL execution" },
  "render.deploy_service": { fr: "Confirmer le déploiement", en: "Confirm deployment" },
  "mcp.execute_tool": { fr: "Confirmer et exécuter", en: "Confirm and execute" },
};

const FIELD_LABELS: Record<string, { fr: string; en: string }> = {
  title: { fr: "Titre", en: "Title" },
  to: { fr: "Destinataire", en: "Recipient" },
  recipient: { fr: "Destinataire", en: "Recipient" },
  email: { fr: "Adresse e-mail", en: "Email address" },
  cc: { fr: "Copie", en: "CC" },
  bcc: { fr: "Copie cachée", en: "BCC" },
  subject: { fr: "Objet", en: "Subject" },
  body: { fr: "Contenu", en: "Body" },
  message: { fr: "Message", en: "Message" },
  repository: { fr: "Dépôt", en: "Repository" },
  project: { fr: "Projet", en: "Project" },
  project_ref: { fr: "Référence du projet", en: "Project reference" },
  service: { fr: "Service", en: "Service" },
  service_id: { fr: "Identifiant du service", en: "Service ID" },
  environment: { fr: "Environnement", en: "Environment" },
  branch: { fr: "Branche", en: "Branch" },
  base_branch: { fr: "Branche cible", en: "Base branch" },
  new_branch: { fr: "Nouvelle branche", en: "New branch" },
  head_branch: { fr: "Branche source", en: "Head branch" },
  commit_id: { fr: "Commit à déployer", en: "Commit to deploy" },
  commit_sha: { fr: "Commit", en: "Commit" },
  commit_message: { fr: "Message du commit", en: "Commit message" },
  pull_request_title: { fr: "Titre de la Pull Request", en: "Pull request title" },
  operation: { fr: "Opération", en: "Operation" },
  files: { fr: "Fichiers et contenus", en: "Files and contents" },
  query: { fr: "Requête SQL", en: "SQL query" },
  description: { fr: "Description", en: "Description" },
};

function previewText(value: unknown): string {
  if (value === null || value === undefined) return "—";
  if (typeof value === "string") return value;
  if (typeof value === "number" || typeof value === "boolean") return String(value);
  if (Array.isArray(value)) {
    return value.map((item) => previewText(item)).join(", ");
  }
  try {
    return JSON.stringify(value, null, 2);
  } catch {
    return "[Donnée non affichable]";
  }
}

function formatDate(value: string | null | undefined, language: Language): string {
  if (!value) return "";
  const date = new Date(value);
  if (!Number.isFinite(date.getTime())) return "";
  return new Intl.DateTimeFormat(language === "fr" ? "fr-FR" : "en-GB", {
    timeZone: "Africa/Libreville",
    dateStyle: "medium",
    timeStyle: "short",
  }).format(date);
}

export default function OriaPluginActionApprovals({
  language = "fr",
}: {
  language?: Language;
}) {
  const supabase = useMemo(() => createClient(), []);
  const [actions, setActions] = useState<PendingAction[]>([]);
  const [loading, setLoading] = useState(true);
  const [busyActionId, setBusyActionId] = useState<string | null>(null);
  const [notice, setNotice] = useState("");
  const [fault, setFault] = useState("");

  const request = useCallback(async <T,>(path: string, options: RequestInit = {}): Promise<T> => {
    const { data: { session }, error: sessionError } = await supabase.auth.getSession();
    if (sessionError || !session?.user?.id || !session.access_token) {
      throw new Error(language === "fr" ? "Session ORIA expirée." : "Your ORIA session has expired.");
    }

    const headers = new Headers(options.headers);
    headers.set("user-id", session.user.id);
    headers.set("authorization", `Bearer ${session.access_token}`);
    if (options.body && !(options.body instanceof FormData)) {
      headers.set("Content-Type", "application/json");
    }

    const response = await fetch(`${API_URL}${path}`, {
      ...options,
      headers,
      cache: "no-store",
    });
    const payload = await response.json().catch(() => null);
    if (!response.ok) {
      throw new Error(
        payload && typeof payload.detail === "string"
          ? payload.detail
          : language === "fr"
            ? "Impossible de charger les confirmations."
            : "Unable to load pending approvals.",
      );
    }
    return payload as T;
  }, [language, supabase]);

  const loadActions = useCallback(async (silent = false) => {
    if (!silent) setLoading(true);
    try {
      const result = await request<ApiPayload<{ actions: PendingAction[] }>>(
        "/plugins/actions/pending",
      );
      setActions(Array.isArray(result.actions) ? result.actions : []);
      setFault("");
    } catch (error) {
      setFault(error instanceof Error ? error.message : "");
    } finally {
      if (!silent) setLoading(false);
    }
  }, [request]);

  useEffect(() => {
    let active = true;
    const load = async (silent = false) => {
      if (!silent) setLoading(true);
      try {
        const result = await request<ApiPayload<{ actions: PendingAction[] }>>(
          "/plugins/actions/pending",
        );
        if (active) {
          setActions(Array.isArray(result.actions) ? result.actions : []);
          setFault("");
        }
      } catch (error) {
        if (active) setFault(error instanceof Error ? error.message : "");
      } finally {
        if (active && !silent) setLoading(false);
      }
    };

    void load();
    const interval = window.setInterval(() => void load(true), 20_000);
    const onFocus = () => void load(true);
    window.addEventListener("focus", onFocus);
    return () => {
      active = false;
      window.clearInterval(interval);
      window.removeEventListener("focus", onFocus);
    };
  }, [request]);

  const confirm = async (action: PendingAction) => {
    if (busyActionId) return;
    setBusyActionId(action.id);
    setFault("");
    setNotice("");
    try {
      const result = await request<ApiPayload<{
        action: PendingAction;
        execution: string;
        result?: {
          provider_message_id?: string;
          branch?: string;
          commit_sha?: string;
          files_count?: number;
          pull_request_number?: number;
          url?: string;
          project_ref?: string;
          operation?: string;
          service_id?: string;
          deploy_id?: string;
          status?: string;
        };
      }>>(
        `/plugins/actions/${encodeURIComponent(action.id)}/confirm`,
        { method: "POST" },
      );
      setActions((current) => current.filter((item) => item.id !== action.id));
      const execution = result.result || {};
      const reference = execution.url || execution.commit_sha || execution.deploy_id || "";
      const noticeByAction: Record<string, { fr: string; en: string }> = {
        "gmail.send_email": { fr: "E-mail envoyé via Gmail.", en: "Email sent through Gmail." },
        "github.push_branch_changes": { fr: `Branche GitHub ${execution.branch || ""} créée avec ${execution.files_count || 0} fichier(s).`, en: `GitHub branch ${execution.branch || ""} created with ${execution.files_count || 0} file(s).` },
        "github.create_pull_request": { fr: `Pull Request #${execution.pull_request_number || ""} ouverte.`, en: `Pull request #${execution.pull_request_number || ""} opened.` },
        "supabase.execute_ddl": { fr: "Modification de structure Supabase exécutée.", en: "Supabase schema change executed." },
        "render.deploy_service": { fr: `Déploiement Render lancé : ${execution.deploy_id || ""}.`, en: `Render deployment started: ${execution.deploy_id || ""}.` },
      };
      const defaultNotice = language === "fr" ? "Action exécutée." : "Action executed.";
      const actionNotice = noticeByAction[action.action_name]?.[language] || defaultNotice;
      setNotice(reference ? `${actionNotice} ${reference}` : actionNotice);
    } catch (error) {
      setFault(error instanceof Error ? error.message : (language === "fr" ? "Confirmation impossible." : "Unable to confirm."));
      await loadActions(true);
    } finally {
      setBusyActionId(null);
    }
  };

  const cancel = async (action: PendingAction) => {
    if (busyActionId) return;
    setBusyActionId(action.id);
    setFault("");
    setNotice("");
    try {
      await request<ApiPayload<{ cancelled: boolean }>>(
        `/plugins/actions/${encodeURIComponent(action.id)}/cancel`,
        { method: "POST" },
      );
      setActions((current) => current.filter((item) => item.id !== action.id));
    } catch (error) {
      setFault(error instanceof Error ? error.message : (language === "fr" ? "Annulation impossible." : "Unable to cancel."));
      await loadActions(true);
    } finally {
      setBusyActionId(null);
    }
  };

  if (loading && actions.length === 0) return null;
  if (!loading && actions.length === 0 && !fault) return null;
  if (actions.length === 0 && fault) return null;

  const pendingCount = actions.filter((action) => action.status === "pending").length;
  const copy = language === "fr"
    ? {
        heading: "Actions à confirmer",
        count: (n: number) => `${n} en attente`,
        approved: "Autorisation enregistrée",
        pending: "En attente de ton accord",
        executing: "Exécution en cours",
        uncertain: "Résultat à vérifier",
        expires: "Expire le",
        confirm: "Confirmer",
        cancel: "Annuler",
        refresh: "Actualiser",
        secureNote: "Vérifie les détails. Une action en attente ne s'exécute qu'après ta confirmation.",
        approvedNote: "Cette action a été autorisée, mais n’a pas encore été exécutée.",
        executingNote: "ORIA traite l’envoi. Ne relance pas cette action pendant la vérification.",
        uncertainNote: "Le service distant n'a pas confirmé le résultat. Vérifie son état avant de relancer cette opération ; ORIA ne la relancera pas automatiquement.",
      }
    : {
        heading: "Actions awaiting approval",
        count: (n: number) => `${n} pending`,
        approved: "Approval recorded",
        pending: "Waiting for your approval",
        executing: "Executing",
        uncertain: "Outcome needs review",
        expires: "Expires",
        confirm: "Confirm",
        cancel: "Cancel",
        refresh: "Refresh",
        secureNote: "Review the details. A pending action runs only after you explicitly confirm it.",
        approvedNote: "This action was approved but has not yet been executed.",
        executingNote: "ORIA is processing this send. Do not submit the same action again while it is being checked.",
        uncertainNote: "The remote service did not confirm the outcome. Check its state before retrying; ORIA will not automatically repeat this operation.",
      };

  return (
    <section aria-label={copy.heading} className="mx-auto mb-5 w-full max-w-3xl rounded-2xl border border-border bg-surface p-4 shadow-sm sm:p-5">
      <div className="flex items-center justify-between gap-3">
        <div className="flex min-w-0 items-center gap-2.5">
          <div className="flex h-9 w-9 shrink-0 items-center justify-center rounded-xl border border-border bg-surface-secondary">
            <ShieldCheck size={18} />
          </div>
          <div className="min-w-0">
            <h2 className="text-sm font-semibold">{copy.heading}</h2>
            <p className="text-xs text-muted">{copy.count(pendingCount)}</p>
          </div>
        </div>
        <button
          type="button"
          onClick={() => void loadActions()}
          disabled={loading}
          aria-label={copy.refresh}
          title={copy.refresh}
          className="rounded-lg border border-border p-2 text-muted transition hover:bg-surface-secondary hover:text-foreground disabled:opacity-50"
        >
          <RefreshCw size={15} className={loading ? "animate-spin" : ""} />
        </button>
      </div>

      <p className="mt-3 flex items-start gap-2 rounded-xl bg-surface-secondary/60 p-3 text-xs leading-5 text-muted-strong">
        <AlertCircle size={15} className="mt-0.5 shrink-0" />
        <span>{copy.secureNote}</span>
      </p>

      {fault ? (
        <p role="alert" className="mt-3 rounded-xl border border-red-500/30 bg-red-500/5 p-3 text-xs text-red-600 dark:text-red-300">{fault}</p>
      ) : null}
      {notice ? (
        <p role="status" className="mt-3 rounded-xl border border-border bg-surface-secondary p-3 text-xs leading-5 text-muted-strong">{notice}</p>
      ) : null}

      <div className="mt-3 space-y-3">
        {actions.map((action) => {
          const provider = PROVIDERS[action.provider];
          const ProviderIcon = provider?.icon || ShieldCheck;
          const title = ACTION_LABELS[action.action_name]?.[language] || action.action_name;
          const previewTitle = typeof action.preview?.title === "string" ? action.preview.title : title;
          const providerLabel =
            action.provider === "mcp" && typeof action.preview?.connection === "string"
              ? `MCP · ${action.preview.connection}`
              : provider?.[language] || action.provider;
          const previewEntries = Object.entries(action.preview || {})
            .filter(([key, value]) => key !== "title" && value !== null && value !== undefined)
            .slice(0, 12);
          const approved = action.status === "approved";
          const executing = action.status === "executing";
          const uncertain = action.status === "uncertain";
          const locked = approved || executing || uncertain;
          const busy = busyActionId === action.id;

          return (
            <article key={action.id} className="rounded-xl border border-border/80 bg-background p-3.5 sm:p-4">
              <div className="flex items-start gap-3">
                <div className="flex h-9 w-9 shrink-0 items-center justify-center rounded-xl bg-surface-secondary">
                  <ProviderIcon size={17} />
                </div>
                <div className="min-w-0 flex-1">
                  <div className="flex flex-wrap items-center gap-2">
                    <h3 className="text-sm font-semibold">{previewTitle}</h3>
                    <span className="rounded-full border border-border px-2 py-0.5 text-[10px] font-medium text-muted">
                      {providerLabel}
                    </span>
                    <span className="ml-auto inline-flex items-center gap-1 text-[10px] font-medium text-muted">
                      {locked ? <CheckCircle2 size={13} /> : <Clock3 size={13} />}
                      {executing ? copy.executing : uncertain ? copy.uncertain : approved ? copy.approved : copy.pending}
                    </span>
                  </div>

                  {previewEntries.length > 0 ? (
                    <dl className="mt-3 space-y-2">
                      {previewEntries.map(([key, value]) => {
                        const label = FIELD_LABELS[key]?.[language] || key.replace(/[_-]/g, " ");
                        const text = previewText(value);
                        const longText = text.length > 180 || /body|message|description|query|content/i.test(key);
                        return (
                          <div key={key} className="min-w-0">
                            <dt className="text-[11px] font-semibold text-muted">{label}</dt>
                            {longText ? (
                              <dd className="mt-1 max-h-40 overflow-auto whitespace-pre-wrap break-words rounded-lg bg-surface-secondary/60 p-2.5 text-xs leading-5 text-foreground">{text.slice(0, 64_000)}</dd>
                            ) : (
                              <dd className="mt-0.5 break-words text-xs leading-5 text-foreground">{text.slice(0, 2_000)}</dd>
                            )}
                          </div>
                        );
                      })}
                    </dl>
                  ) : null}

                  <p className="mt-3 text-[11px] text-muted">
                    {copy.expires} {formatDate(action.expires_at, language)}
                  </p>

                  {uncertain ? (
                    <p role="alert" className="mt-2 flex items-start gap-2 rounded-lg bg-amber-500/10 p-2.5 text-xs leading-5 text-amber-800 dark:text-amber-200">
                      <AlertCircle size={14} className="mt-0.5 shrink-0" />
                      {copy.uncertainNote}
                    </p>
                  ) : executing ? (
                    <p role="status" className="mt-2 flex items-start gap-2 rounded-lg bg-surface-secondary/70 p-2.5 text-xs leading-5 text-muted-strong">
                      <RefreshCw size={14} className="mt-0.5 shrink-0 animate-spin" />
                      {copy.executingNote}
                    </p>
                  ) : locked ? (
                    <p className="mt-2 flex items-start gap-2 rounded-lg bg-surface-secondary/70 p-2.5 text-xs leading-5 text-muted-strong">
                      <Check size={14} className="mt-0.5 shrink-0" />
                      {copy.approvedNote}
                    </p>
                  ) : (
                    <div className="mt-3 flex flex-wrap items-center gap-2">
                      <button
                        type="button"
                        onClick={() => void confirm(action)}
                        disabled={busy}
                        className="inline-flex min-h-9 items-center justify-center gap-1.5 rounded-xl bg-accent px-3.5 py-2 text-xs font-semibold text-accent-foreground transition hover:opacity-90 disabled:opacity-50"
                      >
                        {busy ? <RefreshCw size={14} className="animate-spin" /> : <Check size={14} />}
                        {ACTION_CONFIRM_LABELS[action.action_name]?.[language] || copy.confirm}
                      </button>
                      <button
                        type="button"
                        onClick={() => void cancel(action)}
                        disabled={busy}
                        className="inline-flex min-h-9 items-center justify-center gap-1.5 rounded-xl border border-border px-3.5 py-2 text-xs font-medium text-muted-strong transition hover:bg-surface-secondary disabled:opacity-50"
                      >
                        <X size={14} />
                        {copy.cancel}
                      </button>
                    </div>
                  )}
                </div>
              </div>
            </article>
          );
        })}
      </div>
    </section>
  );
}
