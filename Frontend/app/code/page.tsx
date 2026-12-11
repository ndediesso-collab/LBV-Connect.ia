"use client";

import { useCallback, useEffect, useMemo, useState, type FormEvent } from "react";
import Link from "next/link";
import {
  AlertCircle,
  Archive,
  ArrowLeft,
  Check,
  ChevronDown,
  ChevronRight,
  ChevronUp,
  Code2,
  Download,
  File,
  FileCode2,
  Folder,
  FolderOpen,
  FolderPlus,
  History,
  Loader2,
  Monitor,
  Copy,
  PanelLeftClose,
  PanelLeftOpen,
  Plus,
  RefreshCw,
  Save,
  Search,
  TerminalSquare,
  Wallet,
  X,
} from "lucide-react";
import { createClient } from "@/lib/supabase/client";

const API_URL =
  process.env.NEXT_PUBLIC_API_URL?.replace(/\/$/, "") ||
  "https://lbv-connect-api.onrender.com";

const supabase = createClient();

type Project = {
  id: string;
  user_id: string;
  name: string;
  description?: string | null;
  status: "active" | "archived" | string;
  created_at?: string;
  updated_at?: string;
  archived_at?: string | null;
  latest_version_id?: string | null;
  opencode_session_id?: string | null;
};

type CodeFile = {
  name: string;
  path: string;
  type: "directory" | "file" | string;
  size?: number | null;
  modified_at?: string | null;
};

type CodeVersion = {
  id: string;
  project_id: string;
  version_no: number;
  archive_size: number;
  sha256: string;
  manifest?: Record<string, unknown>;
  reason: string;
  comment?: string | null;
  created_at?: string;
};

type CloudCheckpointInfo = {
  id: string;
  version_no: number;
  created_at?: string;
  file_count?: number;
  total_bytes?: number;
};

type CodeTask = {
  id: string;
  project_id: string;
  status: string;
  prompt: string;
  created_at?: string;
  started_at?: string | null;
  finished_at?: string | null;
  result_summary?: string | null;
  error_code?: string | null;
};

type TaskEvent = {
  event_id: string;
  event_type: string;
  created_at?: string;
  payload?: Record<string, unknown>;
};

type CodeWallet = {
  balance_credits: number;
  reserved_credits?: number;
  total_credited?: number;
  total_spent?: number;
};

type CodeWalletOffer = {
  id: string;
  label: string;
  amount_xaf: number;
  credits: number;
  currency: "XAF";
};

type ApiResult<T> = T & { success?: boolean; detail?: string };
type TabKey = "files" | "versions" | "tasks";

type RuntimeDevice = {
  id: string;
  device_name: string;
  platform: string;
  runtime_version: string;
  status: string;
  last_seen_at?: string | null;
  revoked_at?: string | null;
};

type EnrollmentCode = {
  enrollment_token: string;
  expires_at: string;
  expires_in: number;
};

const RUNTIME_ONLINE_WINDOW_MS = 90_000;

function isRuntimeDeviceOnline(device: RuntimeDevice, now: number): boolean {
  if (device.status !== "active" || !device.last_seen_at || !now) return false;
  const lastSeen = new Date(device.last_seen_at).getTime();
  const age = now - lastSeen;
  return Number.isFinite(lastSeen) && age >= -30_000 && age <= RUNTIME_ONLINE_WINDOW_MS;
}

function formatBytes(value: number | null | undefined): string {
  if (!Number.isFinite(value) || !value || value < 0) return "—";
  if (value < 1024) return `${value} o`;
  if (value < 1024 * 1024) return `${(value / 1024).toFixed(1)} Ko`;
  return `${(value / (1024 * 1024)).toFixed(1)} Mo`;
}

function formatDate(value?: string | null): string {
  if (!value) return "Date inconnue";
  const date = new Date(value);
  if (Number.isNaN(date.getTime())) return "Date inconnue";
  return new Intl.DateTimeFormat("fr-FR", {
    dateStyle: "medium",
    timeStyle: "short",
  }).format(date);
}

function statusLabel(status: string): string {
  const labels: Record<string, string> = {
    queued: "En attente",
    preparing: "Préparation",
    running: "En cours",
    verifying: "Vérification",
    saving: "Sauvegarde",
    completed: "Terminé",
    action_required: "Action requise",
    interrupted: "Interrompue",
    insufficient_credits: "Crédits insuffisants",
    failed: "Échec",
    cancelled: "Annulée",
  };
  return labels[status] || status;
}

function reasonLabel(reason: string): string {
  const labels: Record<string, string> = {
    task_completed: "Tâche terminée",
    checkpoint: "Point de sauvegarde",
    before_restore: "Avant restauration",
    manual: "Sauvegarde manuelle",
  };
  return labels[reason] || reason;
}

function isSafeDownloadUrl(value: unknown): value is string {
  if (typeof value !== "string") return false;
  try {
    const url = new URL(value);
    return url.protocol === "https:" && !url.username && !url.password;
  } catch {
    return false;
  }
}

export default function OriaCodePage() {
  const [userId, setUserId] = useState<string | null>(null);
  const [authReady, setAuthReady] = useState(false);
  const [projects, setProjects] = useState<Project[]>([]);
  const [showArchived, setShowArchived] = useState(false);
  const [activeProject, setActiveProject] = useState<Project | null>(null);
  const [files, setFiles] = useState<CodeFile[]>([]);
  const [directory, setDirectory] = useState("");
  const [selectedFile, setSelectedFile] = useState<CodeFile | null>(null);
  const [fileContent, setFileContent] = useState("");
  const [cloudCheckpoint, setCloudCheckpoint] = useState<CloudCheckpointInfo | null>(null);
  const [versions, setVersions] = useState<CodeVersion[]>([]);
  const [tasks, setTasks] = useState<CodeTask[]>([]);
  const [taskEvents, setTaskEvents] = useState<TaskEvent[]>([]);
  const [codeWallet, setCodeWallet] = useState<CodeWallet | null>(null);
  const [codeWalletOffers, setCodeWalletOffers] = useState<CodeWalletOffer[]>([]);
  const [codeWalletCheckoutBusy, setCodeWalletCheckoutBusy] = useState(false);
  const [showCodeOffers, setShowCodeOffers] = useState(false);
  const [runtimeDevices, setRuntimeDevices] = useState<RuntimeDevice[]>([]);
  const [runtimeDevicesLoaded, setRuntimeDevicesLoaded] = useState(false);
  const [runtimeDeviceError, setRuntimeDeviceError] = useState<string | null>(null);
  const [showDeviceManager, setShowDeviceManager] = useState(false);
  const [enrollmentCode, setEnrollmentCode] = useState<EnrollmentCode | null>(null);
  const [deviceBusy, setDeviceBusy] = useState(false);
  const [currentTimestamp, setCurrentTimestamp] = useState(0);
  const [activeTab, setActiveTab] = useState<TabKey>("files");
  const [loading, setLoading] = useState(true);
  const [fileLoading, setFileLoading] = useState(false);
  const [working, setWorking] = useState(false);
  const [creatingProject, setCreatingProject] = useState(false);
  const [projectName, setProjectName] = useState("");
  const [projectDescription, setProjectDescription] = useState("");
  const [taskPrompt, setTaskPrompt] = useState("");
  const [search, setSearch] = useState("");
  const [sidebarCollapsed, setSidebarCollapsed] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [notice, setNotice] = useState<string | null>(null);

  const activeRuntimeDeviceCount = useMemo(
    () => runtimeDevices.filter((device) => device.status === "active").length,
    [runtimeDevices],
  );
  const onlineRuntimeDeviceCount = useMemo(
    () => runtimeDevices.filter((device) => isRuntimeDeviceOnline(device, currentTimestamp)).length,
    [runtimeDevices, currentTimestamp],
  );

  const authFetch = useCallback(async (path: string, init: RequestInit = {}) => {
    const { data: { session } } = await supabase.auth.getSession();
    if (!session?.user || !session.access_token) {
      throw new Error("Votre session Oria a expiré. Reconnectez-vous.");
    }
    const headers = new Headers(init.headers);
    headers.set("user-id", session.user.id);
    headers.set("Authorization", `Bearer ${session.access_token}`);
    if (init.body && !(init.body instanceof FormData)) headers.set("Content-Type", "application/json");
    const response = await fetch(`${API_URL}${path}`, { ...init, headers, cache: "no-store" });
    if (!response.ok) {
      const payload = await response.json().catch(() => null) as { detail?: string } | null;
      throw new Error(payload?.detail || `La requête a échoué (${response.status}).`);
    }
    return response;
  }, []);

  const api = useCallback(async <T,>(path: string, init: RequestInit = {}): Promise<ApiResult<T>> => {
    const response = await authFetch(path, init);
    return await response.json() as ApiResult<T>;
  }, [authFetch]);

  const loadRuntimeDevices = useCallback(async () => {
    try {
      const result = await api<{ devices: RuntimeDevice[] }>("/oria-code/runtime/devices");
      setRuntimeDevices(Array.isArray(result.devices) ? result.devices : []);
      setRuntimeDeviceError(null);
      setRuntimeDevicesLoaded(true);
      return Array.isArray(result.devices) ? result.devices : [];
    } catch (reason) {
      setRuntimeDeviceError(reason instanceof Error ? reason.message : "Impossible de vérifier les appareils Runtime.");
      setRuntimeDevicesLoaded(true);
      throw reason;
    }
  }, [api]);

  const loadProjects = useCallback(async (includeArchived = showArchived) => {
    setLoading(true);
    try {
      const result = await api<{ projects: Project[] }>(`/oria-code/projects?include_archived=${includeArchived ? "true" : "false"}`);
      const next = Array.isArray(result.projects) ? result.projects : [];
      setProjects(next);
      return next;
    } finally {
      setLoading(false);
    }
  }, [api, showArchived]);

  const loadVersions = useCallback(async (projectId: string) => {
    const result = await api<{ versions: CodeVersion[] }>(`/oria-code/projects/${encodeURIComponent(projectId)}/versions`);
    setVersions(Array.isArray(result.versions) ? result.versions : []);
  }, [api]);

  const loadTasks = useCallback(async (projectId: string) => {
    const result = await api<{ tasks: CodeTask[] }>(`/oria-code/projects/${encodeURIComponent(projectId)}/tasks`);
    const next = Array.isArray(result.tasks) ? result.tasks : [];
    setTasks(next);
    return next;
  }, [api]);

  const loadTaskEvents = useCallback(async (projectId: string, taskId: string) => {
    const result = await api<{ events: TaskEvent[] }>(
      `/oria-code/projects/${encodeURIComponent(projectId)}/agent/tasks/${encodeURIComponent(taskId)}/events`
    );
    setTaskEvents(Array.isArray(result.events) ? result.events : []);
  }, [api]);

  const loadFiles = useCallback(async (projectId: string, nextDirectory = "") => {
    const query = new URLSearchParams();
    if (nextDirectory) query.set("directory", nextDirectory);
    const result = await api<{ files: CodeFile[]; checkpoint: CloudCheckpointInfo | null }>(`/oria-code/projects/${encodeURIComponent(projectId)}/cloud-files${query.toString() ? `?${query.toString()}` : ""}`);
    setDirectory(nextDirectory);
    setFiles(Array.isArray(result.files) ? result.files : []);
    setCloudCheckpoint(result.checkpoint || null);
  }, [api]);

  const openProject = useCallback(async (project: Project) => {
    setActiveProject(project);
    setSelectedFile(null);
    setFileContent("");
    setFiles([]);
    setVersions([]);
    setTasks([]);
    setTaskEvents([]);
    setCloudCheckpoint(null);
    setDirectory("");
    setActiveTab("files");
    setError(null);
    setNotice(null);
    setLoading(true);
    // L'explorateur lit uniquement le dernier checkpoint confirmé dans le Storage privé.
    // Le Runtime du PC, et non le backend hébergé, exécute les tâches locales.
    const settled = await Promise.allSettled([
      loadFiles(project.id, ""),
      loadVersions(project.id),
      loadTasks(project.id),
    ]);
    const [filesResult, versionsResult, tasksResult] = settled;
    if (filesResult.status === "rejected") setError(filesResult.reason instanceof Error ? filesResult.reason.message : "Impossible de charger les fichiers.");
    if (versionsResult.status === "rejected") setError(versionsResult.reason instanceof Error ? versionsResult.reason.message : "Impossible de charger les versions.");
    if (tasksResult.status === "rejected") setError(tasksResult.reason instanceof Error ? tasksResult.reason.message : "Impossible de charger les tâches.");
    if (tasksResult.status === "fulfilled" && tasksResult.value.length > 0) {
      const activeOrLatest = tasksResult.value.find((task) =>
        ["queued", "running", "preparing", "verifying", "saving"].includes(task.status)
      ) || tasksResult.value[0];
      void loadTaskEvents(project.id, activeOrLatest.id).catch(() => undefined);
    }
    setLoading(false);
  }, [loadFiles, loadTaskEvents, loadTasks, loadVersions]);

  const activeProjectId = activeProject?.id;

  useEffect(() => {
    if (!activeProjectId) return;
    const projectId = activeProjectId;
    const timer = window.setInterval(() => {
      if (activeTab === "tasks") {
        void loadTasks(projectId).then((nextTasks) => {
          const activeOrLatest = nextTasks.find((task) =>
            ["queued", "running", "preparing", "verifying", "saving"].includes(task.status)
          ) || nextTasks[0];
          if (activeOrLatest) {
            void loadTaskEvents(projectId, activeOrLatest.id).catch(() => undefined);
          } else {
            setTaskEvents([]);
          }
        }).catch(() => undefined);
      }
      if (activeTab === "files") void loadFiles(projectId, directory).catch(() => undefined);
    }, 2500);
    return () => window.clearInterval(timer);
  }, [activeProjectId, activeTab, directory, loadFiles, loadTaskEvents, loadTasks]);

  useEffect(() => {
    const initial = window.setTimeout(() => setCurrentTimestamp(Date.now()), 0);
    const timer = window.setInterval(() => setCurrentTimestamp(Date.now()), 15_000);
    return () => {
      window.clearTimeout(initial);
      window.clearInterval(timer);
    };
  }, []);

  useEffect(() => {
    let mounted = true;
    void supabase.auth.getSession().then(({ data: { session } }) => {
      if (!mounted) return;
      setUserId(session?.user?.id || null);
      setAuthReady(true);
    });
    const { data: { subscription } } = supabase.auth.onAuthStateChange((_event, session) => {
      setUserId(session?.user?.id || null);
      setAuthReady(true);
      if (!session?.user) {
        setProjects([]);
        setActiveProject(null);
      }
    });
    return () => {
      mounted = false;
      subscription.unsubscribe();
    };
  }, []);

  useEffect(() => {
    if (!userId) return;
    let cancelled = false;
    const initialDeviceRefresh = window.setTimeout(() => {
      void loadRuntimeDevices().catch(() => undefined);
    }, 0);
    void api<{ wallet: CodeWallet }>("/oria-code/wallet")
      .then((result) => { if (!cancelled) setCodeWallet(result.wallet || null); })
      .catch(() => { if (!cancelled) setCodeWallet(null); });
    void api<{ offers: CodeWalletOffer[] }>("/oria-code/wallet/offers")
      .then((result) => { if (!cancelled) setCodeWalletOffers(Array.isArray(result.offers) ? result.offers : []); })
      .catch(() => { if (!cancelled) setCodeWalletOffers([]); });
    void api<{ projects: Project[] }>(`/oria-code/projects?include_archived=${showArchived ? "true" : "false"}`)
      .then((result) => {
        if (cancelled) return;
        setProjects(Array.isArray(result.projects) ? result.projects : []);
      })
      .catch((reason) => {
        if (!cancelled) setError(reason instanceof Error ? reason.message : "Impossible de charger les projets.");
      })
      .finally(() => {
        if (!cancelled) setLoading(false);
      });
    return () => { cancelled = true; window.clearTimeout(initialDeviceRefresh); };
  }, [userId, showArchived, api, loadRuntimeDevices]);

  useEffect(() => {
    if (!userId) return;
    const timer = window.setInterval(() => {
      void loadRuntimeDevices().catch(() => undefined);
    }, 15000);
    return () => window.clearInterval(timer);
  }, [userId, loadRuntimeDevices]);

  useEffect(() => {
    if (!showDeviceManager || !userId) return;
    let active = true;
    const refreshDevices = () => {
      void loadRuntimeDevices().catch((reason) => {
        if (active) {
          setError(reason instanceof Error ? reason.message : "Impossible d actualiser les appareils Runtime.");
        }
      });
    };
    refreshDevices();
    const timer = window.setInterval(refreshDevices, 5000);
    return () => {
      active = false;
      window.clearInterval(timer);
    };
  }, [showDeviceManager, userId, loadRuntimeDevices]);

  async function createRuntimeEnrollment() {
    setDeviceBusy(true);
    setError(null);
    setEnrollmentCode(null);
    try {
      const result = await api<EnrollmentCode>("/oria-code/runtime/enrollments", { method: "POST" });
      setEnrollmentCode({ enrollment_token: result.enrollment_token, expires_at: result.expires_at, expires_in: result.expires_in });
    } catch (reason) {
      setError(reason instanceof Error ? reason.message : "Impossible de créer le code d'association.");
    } finally {
      setDeviceBusy(false);
    }
  }

  async function revokeRuntimeDevice(device: RuntimeDevice) {
    if (!window.confirm(`Révoquer l'accès de « ${device.device_name} » à Oria Code ?`)) return;
    setDeviceBusy(true);
    setError(null);
    try {
      await api(`/oria-code/runtime/devices/${encodeURIComponent(device.id)}/revoke`, { method: "POST" });
      await loadRuntimeDevices();
      setNotice(`L'accès de ${device.device_name} a été révoqué.`);
    } catch (reason) {
      setError(reason instanceof Error ? reason.message : "La révocation de l'appareil a échoué.");
    } finally {
      setDeviceBusy(false);
    }
  }

  async function copyRuntimeEnrollmentToken() {
    const token = enrollmentCode?.enrollment_token;
    if (!token || !/^[A-Za-z0-9_-]{32,128}$/.test(token)) {
      setError("Le code temporaire Oria est invalide ou expire.");
      return;
    }
    try {
      await navigator.clipboard.writeText(token);
      setNotice("Code temporaire copie. Reviens dans PowerShell, colle-le dans l'invite qui attend le code avec Ctrl+V, puis appuie sur Entree. La saisie reste masquee.");
    } catch {
      setError("La copie du code est indisponible. Verifie les autorisations du navigateur.");
    }
  }

  async function copyRuntimeInstallCommand(forceEnrollment = false) {
    const baseUrl = window.location.origin.replace(/\/$/, "");
    const command = `$ErrorActionPreference = 'Stop'; [Net.ServicePointManager]::SecurityProtocol = [Net.SecurityProtocolType]::Tls12; $base = '${baseUrl}'; $response = Invoke-WebRequest -UseBasicParsing -ErrorAction Stop -Uri ($base + '/oria-runtime/install.ps1'); $installer = $response.Content; if ($installer -is [byte[]]) { $installer = [System.Text.Encoding]::UTF8.GetString($installer) } else { $installer = [string]$installer }; $installer = $installer.TrimStart([char]0xFEFF); if ([string]::IsNullOrWhiteSpace($installer)) { throw 'Installateur Oria vide ou indisponible.' }; if (-not $installer.StartsWith('[CmdletBinding()]')) { throw 'Contenu reçu invalide : installateur Oria non reconnu.' }; & ([scriptblock]::Create($installer))${forceEnrollment ? " -ForceEnrollment" : ""}`;
    try {
      await navigator.clipboard.writeText(command);
      setNotice(forceEnrollment
        ? "Commande de réassociation copiée. Lance-la dans PowerShell ; génère le code temporaire uniquement lorsque l'installateur le demande."
        : "Commande copiée. Ouvre Windows PowerShell normalement (sans administrateur), colle-la à l'invite PS C:\\Users\\...> avec Ctrl+V, puis appuie sur Entrée.");
    } catch {
      setError("La copie automatique est indisponible. Sélectionne la commande affichée pour la copier.");
    }
  }  async function handleCreateProject(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    if (projectName.trim().length < 2) return;
    setWorking(true);
    setError(null);
    try {
      const result = await api<{ project: Project }>("/oria-code/projects", {
        method: "POST",
        body: JSON.stringify({ name: projectName.trim(), description: projectDescription.trim() || null }),
      });
      setCreatingProject(false);
      setProjectName("");
      setProjectDescription("");
      await loadProjects(false);
      if (result.project) {
        setShowArchived(false);
        await openProject(result.project);
      }
      setNotice("Projet créé et ouvert. Vérifiez l'état du workspace avant de commencer.");
    } catch (reason) {
      setError(reason instanceof Error ? reason.message : "La création du projet a échoué.");
    } finally {
      setWorking(false);
    }
  }

  async function openDirectory(item: CodeFile) {
    if (!activeProject || item.type !== "directory") return;
    setFileLoading(true);
    setSelectedFile(null);
    setFileContent("");
    try {
      await loadFiles(activeProject.id, item.path);
    } catch (reason) {
      setError(reason instanceof Error ? reason.message : "Impossible d'ouvrir ce dossier.");
    } finally {
      setFileLoading(false);
    }
  }

  async function openFile(item: CodeFile) {
    if (!activeProject || item.type !== "file") return;
    setSelectedFile(item);
    setFileContent("");
    setFileLoading(true);
    setError(null);
    try {
      const query = new URLSearchParams({ path: item.path });
      const result = await api<{ path: string; content: string }>(`/oria-code/projects/${encodeURIComponent(activeProject.id)}/cloud-files/content?${query.toString()}`);
      setFileContent(result.content || "");
    } catch (reason) {
      setError(reason instanceof Error ? reason.message : "Lecture du fichier impossible.");
    } finally {
      setFileLoading(false);
    }
  }

  async function downloadFile(item: CodeFile) {
    if (!activeProject) return;
    setWorking(true);
    setError(null);
    try {
      const query = new URLSearchParams({ path: item.path });
      const response = await authFetch(`/oria-code/projects/${encodeURIComponent(activeProject.id)}/cloud-files/download?${query.toString()}`);
      const blob = await response.blob();
      const url = URL.createObjectURL(blob);
      const anchor = document.createElement("a");
      anchor.href = url;
      anchor.download = item.name;
      document.body.appendChild(anchor);
      anchor.click();
      anchor.remove();
      URL.revokeObjectURL(url);
    } catch (reason) {
      setError(reason instanceof Error ? reason.message : "Téléchargement impossible.");
    } finally {
      setWorking(false);
    }
  }

  async function createSnapshot() {
    if (!activeProject) return;
    setWorking(true);
    setError(null);
    try {
      const result = await api<{ task: CodeTask; device: { device_name?: string } }>(`/oria-code/projects/${encodeURIComponent(activeProject.id)}/checkpoint`, { method: "POST" });
      await loadTasks(activeProject.id);
      setNotice(`Demande de checkpoint transmise à ${result.device?.device_name || "ton PC"}. La sauvegarde sera confirmée après synchronisation cloud.`);
      setActiveTab("tasks");
    } catch (reason) {
      setError(reason instanceof Error ? reason.message : "La sauvegarde du checkpoint a échoué.");
    } finally {
      setWorking(false);
    }
  }

  async function downloadProjectZip(versionId?: string) {
    if (!activeProject) return;
    setWorking(true);
    setError(null);
    try {
      const path = versionId
        ? `/oria-code/projects/${encodeURIComponent(activeProject.id)}/versions/${encodeURIComponent(versionId)}/download`
        : `/oria-code/projects/${encodeURIComponent(activeProject.id)}/download`;
      const result = await api<{ download_url: string; version_no?: number }>(path);
      if (!isSafeDownloadUrl(result.download_url)) throw new Error("Le lien temporaire retourné est invalide.");
      const anchor = document.createElement("a");
      anchor.href = result.download_url;
      anchor.target = "_blank";
      anchor.rel = "noopener noreferrer";
      document.body.appendChild(anchor);
      anchor.click();
      anchor.remove();
    } catch (reason) {
      setError(reason instanceof Error ? reason.message : "Le téléchargement ZIP est indisponible.");
    } finally {
      setWorking(false);
    }
  }

  async function startCodeWalletCheckout(offer: CodeWalletOffer) {
    setCodeWalletCheckoutBusy(true);
    setError(null);
    try {
      const result = await api<{ checkout_url: string; reference: string }>("/oria-code/wallet/checkout", {
        method: "POST",
        body: JSON.stringify({ offer_id: offer.id }),
      });
      if (!isSafeDownloadUrl(result.checkout_url)) throw new Error("Le lien de paiement Chariow retourné est invalide.");
      window.location.assign(result.checkout_url);
    } catch (reason) {
      setError(reason instanceof Error ? reason.message : "Impossible de démarrer la recharge du portefeuille Code.");
      setCodeWalletCheckoutBusy(false);
    }
  }

  async function createTask(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    if (!activeProject || !taskPrompt.trim()) return;
    setWorking(true);
    setError(null);
    try {
      const idempotencyKey = typeof crypto !== "undefined" && "randomUUID" in crypto
        ? crypto.randomUUID()
        : `oria-code-${Date.now()}-${Math.random().toString(36).slice(2, 10)}`;
      const result = await api<{
        task: CodeTask;
        device: { id: string; device_name: string };
        agent?: { id: string; name: string };
        model?: { provider: string; name: string };
      }>(`/oria-code/projects/${encodeURIComponent(activeProject.id)}/agent/run`, {
        method: "POST",
        headers: { "Idempotency-Key": idempotencyKey },
        body: JSON.stringify({ prompt: taskPrompt.trim() }),
      });
      setTaskPrompt("");
      setTaskEvents([]);
      await loadTasks(activeProject.id);
      setActiveTab("tasks");
      const agent = result.agent?.name ? ` · ${result.agent.name}` : "";
      const model = result.model?.name ? ` · ${result.model.name}` : "";
      setNotice(`Mission transmise à ${result.device?.device_name || "ton PC"}${agent}${model}. OpenCode travaille sur le workspace local.`);
    } catch (reason) {
      setError(reason instanceof Error ? reason.message : "Impossible de transmettre la mission à Oria Runtime.");
    } finally {
      setWorking(false);
    }
  }

  async function cancelCodeTask(task: CodeTask) {
    if (!activeProject || !["queued", "running", "preparing", "verifying", "saving"].includes(task.status)) return;
    if (!window.confirm("Interrompre cette mission OpenCode ? Les modifications déjà effectuées seront conservées.")) return;
    setWorking(true);
    setError(null);
    try {
      await api(`/oria-code/tasks/${encodeURIComponent(task.id)}/cancel`, { method: "POST" });
      await loadTasks(activeProject.id);
      await loadTaskEvents(activeProject.id, task.id);
      setNotice("Demande d'annulation transmise à ton ordinateur.");
    } catch (reason) {
      setError(reason instanceof Error ? reason.message : "Impossible d'interrompre cette mission.");
    } finally {
      setWorking(false);
    }
  }

  async function archiveProject(project: Project) {
    if (!window.confirm(`Archiver le projet « ${project.name} » ? Ses versions restent conservées.`)) return;
    setWorking(true);
    try {
      await api<{ project: Project }>(`/oria-code/projects/${encodeURIComponent(project.id)}/archive`, { method: "POST" });
      if (activeProject?.id === project.id) {
        setActiveProject(null);
        setFiles([]);
        setVersions([]);
        setTasks([]);
      }
      await loadProjects(showArchived);
      setNotice("Projet archivé. Les snapshots sont conservés.");
    } catch (reason) {
      setError(reason instanceof Error ? reason.message : "Archivage impossible.");
    } finally {
      setWorking(false);
    }
  }

  async function unarchiveProject(project: Project) {
    setWorking(true);
    try {
      await api<{ project: Project }>(`/oria-code/projects/${encodeURIComponent(project.id)}/restore`, { method: "POST" });
      await loadProjects(showArchived);
      setNotice("Projet restauré dans la liste active.");
    } catch (reason) {
      setError(reason instanceof Error ? reason.message : "Restauration du projet impossible.");
    } finally {
      setWorking(false);
    }
  }

  const filteredProjects = useMemo(() => {
    const normalized = search.trim().toLocaleLowerCase("fr");
    if (!normalized) return projects;
    return projects.filter((project) => `${project.name} ${project.description || ""}`.toLocaleLowerCase("fr").includes(normalized));
  }, [projects, search]);

  const parentDirectory = directory.includes("/") ? directory.slice(0, directory.lastIndexOf("/")) : "";
  const currentDirectoryName = directory ? directory.split("/").filter(Boolean).at(-1) : "Racine du projet";

  if (!authReady) {
    return <main className="grid min-h-dvh place-items-center bg-background text-foreground"><Loader2 className="animate-spin" /></main>;
  }

  if (!userId) {
    return (
      <main className="grid min-h-dvh place-items-center bg-background px-5 text-foreground">
        <div className="max-w-md rounded-3xl border border-border bg-surface p-7 text-center shadow-sm">
          <Code2 size={34} className="mx-auto text-muted" />
          <h1 className="mt-4 text-xl font-semibold">Connexion requise</h1>
          <p className="mt-2 text-sm leading-6 text-muted">Connectez-vous à Oria pour accéder à vos projets Code.</p>
          <Link href="/login" className="mt-5 inline-flex rounded-xl bg-accent px-4 py-2.5 text-sm font-semibold text-accent-foreground">Se connecter</Link>
        </div>
      </main>
    );
  }

  return (
    <main className="min-h-dvh bg-background text-foreground">
      <header className="sticky top-0 z-30 flex h-16 items-center justify-between border-b border-border bg-background/95 px-4 backdrop-blur sm:px-6">
        <div className="flex min-w-0 items-center gap-3">
          <Link href="/chat" aria-label="Retour au Chat Oria" className="grid size-10 shrink-0 place-items-center rounded-xl border border-border bg-surface hover:bg-surface-secondary"><ArrowLeft size={17} /></Link>
          <div className="grid size-9 shrink-0 place-items-center rounded-xl bg-accent text-accent-foreground"><Code2 size={19} /></div>
          <div className="min-w-0">
            <p className="truncate text-sm font-semibold">Oria Code</p>
            <p className="hidden text-[11px] text-muted sm:block">Espace de développement</p>
          </div>
        </div>
        <div className="flex items-center gap-2">
          <button type="button" onClick={() => setShowDeviceManager(true)} title={runtimeDeviceError || `${onlineRuntimeDeviceCount} PC connecté(s) récemment`} className="inline-flex h-9 items-center gap-2 rounded-xl border border-border bg-surface px-3 text-xs font-medium hover:bg-surface-secondary"><Monitor size={14} /><span className="hidden sm:inline">Mes PC</span><span className={`rounded-full px-1.5 py-0.5 text-[9px] tabular-nums ${runtimeDeviceError ? "bg-amber-500/10 text-amber-600" : onlineRuntimeDeviceCount > 0 ? "bg-emerald-500/10 text-emerald-600" : "bg-surface-tertiary text-muted"}`}>{runtimeDeviceError ? "!" : runtimeDevicesLoaded ? onlineRuntimeDeviceCount : "…"}</span></button>
          <span className="hidden rounded-full border border-border px-2.5 py-1 text-[10px] font-medium text-muted sm:inline-flex">Bêta</span>
          <button type="button" onClick={() => { void loadProjects(showArchived).catch((reason) => setError(reason.message)); void loadRuntimeDevices().catch(() => undefined); }} disabled={loading || working} className="inline-flex h-9 items-center gap-2 rounded-xl border border-border bg-surface px-3 text-xs font-medium hover:bg-surface-secondary disabled:opacity-50"><RefreshCw size={14} className={loading ? "animate-spin" : ""} /> <span className="hidden sm:inline">Actualiser</span></button>
        </div>
      </header>

      <div className="flex items-center gap-2 overflow-x-auto border-b border-border bg-surface/60 px-3 py-2 md:hidden">
        <button type="button" onClick={() => setCreatingProject(true)} className="inline-flex h-8 shrink-0 items-center gap-1.5 rounded-lg bg-accent px-2.5 text-[10px] font-semibold text-accent-foreground"><Plus size={13} /> Nouveau</button>
        {projects.slice(0, 12).map((project) => <button key={project.id} type="button" onClick={() => void openProject(project)} className={`max-w-[160px] shrink-0 truncate rounded-lg border px-2.5 py-1.5 text-[10px] font-medium ${activeProject?.id === project.id ? "border-transparent bg-surface-tertiary text-foreground" : "border-border text-muted-strong"}`}>{project.name}</button>)}
      </div>

      <div className="mx-auto flex min-h-[calc(100dvh-4rem)] max-w-[1800px]">
        <aside className={`${sidebarCollapsed ? "w-[68px]" : "w-[280px]"} hidden shrink-0 flex-col border-r border-border bg-surface/60 transition-[width] duration-200 md:flex`}>
          <div className="flex items-center justify-between gap-2 border-b border-border p-4">
            {!sidebarCollapsed && <div className="min-w-0"><p className="text-xs font-semibold">Mes projets</p><p className="mt-0.5 text-[10px] text-muted">{projects.length} projet(s)</p></div>}
            <button type="button" onClick={() => setSidebarCollapsed((value) => !value)} className="grid size-8 shrink-0 place-items-center rounded-lg text-muted hover:bg-surface-secondary" aria-label={sidebarCollapsed ? "Développer la liste" : "Réduire la liste"}>{sidebarCollapsed ? <PanelLeftOpen size={16} /> : <PanelLeftClose size={16} />}</button>
          </div>
          <div className="p-3">
            <button type="button" onClick={() => setCreatingProject(true)} className={`flex w-full items-center justify-center gap-2 rounded-xl bg-accent px-3 py-2.5 text-xs font-semibold text-accent-foreground hover:opacity-90 ${sidebarCollapsed ? "" : ""}`}><Plus size={15} />{!sidebarCollapsed && "Nouveau projet"}</button>
          </div>
          {!sidebarCollapsed && <div className="px-3 pb-2">
            <div className="relative"><Search size={14} className="absolute left-3 top-1/2 -translate-y-1/2 text-muted" /><input value={search} onChange={(event) => setSearch(event.target.value)} placeholder="Rechercher un projet" className="h-9 w-full rounded-lg border border-border bg-background pl-9 pr-3 text-xs outline-none focus:border-muted-strong" /></div>
            <button type="button" onClick={() => { setLoading(true); setShowArchived((value) => !value); }} className="mt-2 flex items-center gap-2 px-1 py-1 text-[11px] text-muted hover:text-foreground"><Archive size={12} />{showArchived ? "Voir les projets actifs" : "Voir les archives"}</button>
          </div>}
          <div className="min-h-0 flex-1 overflow-y-auto px-2 pb-3">
            {loading && projects.length === 0 ? <div className="p-4 text-center text-xs text-muted"><Loader2 size={16} className="mx-auto animate-spin" /></div> : filteredProjects.length === 0 ? <p className="px-3 py-5 text-center text-[11px] leading-5 text-muted">{sidebarCollapsed ? "—" : "Aucun projet pour le moment."}</p> : filteredProjects.map((project) => (
              <button key={project.id} type="button" title={sidebarCollapsed ? project.name : undefined} onClick={() => void openProject(project)} className={`mb-1 flex w-full items-center gap-2 rounded-xl px-3 py-2.5 text-left transition ${activeProject?.id === project.id ? "bg-surface-tertiary text-foreground" : "text-muted-strong hover:bg-surface-secondary hover:text-foreground"}`}>
                <Folder size={16} className="shrink-0" />{!sidebarCollapsed && <span className="min-w-0 flex-1 truncate text-xs font-medium">{project.name}</span>}{!sidebarCollapsed && project.status === "archived" && <span className="text-[9px] text-muted">Archivé</span>}
              </button>
            ))}
          </div>
          {!sidebarCollapsed && <div className="border-t border-border p-3"><div className="rounded-xl border border-border bg-background p-3"><div className="flex items-center gap-2 text-xs font-semibold"><TerminalSquare size={14} /> Environnement Oria Code</div><p className="mt-1.5 text-[10px] leading-4 text-muted">Les commandes et appels IA seront pilotés par les services Oria, jamais directement depuis le navigateur.</p></div><Link href="/chat" className="mt-3 flex items-center gap-2 rounded-lg px-2 py-2 text-xs text-muted hover:bg-surface-secondary hover:text-foreground"><ArrowLeft size={13} /> Retour au Chat</Link></div>}
        </aside>

        <section className="flex min-w-0 flex-1 flex-col">
          {error && <div role="alert" className="mx-4 mt-4 flex items-start gap-2 rounded-xl border border-red-500/25 bg-red-500/5 px-3 py-2.5 text-xs text-red-600 dark:text-red-300 sm:mx-6"><AlertCircle size={15} className="mt-0.5 shrink-0" /><span className="min-w-0 flex-1">{error}</span><button type="button" onClick={() => setError(null)} aria-label="Fermer" className="shrink-0"><X size={14} /></button></div>}
          {notice && <div role="status" className="mx-4 mt-4 flex items-start gap-2 rounded-xl border border-border bg-surface-secondary px-3 py-2.5 text-xs text-muted-strong sm:mx-6"><Check size={15} className="mt-0.5 shrink-0" /><span className="min-w-0 flex-1">{notice}</span><button type="button" onClick={() => setNotice(null)} aria-label="Fermer" className="shrink-0"><X size={14} /></button></div>}

          {!activeProject ? (
            <div className="mx-auto flex w-full max-w-5xl flex-1 flex-col px-4 py-8 sm:px-8 sm:py-12">
              <div className="flex flex-col justify-between gap-5 sm:flex-row sm:items-end">
                <div><p className="text-xs font-semibold uppercase tracking-[0.2em] text-muted">ORIA / CODE</p><h1 className="mt-3 text-3xl font-semibold tracking-tight sm:text-4xl">Vos projets, au même endroit.</h1><p className="mt-3 max-w-xl text-sm leading-6 text-muted">Créez un espace de travail, parcourez vos fichiers et conservez des versions restaurables de vos projets.</p></div>
                <button type="button" onClick={() => setCreatingProject(true)} className="inline-flex h-11 shrink-0 items-center justify-center gap-2 rounded-xl bg-accent px-4 text-sm font-semibold text-accent-foreground hover:opacity-90"><FolderPlus size={17} /> Nouveau projet</button>
              </div>
              <div className="mt-9 grid gap-3 sm:grid-cols-2 lg:grid-cols-3">
                {filteredProjects.map((project) => <button key={project.id} type="button" onClick={() => void openProject(project)} className="group rounded-2xl border border-border bg-surface p-4 text-left transition hover:-translate-y-0.5 hover:bg-surface-secondary hover:shadow-sm"><div className="flex items-center justify-between"><span className="grid size-10 place-items-center rounded-xl bg-surface-tertiary text-muted-strong"><Folder size={18} /></span><ChevronRight size={16} className="text-muted transition group-hover:translate-x-0.5" /></div><p className="mt-4 truncate text-sm font-semibold">{project.name}</p><p className="mt-1 line-clamp-2 min-h-8 text-xs leading-5 text-muted">{project.description || "Aucune description"}</p><p className="mt-4 text-[10px] text-muted">Modifié {formatDate(project.updated_at)}</p></button>)}
                {filteredProjects.length === 0 && <div className="rounded-2xl border border-dashed border-border p-7 sm:col-span-2 lg:col-span-3"><FolderPlus size={23} className="text-muted" /><h2 className="mt-3 text-sm font-semibold">Aucun projet pour l&apos;instant</h2><p className="mt-1 text-xs text-muted">Créez votre premier projet Oria Code pour commencer.</p><button type="button" onClick={() => setCreatingProject(true)} className="mt-4 rounded-lg border border-border px-3 py-2 text-xs font-semibold hover:bg-surface-secondary">Créer un projet</button></div>}
              </div>
              <div className="mt-7 rounded-xl border border-border bg-surface-secondary px-4 py-3"><p className="text-xs font-semibold">Exécution locale et sauvegarde cloud</p><p className="mt-1 text-[11px] leading-5 text-muted">Oria prépare les plans. Ton Runtime Windows exécute uniquement après validation, puis synchronise les checkpoints confirmés dans le Storage privé.</p></div>
              <div className="mt-4 grid gap-3 sm:grid-cols-3"><div className="rounded-xl border border-border bg-surface p-4"><Code2 size={17} className="text-muted" /><p className="mt-3 text-xs font-semibold">Espace projet</p><p className="mt-1 text-[11px] leading-5 text-muted">Fichiers, code et sessions de travail regroupés.</p></div><div className="rounded-xl border border-border bg-surface p-4"><History size={17} className="text-muted" /><p className="mt-3 text-xs font-semibold">Versions sauvegardées</p><p className="mt-1 text-[11px] leading-5 text-muted">Snapshots privés stockés et restaurables.</p></div><div className="rounded-xl border border-border bg-surface p-4"><Download size={17} className="text-muted" /><p className="mt-3 text-xs font-semibold">Livrables</p><p className="mt-1 text-[11px] leading-5 text-muted">Téléchargement des fichiers et archives du projet.</p></div></div>
            </div>
          ) : (
            <div className="flex min-h-0 flex-1 flex-col">
              <div className="flex flex-wrap items-center justify-between gap-3 border-b border-border px-4 py-4 sm:px-6">
                <div className="flex min-w-0 items-center gap-3"><button type="button" onClick={() => setActiveProject(null)} aria-label="Retour aux projets" title="Mes projets" className="grid size-9 shrink-0 place-items-center rounded-lg border border-border bg-surface text-muted hover:bg-surface-secondary"><ArrowLeft size={15} /></button><div className="grid size-10 shrink-0 place-items-center rounded-xl bg-surface-tertiary"><FolderOpen size={18} /></div><div className="min-w-0"><div className="flex items-center gap-2"><p className="truncate text-sm font-semibold">{activeProject.name}</p>{activeProject.status === "archived" && <span className="rounded-full border border-border px-2 py-0.5 text-[9px] text-muted">Archivé</span>}</div><p className="mt-0.5 truncate text-[10px] text-muted">{activeProject.description || "Projet Oria Code"}</p></div></div>
                <div className="flex items-center gap-2">
                  <button type="button" onClick={() => void openProject(activeProject)} disabled={loading || working} className="grid size-9 place-items-center rounded-lg border border-border bg-surface text-muted hover:bg-surface-secondary disabled:opacity-40" title="Reconnecter et actualiser"><RefreshCw size={15} className={loading ? "animate-spin" : ""} /></button>
                  <button type="button" onClick={() => void createSnapshot()} disabled={working || activeProject.status === "archived"} className="inline-flex h-9 items-center gap-2 rounded-lg border border-border bg-surface px-3 text-xs font-semibold hover:bg-surface-secondary disabled:opacity-40"><Save size={14} /> <span className="hidden sm:inline">Checkpoint</span></button>
                  <button type="button" onClick={() => void downloadProjectZip()} disabled={working || !activeProject.latest_version_id} className="inline-flex h-9 items-center gap-2 rounded-lg bg-accent px-3 text-xs font-semibold text-accent-foreground hover:opacity-90 disabled:opacity-40"><Download size={14} /> <span className="hidden sm:inline">ZIP</span></button>
                  <button type="button" onClick={() => activeProject.status === "archived" ? void unarchiveProject(activeProject) : void archiveProject(activeProject)} disabled={working} title={activeProject.status === "archived" ? "Désarchiver" : "Archiver"} className="grid size-9 place-items-center rounded-lg border border-border bg-surface text-muted hover:bg-surface-secondary disabled:opacity-40"><Archive size={14} /></button>
                </div>
              </div>

              <div className="flex flex-wrap items-center justify-between gap-2 border-b border-border px-4 py-2 sm:px-6">
                <div className="flex items-center gap-1 overflow-x-auto">
                  {([ ["files", "Fichiers", FileCode2], ["versions", "Archives", History], ["tasks", "Demandes", TerminalSquare] ] as const).map(([key, label, Icon]) => <button key={key} type="button" onClick={() => setActiveTab(key)} className={`inline-flex items-center gap-2 rounded-lg px-3 py-2 text-xs font-medium transition ${activeTab === key ? "bg-surface-tertiary text-foreground" : "text-muted hover:bg-surface-secondary hover:text-foreground"}`}><Icon size={14} />{label}{key === "versions" ? <span className="text-[10px] text-muted">{versions.length}</span> : key === "tasks" ? <span className="text-[10px] text-muted">{tasks.length}</span> : null}</button>)}
                </div>
                <div className="flex items-center gap-2 text-[10px] text-muted">{cloudCheckpoint ? <><span className="size-1.5 rounded-full bg-emerald-500" />Checkpoint cloud v{cloudCheckpoint.version_no} · {formatDate(cloudCheckpoint.created_at)}</> : <><span className="size-1.5 rounded-full bg-amber-500" />Aucun checkpoint confirmé</>}</div>
              </div>

              {activeTab === "files" && <div className="flex min-h-0 flex-1 flex-col lg:flex-row">
                <aside className="flex max-h-[42vh] w-full shrink-0 flex-col border-b border-border lg:max-h-none lg:w-[310px] lg:border-b-0 lg:border-r">
                  <div className="flex items-center justify-between gap-2 border-b border-border px-4 py-3"><div className="flex min-w-0 items-center gap-2"><FolderOpen size={14} className="text-muted" /><span className="truncate text-xs font-semibold">{currentDirectoryName}</span></div><button type="button" onClick={() => void loadFiles(activeProject.id, "").catch((reason) => setError(reason.message))} className="grid size-7 place-items-center rounded-lg text-muted hover:bg-surface-secondary" title="Recharger les fichiers"><RefreshCw size={13} /></button></div>
                  <div className="flex items-center gap-1 overflow-x-auto border-b border-border px-3 py-2 text-[10px] text-muted"><button type="button" onClick={() => void loadFiles(activeProject.id, "")} className="shrink-0 hover:text-foreground">Projet</button>{directory.split("/").filter(Boolean).map((part, index, all) => { const path = all.slice(0, index + 1).join("/"); return <span key={path} className="inline-flex shrink-0 items-center gap-1"><ChevronRight size={11} /><button type="button" onClick={() => void loadFiles(activeProject.id, path)} className="hover:text-foreground">{part}</button></span>; })}</div>
                  <div className="min-h-0 flex-1 overflow-y-auto p-2">
                    {directory && <button type="button" onClick={() => void loadFiles(activeProject.id, parentDirectory).catch((reason) => setError(reason.message))} className="mb-1 flex w-full items-center gap-2 rounded-lg px-3 py-2 text-left text-xs text-muted hover:bg-surface-secondary"><Folder size={14} /> ..</button>}
                    {fileLoading && files.length === 0 ? <div className="grid place-items-center py-8"><Loader2 size={16} className="animate-spin text-muted" /></div> : files.length === 0 ? <p className="px-3 py-8 text-center text-[11px] leading-5 text-muted">Aucun fichier visible dans ce dossier.</p> : files.map((item) => <div key={item.path} className={`group flex items-center gap-1 rounded-lg pr-1 ${selectedFile?.path === item.path ? "bg-surface-tertiary" : "hover:bg-surface-secondary"}`}><button type="button" onClick={() => item.type === "directory" ? void openDirectory(item) : void openFile(item)} className="flex min-w-0 flex-1 items-center gap-2 px-2.5 py-2 text-left text-xs"><span className="shrink-0 text-muted">{item.type === "directory" ? <Folder size={14} /> : <File size={14} />}</span><span className="min-w-0 flex-1 truncate">{item.name}</span></button>{item.type === "file" && <button type="button" onClick={() => void downloadFile(item)} title={`Télécharger ${item.name}`} className="grid size-7 shrink-0 place-items-center rounded-md text-muted opacity-0 hover:bg-background hover:text-foreground group-hover:opacity-100 focus:opacity-100"><Download size={12} /></button>}</div>)}
                  </div>
                </aside>
                <div className="flex min-h-[320px] min-w-0 flex-1 flex-col">
                  <div className="flex min-h-12 items-center justify-between gap-3 border-b border-border px-4 py-3"><div className="flex min-w-0 items-center gap-2"><FileCode2 size={14} className="shrink-0 text-muted" /><p className="truncate text-xs font-semibold">{selectedFile?.path || "Aucun fichier sélectionné"}</p></div>{selectedFile && <button type="button" onClick={() => void downloadFile(selectedFile)} disabled={working} className="inline-flex items-center gap-1.5 rounded-lg border border-border px-2.5 py-1.5 text-[10px] font-semibold hover:bg-surface-secondary disabled:opacity-40"><Download size={12} /> Télécharger</button>}</div>
                  <div className="min-h-0 flex-1 overflow-auto bg-surface-secondary/40">
                    {!selectedFile ? <div className="grid h-full min-h-[300px] place-items-center p-6 text-center"><div><Code2 size={28} className="mx-auto text-muted" /><p className="mt-3 text-sm font-medium">Explorateur de fichiers</p><p className="mt-1 max-w-sm text-xs leading-5 text-muted">Sélectionnez un fichier dans l&apos;arborescence pour afficher son contenu ici.</p></div></div> : fileLoading ? <div className="grid h-full min-h-[300px] place-items-center"><Loader2 size={18} className="animate-spin text-muted" /></div> : <pre className="min-h-full overflow-x-auto p-4 text-[12px] leading-6 text-foreground sm:p-6"><code>{fileContent}</code></pre>}
                  </div>
                </div>
              </div>}

              {activeTab === "versions" && <div className="mx-auto w-full max-w-4xl flex-1 overflow-y-auto px-4 py-5 sm:px-6"><div className="mb-5 flex flex-wrap items-center justify-between gap-3"><div><h2 className="text-sm font-semibold">Archives historiques</h2><p className="mt-1 text-xs text-muted">Archives ZIP déjà conservées dans le stockage privé. Les nouveaux checkpoints du Runtime sont affichés dans l&apos;explorateur.</p></div></div>
                {versions.length === 0 ? <div className="rounded-2xl border border-dashed border-border p-8 text-center"><History size={22} className="mx-auto text-muted" /><p className="mt-3 text-sm font-medium">Aucune version sauvegardée</p><p className="mt-1 text-xs text-muted">Aucune ancienne archive ZIP. Les checkpoints Runtime sont enregistrés automatiquement dans Supabase.</p></div> : <div className="space-y-3">{versions.map((version) => <article key={version.id} className="rounded-2xl border border-border bg-surface p-4"><div className="flex flex-wrap items-start justify-between gap-3"><div className="flex min-w-0 items-start gap-3"><div className="grid size-9 shrink-0 place-items-center rounded-xl bg-surface-tertiary"><History size={16} /></div><div className="min-w-0"><p className="text-sm font-semibold">Version {version.version_no} <span className="ml-1 rounded-full border border-border px-2 py-0.5 text-[9px] font-medium text-muted">{reasonLabel(version.reason)}</span></p><p className="mt-1 text-[11px] text-muted">{formatDate(version.created_at)} · {formatBytes(version.archive_size)}</p>{version.comment && <p className="mt-2 text-xs text-muted-strong">{version.comment}</p>}<p className="mt-2 max-w-2xl truncate font-mono text-[9px] text-muted" title={version.sha256}>SHA-256 · {version.sha256}</p></div></div><div className="flex shrink-0 items-center gap-2"><button type="button" onClick={() => void downloadProjectZip(version.id)} disabled={working} className="grid size-9 place-items-center rounded-lg border border-border text-muted hover:bg-surface-secondary disabled:opacity-40" title="Télécharger cette version"><Download size={14} /></button></div></div></article>)}</div>}
              </div>}

              {activeTab === "tasks" && <div className="mx-auto w-full max-w-4xl flex-1 overflow-y-auto px-4 py-5 sm:px-6"><div className="mb-5 flex flex-wrap items-start justify-between gap-3"><div><h2 className="text-sm font-semibold">Agent de développement Oria</h2><p className="mt-1 max-w-2xl text-xs leading-5 text-muted">Oria transmet ta demande à l&apos;agent approprié et à OpenCode sur ton PC. Les modifications, commandes et étapes de travail remontent ici en temps réel ; les crédits suivent les appels IA réellement consommés.</p></div><div className="flex flex-wrap items-center justify-end gap-2"><div className="rounded-xl border border-border bg-surface px-3 py-2"><p className="text-[9px] uppercase tracking-wide text-muted">Portefeuille Code</p><p className="mt-1 text-sm font-semibold tabular-nums">{(codeWallet?.balance_credits ?? 0).toLocaleString("fr-FR")} crédits</p><p className="text-[9px] text-muted">Séparé du Chat Oria</p></div><button type="button" onClick={() => setShowCodeOffers((visible) => !visible)} aria-expanded={showCodeOffers} aria-controls="oria-code-wallet-offers" className={`inline-flex h-10 items-center gap-2 rounded-xl border px-3 text-xs font-semibold shadow-sm transition-colors ${showCodeOffers ? "border-foreground bg-foreground text-background" : "border-border bg-background hover:bg-surface-secondary"}`}><Wallet size={14} /><span>Offres</span><span className="rounded-full bg-surface-tertiary px-1.5 py-0.5 text-[9px] tabular-nums text-foreground">{codeWalletOffers.length}</span>{showCodeOffers ? <ChevronUp size={14} /> : <ChevronDown size={14} />}</button></div></div>
                {showCodeOffers && <section id="oria-code-wallet-offers" className="mb-4 rounded-2xl border border-border bg-surface p-4 shadow-sm"><div className="flex flex-wrap items-start justify-between gap-2"><div><h3 className="text-xs font-semibold">Recharger le portefeuille Code</h3><p className="mt-1 text-[10px] leading-4 text-muted">Paiement Chariow indépendant du portefeuille Chat. Première offre à partir de 2 000 FCFA ; la quantité de crédits dépend du catalogue configuré.</p></div><span className="rounded-full border border-border px-2 py-1 text-[9px] text-muted">XAF</span></div>
                  {codeWalletOffers.length > 0 ? <div className="mt-3 grid gap-2 sm:grid-cols-2">{codeWalletOffers.map((offer) => <div key={offer.id} className="flex items-center justify-between gap-3 rounded-lg border border-border bg-background p-3"><div className="min-w-0"><p className="truncate text-xs font-semibold">{offer.label}</p><p className="mt-1 text-[10px] text-muted">{offer.credits.toLocaleString("fr-FR")} crédits Code</p><p className="mt-1 text-xs font-semibold tabular-nums">{offer.amount_xaf.toLocaleString("fr-FR")} FCFA</p></div><button type="button" onClick={() => void startCodeWalletCheckout(offer)} disabled={codeWalletCheckoutBusy} className="shrink-0 rounded-lg bg-accent px-3 py-2 text-[10px] font-semibold text-accent-foreground disabled:opacity-40">{codeWalletCheckoutBusy ? <Loader2 size={13} className="animate-spin" /> : "Recharger"}</button></div>)}</div> : <p className="mt-3 rounded-lg border border-dashed border-border px-3 py-2 text-[10px] leading-4 text-muted">Aucune offre Chariow Code n&apos;est configurée sur le serveur pour le moment. Le portefeuille Chat ne sera jamais utilisé à la place.</p>}
                </section>}
                <form onSubmit={createTask} className="rounded-2xl border border-border bg-surface p-4"><label htmlFor="oria-code-task" className="text-xs font-semibold">Que souhaites-tu construire ou modifier ?</label><textarea id="oria-code-task" value={taskPrompt} onChange={(event) => setTaskPrompt(event.target.value)} maxLength={8000} rows={4} disabled={working || activeProject.status === "archived"} placeholder="Ex. : Ajoute une page de connexion responsive et vérifie les validations…" className="mt-3 w-full resize-y rounded-xl border border-border bg-background p-3 text-sm leading-6 outline-none focus:border-muted-strong disabled:opacity-50" /><div className="mt-3 flex flex-wrap items-center justify-between gap-2"><p className="text-[10px] text-muted">{taskPrompt.length}/8 000 caractères · Les crédits sont facturés selon la consommation réelle des appels IA OpenAI ou OpenRouter.</p><button type="submit" disabled={!taskPrompt.trim() || working || activeProject.status === "archived"} className="inline-flex h-9 items-center gap-2 rounded-lg bg-accent px-3 text-xs font-semibold text-accent-foreground disabled:opacity-40">{working ? <Loader2 size={14} className="animate-spin" /> : <Plus size={14} />} Lancer la mission</button></div></form>
                {tasks.length === 0 ? <div className="mt-5 rounded-2xl border border-dashed border-border p-7 text-center"><TerminalSquare size={22} className="mx-auto text-muted" /><p className="mt-3 text-sm font-medium">Aucune mission</p><p className="mt-1 text-xs text-muted">Les missions confiées aux agents Oria apparaîtront ici.</p></div> : <div className="mt-5 space-y-3">{tasks.map((task) => <article key={task.id} className="rounded-xl border border-border bg-surface p-4"><div className="flex items-start justify-between gap-3"><p className="min-w-0 flex-1 whitespace-pre-wrap text-xs leading-5">{task.prompt}</p><span className="shrink-0 rounded-full border border-border px-2 py-1 text-[9px] font-semibold text-muted">{statusLabel(task.status)}</span></div><p className="mt-3 text-[10px] text-muted">{formatDate(task.created_at)} · ID {task.id.slice(0, 8)}</p>{task.result_summary && <p className="mt-2 whitespace-pre-wrap text-xs leading-5 text-muted">{task.result_summary}</p>}{["queued", "running", "preparing", "verifying", "saving"].includes(task.status) && <div className="mt-3 flex justify-end"><button type="button" onClick={() => void cancelCodeTask(task)} disabled={working} className="inline-flex h-8 items-center gap-2 rounded-lg border border-border px-3 text-[10px] font-semibold text-muted disabled:opacity-40"><X size={12}/> Interrompre</button></div>}</article>)}</div>}
                {taskEvents.length > 0 && <section className="mt-5 rounded-xl border border-border bg-surface p-4"><div className="flex items-center justify-between gap-2"><h3 className="text-xs font-semibold">Activité OpenCode</h3><span className="text-[9px] text-muted">Événements du Runtime local</span></div><ol className="mt-3 space-y-3">{taskEvents.slice(-30).map((event) => { const payload = event.payload || {}; const message = typeof payload.message === "string" ? payload.message : event.event_type; const stage = typeof payload.stage === "string" ? payload.stage : event.event_type; const file = typeof payload.file === "string" ? payload.file : ""; const tool = typeof payload.tool === "string" ? payload.tool : ""; return <li key={event.event_id} className="border-l-2 border-border pl-3"><p className="text-[10px] font-medium">{message}</p><p className="mt-0.5 text-[9px] text-muted">{stage} · {formatDate(event.created_at)}</p>{file && <p className="mt-1 truncate text-[9px] text-muted">{file}</p>}{tool && <p className="mt-1 text-[9px] text-muted">Outil : {tool}</p>}</li>; })}</ol></section>}
              </div>}
            </div>
          )}
        </section>
      </div>

      {showDeviceManager && <div role="dialog" aria-modal="true" aria-labelledby="oria-code-devices-title" className="fixed inset-0 z-[60] grid place-items-center bg-black/60 p-4">
        <section className="max-h-[90dvh] w-full max-w-2xl overflow-y-auto rounded-2xl border border-border bg-surface p-5 shadow-2xl">
          <div className="flex items-start justify-between gap-3"><div><p className="text-[10px] font-semibold uppercase tracking-[0.18em] text-muted">ORIA CODE / RUNTIME</p><h2 id="oria-code-devices-title" className="mt-1 text-lg font-semibold">Mes ordinateurs</h2><p className="mt-1 text-xs leading-5 text-muted">Associe tes PC Windows. Le Runtime établit une connexion sortante sécurisée vers Oria.</p></div><button type="button" onClick={() => { setShowDeviceManager(false); setEnrollmentCode(null); }} aria-label="Fermer" className="grid size-8 place-items-center rounded-lg text-muted hover:bg-surface-secondary"><X size={16} /></button></div>
          <div className="mt-5 flex flex-wrap items-center justify-between gap-3"><p className="text-xs font-semibold">Appareils associés ({runtimeDevices.length}) · {onlineRuntimeDeviceCount} connecté(s)</p><button type="button" onClick={() => void createRuntimeEnrollment()} disabled={deviceBusy} className="inline-flex h-9 items-center gap-2 rounded-lg bg-accent px-3 text-xs font-semibold text-accent-foreground disabled:opacity-40"><Plus size={14} /> Générer le code temporaire (quand PowerShell le demande)</button></div>
          {activeRuntimeDeviceCount === 0 && runtimeDevicesLoaded && !runtimeDeviceError && <div className="mt-3 rounded-xl border border-amber-500/25 bg-amber-500/5 p-3"><p className="text-xs font-semibold">Aucun appareil actif associé à ce compte</p><p className="mt-1 text-[10px] leading-5 text-muted">{runtimeDevices.length > 0 ? "Les anciennes associations visibles ci-dessous sont révoquées. Réassocie ce PC avec une nouvelle clé sécurisée ; les projets locaux seront conservés." : "Ce PC n&apos;apparaît pas encore dans le registre. Tu peux l&apos;associer avec un nouveau code temporaire sans supprimer les fichiers de tes projets."}</p><button type="button" onClick={() => void copyRuntimeInstallCommand(true)} className="mt-2 inline-flex h-9 items-center gap-2 rounded-lg border border-border bg-background px-3 text-[10px] font-semibold hover:bg-surface-secondary"><RefreshCw size={13}/> Réassocier ce PC</button></div>}
          <div className="mt-3 rounded-xl border border-border bg-surface-secondary p-3">
            <p className="text-xs font-semibold">Installer Oria Runtime sur cet ordinateur</p>
            <p className="mt-2 text-[10px] leading-5 text-muted">L&apos;installation se fait une seule fois. OpenCode est inclus et sera démarré discrètement par Oria. OpenCode est inclus ; aucun Python, Node.js, npm, pip, WinGet, MSIX ou droit administrateur n&apos;est requis sur ce PC.</p>
            <div className="mt-3 rounded-lg border border-border bg-background p-3">
              <p className="text-[11px] font-semibold">Étape 1 — Copier la commande</p>
              <button type="button" onClick={() => void copyRuntimeInstallCommand()} className="mt-2 inline-flex h-9 items-center gap-2 rounded-lg bg-accent px-3 text-xs font-semibold text-accent-foreground hover:opacity-90">
                <Monitor size={13} /> Copier la commande d&apos;installation
              </button>
              <p className="mt-2 text-[10px] leading-5 text-muted">La commande utilise le site Oria actuellement ouvert pour télécharger l&apos;installateur officiel.</p>
            </div>
            <div className="mt-2 rounded-lg border border-border bg-background p-3">
              <p className="text-[11px] font-semibold">Étape 2 — Ouvrir Windows PowerShell</p>
              <p className="mt-1 text-[10px] leading-5 text-muted">Sur Windows, ouvre le menu Démarrer, tape « Windows PowerShell », puis ouvre l&apos;application normalement. Ne choisis pas « Exécuter en tant qu&apos;administrateur ». N&apos;utilise ni CMD ni PowerShell ISE.</p>
            </div>
            <div className="mt-2 rounded-lg border border-border bg-background p-3">
              <p className="text-[11px] font-semibold">Étape 3 — Lancer l&apos;installation</p>
              <p className="mt-1 text-[10px] leading-5 text-muted">Dans la fenêtre PowerShell, à l&apos;invite qui ressemble à <code>PS C:\Users\...&gt;</code>, colle la commande avec Ctrl+V, puis appuie sur Entrée. Tu n&apos;as pas besoin de changer de dossier. Garde la fenêtre ouverte pendant le téléchargement et les vérifications.</p>
            </div>
            <div className="mt-2 rounded-lg border border-border bg-background p-3">
              <p className="text-[11px] font-semibold">Étape 4 — Générer le code au bon moment</p>
              <p className="mt-1 text-[10px] leading-5 text-muted">Attends que PowerShell affiche « Association sécurisée » puis demande le code temporaire. Reviens ici et clique alors sur le bouton de génération situé en haut de cette fenêtre. Cela évite que le code expire pendant le téléchargement.</p>
              <p className="mt-1 text-[10px] leading-5 text-muted">Quand le code est affiché, copie-le avec le bouton ci-dessous. Reviens dans PowerShell, clique dans la fenêtre, colle avec Ctrl+V et appuie sur Entrée. Les caractères ne s&apos;affichent pas : c&apos;est normal, la saisie est masquée. Le code n&apos;est pas une commande et ne doit pas être ajouté à la première ligne.</p>
              <p className="mt-2 text-[10px] leading-5 text-muted">Utilise le bouton « Générer le code temporaire (quand PowerShell le demande) » situé en haut de cette fenêtre.</p>
            </div>
            <p className="mt-2 text-[10px] leading-4 text-muted">Compatible Windows 11 x64 et Windows 10 sous ESU/LTSC. Windows ARM64 n&apos;est pas encore pris en charge. ne désactive jamais les protections du PC (SmartScreen ou Defender). Un avertissement Windows peut apparaître sur un exécutable non signé.</p>
          </div>
          {enrollmentCode && (
            <div className="mt-3 rounded-xl border border-border bg-surface-secondary p-3">
              <p className="text-xs font-semibold">Code temporaire — à coller dans PowerShell maintenant</p>
              <code className="mt-2 block break-all rounded-lg border border-border bg-background p-3 text-xs">{enrollmentCode.enrollment_token}</code>
              <p className="mt-2 text-[10px] text-muted">Valable {Math.max(1, Math.ceil(enrollmentCode.expires_in / 60))} minute(s), jusqu&apos;au {formatDate(enrollmentCode.expires_at)}. Utilise-le immédiatement et uniquement sur ce PC.</p>
              <button type="button" onClick={() => void copyRuntimeEnrollmentToken()} className="mt-3 inline-flex h-9 items-center gap-2 rounded-lg border border-border bg-background px-3 text-xs font-semibold hover:bg-surface">
                <Copy size={13} /> Copier le code temporaire
              </button>
              <p className="mt-2 text-[10px] leading-4 text-muted">Colle ce code dans l&apos;invite PowerShell déjà ouverte qui attend la saisie masquée, puis appuie sur Entrée. Ne le colle pas dans la commande d&apos;installation.</p>
            </div>
          )}
          <div className="mt-4 space-y-2">{runtimeDevices.length === 0 ? <div className="rounded-xl border border-dashed border-border p-6 text-center"><Monitor size={22} className="mx-auto text-muted"/><p className="mt-2 text-xs font-medium">{runtimeDeviceError ? "État des appareils indisponible" : runtimeDevicesLoaded ? "Aucun PC associé à ce compte" : "Recherche des appareils…"}</p><p className="mt-1 text-[10px] text-muted">{runtimeDeviceError || (runtimeDevicesLoaded ? "Génère un code temporaire pour associer un nouveau Runtime Windows." : "Oria interroge le registre sécurisé des appareils.")}</p>{runtimeDeviceError && <button type="button" onClick={() => void loadRuntimeDevices().catch(() => undefined)} className="mt-3 inline-flex h-8 items-center gap-2 rounded-lg border border-border px-3 text-[10px] font-semibold hover:bg-surface-secondary"><RefreshCw size={12}/> Réessayer</button>}</div> : runtimeDevices.map((device) => { const online = isRuntimeDeviceOnline(device, currentTimestamp); return <article key={device.id} className="flex flex-wrap items-center justify-between gap-3 rounded-xl border border-border p-3"><div className="flex min-w-0 items-center gap-3"><div className="grid size-9 shrink-0 place-items-center rounded-lg bg-surface-secondary"><Monitor size={16}/></div><div className="min-w-0"><p className="truncate text-xs font-semibold">{device.device_name}</p><p className="mt-1 text-[10px] text-muted">Windows · Runtime {device.runtime_version} · {online ? "Connecté" : device.status === "active" ? "Hors ligne" : "Révoqué"}</p><p className="mt-1 text-[9px] text-muted">Dernier contact : {formatDate(device.last_seen_at)}</p></div></div>{device.status === "active" && <button type="button" onClick={() => void revokeRuntimeDevice(device)} disabled={deviceBusy} className="h-8 rounded-lg border border-border px-3 text-[10px] font-semibold text-muted hover:bg-surface-secondary disabled:opacity-40">Révoquer</button>}</article>; })}</div>
          <div className="mt-5 flex justify-end"><button type="button" onClick={() => { setShowDeviceManager(false); setEnrollmentCode(null); }} className="h-9 rounded-lg border border-border px-3 text-xs font-semibold">Fermer</button></div>
        </section>
      </div>}

      {creatingProject && <div role="dialog" aria-modal="true" aria-labelledby="oria-code-new-project-title" className="fixed inset-0 z-50 grid place-items-center bg-black/60 p-4"><form onSubmit={handleCreateProject} className="w-full max-w-md rounded-2xl border border-border bg-surface p-5 shadow-2xl"><div className="flex items-center justify-between gap-3"><div><p className="text-[10px] font-semibold uppercase tracking-[0.18em] text-muted">ORIA CODE</p><h2 id="oria-code-new-project-title" className="mt-1 text-lg font-semibold">Nouveau projet</h2></div><button type="button" onClick={() => setCreatingProject(false)} className="grid size-8 place-items-center rounded-lg text-muted hover:bg-surface-secondary"><X size={16} /></button></div><label htmlFor="oria-code-project-name" className="mt-5 block text-xs font-semibold">Nom du projet</label><input id="oria-code-project-name" autoFocus required minLength={2} maxLength={80} value={projectName} onChange={(event) => setProjectName(event.target.value)} placeholder="Mon application" className="mt-2 h-10 w-full rounded-lg border border-border bg-background px-3 text-sm outline-none focus:border-muted-strong" /><label htmlFor="oria-code-project-description" className="mt-4 block text-xs font-semibold">Description <span className="font-normal text-muted">(facultatif)</span></label><textarea id="oria-code-project-description" rows={3} maxLength={1000} value={projectDescription} onChange={(event) => setProjectDescription(event.target.value)} placeholder="Décrivez brièvement votre projet…" className="mt-2 w-full resize-y rounded-lg border border-border bg-background p-3 text-sm outline-none focus:border-muted-strong" /><div className="mt-5 flex justify-end gap-2"><button type="button" onClick={() => setCreatingProject(false)} className="h-10 rounded-lg border border-border px-3 text-xs font-semibold">Annuler</button><button type="submit" disabled={working || projectName.trim().length < 2} className="inline-flex h-10 items-center gap-2 rounded-lg bg-accent px-4 text-xs font-semibold text-accent-foreground disabled:opacity-40">{working && <Loader2 size={14} className="animate-spin" />} Créer le projet</button></div></form></div>}
    </main>
  );
}
