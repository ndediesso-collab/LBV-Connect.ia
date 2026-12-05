"use client";

import Link from "next/link";
import { useCallback, useEffect, useMemo, useState, type FormEvent } from "react";
import {
  ArrowLeft,
  BarChart3,
  Building2,
  Check,
  Clock3,
  Globe,
  LoaderCircle,
  Mail,
  MessageCircle,
  Plus,
  Package,
  Search,
  Send,
  Pencil,
  Trash2,
  Table2,
  List,
  Ticket,
  UserRound,
  Users,
  Wallet,
  X,
} from "lucide-react";
import { createClient } from "@/lib/supabase/client";

const API_URL = (process.env.NEXT_PUBLIC_API_URL || "https://lbv-connect-api.onrender.com").replace(/\/$/, "");
const PAGE_SIZE = 25;

type Business = {
  id: string;
  name: string;
  legal_name?: string | null;
  description?: string | null;
  business_type?: string | null;
  currency: string;
  country_code: string;
  timezone?: string;
  member_role?: string;
  membership_status?: string;
};

type Customer = {
  id: string;
  business_id: string;
  display_name: string;
  company_name: string | null;
  notes?: string | null;
  primary_phone?: string | null;
  primary_email?: string | null;
  status: CustomerStatus;
  source_channel: string;
  created_at: string;
  updated_at: string;
  identity_count?: number;
  last_activity_at?: string | null;
};

type CustomerStatus = "lead" | "customer" | "inactive" | "archived";
type CustomerDraft = { display_name: string; company_name: string; notes: string; status: CustomerStatus };
type IdentityType = "email" | "phone" | "handle" | "external_id";
type Channel = "manual" | "web" | "whatsapp" | "instagram" | "tiktok" | "phone" | "email" | "in_person" | "other";

type Identity = {
  id: string;
  channel: Channel;
  identity_type: IdentityType;
  value_display: string;
  is_primary: boolean;
  verified_at: string | null;
};

type Activity = {
  id: string;
  activity_type: string;
  channel: Channel | null;
  direction: "inbound" | "outbound" | "internal";
  subject: string | null;
  content: string | null;
  occurred_at: string;
  created_at: string;
};

type CustomerDetail = {
  customer: Customer;
  identities: Identity[];
};

type MemberContext = { role: string; status: string };

const STATUS_LABELS: Record<CustomerStatus, string> = {
  lead: "Prospect",
  customer: "Client",
  inactive: "Inactif",
  archived: "Archivé",
};

const CHANNEL_LABELS: Record<string, string> = {
  manual: "Saisie manuelle",
  web: "Site web",
  whatsapp: "WhatsApp",
  instagram: "Instagram",
  tiktok: "TikTok",
  phone: "Téléphone",
  email: "E-mail",
  in_person: "En personne",
  other: "Autre",
};

const BUSINESS_TYPE_LABELS: Record<string, string> = {
  car_rental: "Location de véhicules",
  retail: "Commerce / boutique",
  events: "Événementiel",
  restaurant: "Restauration",
  services: "Prestations de services",
  other: "Autre activité",
};

const ACTIVITY_LABELS: Record<string, string> = {
  note: "Note",
  call: "Appel consigné",
  email: "E-mail consigné",
  message: "Message consigné",
  meeting: "Rendez-vous consigné",
  request: "Demande reçue",
  system: "Système",
  status_change: "Changement de statut",
  other: "Autre échange",
};

function formatDate(value?: string | null) {
  if (!value) return "Aucune activité";
  const date = new Date(value);
  if (Number.isNaN(date.getTime())) return "Date indisponible";
  return new Intl.DateTimeFormat("fr-GA", {
    day: "2-digit",
    month: "short",
    year: "numeric",
    hour: "2-digit",
    minute: "2-digit",
  }).format(date);
}

function channelIcon(channel: string) {
  if (channel === "whatsapp") return <MessageCircle size={15} />;
  if (channel === "instagram") return <span className="text-xs font-bold" aria-label="Instagram">@</span>;
  if (channel === "email") return <Mail size={15} />;
  if (channel === "web") return <Globe size={15} />;
  return <UserRound size={15} />;
}

export default function OriaCommercePage() {
  const supabase = useMemo(() => createClient(), []);
  const [businesses, setBusinesses] = useState<Business[]>([]);
  const [businessId, setBusinessId] = useState("");
  const [businessRole, setBusinessRole] = useState("");
  const [businessRoleBusinessId, setBusinessRoleBusinessId] = useState("");
  const [customers, setCustomers] = useState<Customer[]>([]);
  const [customerDrafts, setCustomerDrafts] = useState<Record<string, CustomerDraft>>({});
  const [viewMode, setViewMode] = useState<"table" | "list">("table");
  const [selectedCustomerId, setSelectedCustomerId] = useState("");
  const [detail, setDetail] = useState<CustomerDetail | null>(null);
  const [activities, setActivities] = useState<Activity[]>([]);
  const [loading, setLoading] = useState(true);
  const [listLoading, setListLoading] = useState(false);
  const [detailLoading, setDetailLoading] = useState(false);
  const [saving, setSaving] = useState(false);
  const [error, setError] = useState("");
  const [notice, setNotice] = useState("");
  const [searchInput, setSearchInput] = useState("");
  const [activeSearch, setActiveSearch] = useState("");
  const [statusFilter, setStatusFilter] = useState("");
  const [offset, setOffset] = useState(0);
  const [canLoadMore, setCanLoadMore] = useState(false);
  const [showCreateCustomer, setShowCreateCustomer] = useState(false);
  const [showCreateBusiness, setShowCreateBusiness] = useState(false);
  const [showEditCustomer, setShowEditCustomer] = useState(false);
  const [showEditBusiness, setShowEditBusiness] = useState(false);
  const [editingIdentityId, setEditingIdentityId] = useState("");

  const [newBusiness, setNewBusiness] = useState({
    name: "", business_type: "services", description: "",
    country_code: "GA", currency: "XAF", timezone: "Africa/Libreville",
  });
  const [editBusiness, setEditBusiness] = useState({
    name: "", business_type: "other", description: "",
    country_code: "GA", currency: "XAF", timezone: "Africa/Libreville",
  });
  const [newCustomer, setNewCustomer] = useState({
    display_name: "",
    company_name: "",
    notes: "",
    source_channel: "manual" as Channel,
  });
  const [editCustomer, setEditCustomer] = useState({
    display_name: "",
    company_name: "",
    notes: "",
  });
  const [editIdentity, setEditIdentity] = useState({
    channel: "manual" as Channel, identity_type: "phone" as IdentityType,
    value: "", is_primary: false,
  });
  const [newIdentity, setNewIdentity] = useState({
    channel: "whatsapp" as Channel,
    identity_type: "phone" as IdentityType,
    value: "",
    is_primary: false,
  });
  const [newActivity, setNewActivity] = useState({
    activity_type: "note",
    channel: "manual" as Channel,
    direction: "internal" as "inbound" | "outbound" | "internal",
    subject: "",
    content: "",
  });

  const api = useCallback(async <T,>(path: string, init: RequestInit = {}): Promise<T> => {
    const { data: { session } } = await supabase.auth.getSession();
    if (!session?.user?.id || !session.access_token) {
      throw new Error("Session ORIA expirée. Reconnecte-toi pour accéder à Commerce.");
    }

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
      throw new Error("Le backend ORIA est inaccessible. Vérifie le déploiement et la configuration API.");
    }

    const payload = await response.json().catch(() => ({}));
    if (!response.ok) {
      throw new Error(typeof payload.detail === "string" ? payload.detail : "Une erreur est survenue.");
    }
    return payload as T;
  }, [supabase]);

  const loadBusinesses = useCallback(async () => {
    const payload = await api<{ businesses: Business[] }>("/commerce/activities");
    const rows = Array.isArray(payload.businesses) ? payload.businesses : [];
    setBusinesses(rows);
    setBusinessId(current => current && rows.some(row => row.id === current) ? current : rows[0]?.id || "");
    if (rows.length === 0) setShowCreateBusiness(true);
  }, [api]);

  useEffect(() => {
    let active = true;
    // Data is loaded asynchronously after mount; the callback updates the page when it resolves.
    // eslint-disable-next-line react-hooks/set-state-in-effect
    void loadBusinesses()
      .catch(err => { if (active) setError(err instanceof Error ? err.message : "Impossible de charger les entreprises."); })
      .finally(() => { if (active) setLoading(false); });
    return () => { active = false; };
  }, [loadBusinesses]);

  useEffect(() => {
    if (!businessId) return;
    let active = true;
    void api<{ member: MemberContext }>(`/commerce/businesses/${businessId}`)
      .then(payload => {
        if (!active) return;
        setBusinessRole(payload.member?.role || "");
        setBusinessRoleBusinessId(businessId);
      })
      .catch(err => { if (active) setError(err instanceof Error ? err.message : "Impossible de vérifier les permissions."); });
    return () => { active = false; };
  }, [api, businessId]);

  const loadCustomers = useCallback(async () => {
    if (!businessId) return;
    setListLoading(true);
    setError("");
    try {
      const params = new URLSearchParams({ limit: String(PAGE_SIZE), offset: String(offset) });
      if (activeSearch) params.set("search", activeSearch);
      if (statusFilter) params.set("status", statusFilter);
      const payload = await api<{ customers: Customer[] }>(
        `/commerce/businesses/${businessId}/customers?${params.toString()}`,
      );
      const rows = Array.isArray(payload.customers) ? payload.customers : [];
      setCustomers(rows);
      setCustomerDrafts(Object.fromEntries(rows.map(row => [row.id, {
        display_name: row.display_name,
        company_name: row.company_name || "",
        notes: row.notes || "",
        status: row.status,
      }])));
      setCanLoadMore(rows.length === PAGE_SIZE);
      setSelectedCustomerId(current => current && rows.some(row => row.id === current) ? current : rows[0]?.id || "");
    } catch (err) {
      setError(err instanceof Error ? err.message : "Impossible de charger les clients.");
    } finally {
      setListLoading(false);
    }
  }, [api, businessId, activeSearch, statusFilter, offset]);

  useEffect(() => {
    // loadCustomers waits for the API before updating the rendered list.
    // eslint-disable-next-line react-hooks/set-state-in-effect
    void loadCustomers();
  }, [loadCustomers]);

  const loadCustomerDetail = useCallback(async (customerId: string) => {
    if (!businessId || !customerId) return;
    setDetailLoading(true);
    try {
      const [customerPayload, activityPayload] = await Promise.all([
        api<CustomerDetail>(`/commerce/businesses/${businessId}/customers/${customerId}`),
        api<{ activities: Activity[] }>(
          `/commerce/businesses/${businessId}/customers/${customerId}/activities?limit=50&offset=0`,
        ),
      ]);
      setDetail(customerPayload);
      setActivities(Array.isArray(activityPayload.activities) ? activityPayload.activities : []);
    } catch (err) {
      setError(err instanceof Error ? err.message : "Impossible de charger la fiche client.");
    } finally {
      setDetailLoading(false);
    }
  }, [api, businessId]);

  useEffect(() => {
    if (!selectedCustomerId) return;
    // loadCustomerDetail updates state after its API requests resolve.
    // eslint-disable-next-line react-hooks/set-state-in-effect
    void loadCustomerDetail(selectedCustomerId);
  }, [loadCustomerDetail, selectedCustomerId]);

  const refreshCurrentCustomer = useCallback(async () => {
    if (selectedCustomerId) await loadCustomerDetail(selectedCustomerId);
    await loadCustomers();
  }, [loadCustomerDetail, loadCustomers, selectedCustomerId]);

  const canWrite = businessRoleBusinessId === businessId && businessRole !== "" && businessRole !== "reader";
  const canManageActivity = businessRoleBusinessId === businessId && (businessRole === "owner" || businessRole === "admin");
  const selectedBusiness = businesses.find(item => item.id === businessId) || null;

  async function createBusiness(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    setSaving(true);
    setError("");
    setNotice("");
    try {
      const payload = await api<{ id: string; name: string }>("/commerce/activities", {
        method: "POST",
        body: JSON.stringify(newBusiness),
      });
      await loadBusinesses();
      setBusinessId(payload.id);
      setShowCreateBusiness(false);
      setNewBusiness({ name: "", business_type: "services", description: "", country_code: "GA", currency: "XAF", timezone: "Africa/Libreville" });
      setNotice("Activité créée. Tu peux maintenant enregistrer tes premiers clients.");
    } catch (err) {
      setError(err instanceof Error ? err.message : "Impossible de créer l'entreprise.");
    } finally {
      setSaving(false);
    }
  }

  async function updateBusiness(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    if (!businessId) return;
    setSaving(true); setError("");
    try {
      await api("/commerce/activities/" + businessId, {
        method: "PATCH",
        body: JSON.stringify({ name: editBusiness.name.trim(), business_type: editBusiness.business_type,
          description: editBusiness.description.trim() || null, country_code: editBusiness.country_code.toUpperCase(),
          currency: editBusiness.currency.toUpperCase(), timezone: editBusiness.timezone }),
      });
      setShowEditBusiness(false);
      await loadBusinesses();
      setNotice("Informations de l'activité mises à jour.");
    } catch (err) {
      setError(err instanceof Error ? err.message : "Impossible de modifier l'activité.");
    } finally { setSaving(false); }
  }

  function openActivityEditor() {
    if (!selectedBusiness) return;
    setEditBusiness({ name: selectedBusiness.name, business_type: selectedBusiness.business_type || "other",
      description: selectedBusiness.description || "", country_code: selectedBusiness.country_code || "GA",
      currency: selectedBusiness.currency || "XAF", timezone: selectedBusiness.timezone || "Africa/Libreville" });
    setShowEditBusiness(true);
  }

  async function createCustomer(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    if (!businessId) return;
    setSaving(true);
    setError("");
    try {
      const payload = await api<{ customer: Customer }>(`/commerce/businesses/${businessId}/customers`, {
        method: "POST",
        body: JSON.stringify(newCustomer),
      });
      setShowCreateCustomer(false);
      setNewCustomer({ display_name: "", company_name: "", notes: "", source_channel: "manual" });
      setOffset(0);
      setSelectedCustomerId(payload.customer.id);
      setNotice("Fiche client créée.");
      await loadCustomers();
      setSelectedCustomerId(payload.customer.id);
    } catch (err) {
      setError(err instanceof Error ? err.message : "Impossible de créer la fiche client.");
    } finally {
      setSaving(false);
    }
  }

  async function addIdentity(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    if (!businessId || !selectedCustomerId) return;
    setSaving(true);
    setError("");
    try {
      await api(`/commerce/businesses/${businessId}/customers/${selectedCustomerId}/identities`, {
        method: "POST",
        body: JSON.stringify(newIdentity),
      });
      setNewIdentity({ channel: "whatsapp", identity_type: "phone", value: "", is_primary: false });
      setNotice("Coordonnée ajoutée à ce canal.");
      await refreshCurrentCustomer();
    } catch (err) {
      setError(err instanceof Error ? err.message : "Impossible d'ajouter cette coordonnée.");
    } finally {
      setSaving(false);
    }
  }

  function updateCustomerDraft<K extends keyof CustomerDraft>(customerId: string, key: K, value: CustomerDraft[K]) {
    setCustomerDrafts(current => ({
      ...current,
      [customerId]: { ...(current[customerId] || { display_name: "", company_name: "", notes: "", status: "lead" }), [key]: value },
    }));
  }

  async function saveCustomerRow(customer: Customer) {
    if (!businessId) return;
    const draft = customerDrafts[customer.id];
    if (!draft || !draft.display_name.trim()) { setError("Le nom du client est obligatoire."); return; }
    setSaving(true); setError("");
    try {
      await api("/commerce/businesses/" + businessId + "/customers/" + customer.id, {
        method: "PATCH", body: JSON.stringify({ display_name: draft.display_name.trim(),
          company_name: draft.company_name.trim() || null, notes: draft.notes.trim() || null, status: draft.status }),
      });
      setNotice("Fiche de " + draft.display_name.trim() + " mise à jour.");
      await loadCustomers();
      if (selectedCustomerId === customer.id) await loadCustomerDetail(customer.id);
    } catch (err) { setError(err instanceof Error ? err.message : "Impossible d'enregistrer cette fiche."); }
    finally { setSaving(false); }
  }

  function openIdentityEditor(identity: Identity) {
    setEditingIdentityId(identity.id);
    setEditIdentity({ channel: identity.channel, identity_type: identity.identity_type,
      value: identity.value_display, is_primary: identity.is_primary });
  }

  async function saveIdentity(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    if (!businessId || !selectedCustomerId || !editingIdentityId) return;
    setSaving(true); setError("");
    try {
      await api("/commerce/businesses/" + businessId + "/customers/" + selectedCustomerId + "/identities/" + editingIdentityId,
        { method: "PATCH", body: JSON.stringify(editIdentity) });
      setEditingIdentityId(""); setNotice("Coordonnée mise à jour."); await refreshCurrentCustomer();
    } catch (err) { setError(err instanceof Error ? err.message : "Impossible de modifier cette coordonnée."); }
    finally { setSaving(false); }
  }

  async function deleteIdentity(identity: Identity) {
    if (!businessId || !selectedCustomerId) return;
    if (!window.confirm("Supprimer la coordonnée " + identity.value_display + " ?")) return;
    setSaving(true); setError("");
    try {
      await api("/commerce/businesses/" + businessId + "/customers/" + selectedCustomerId + "/identities/" + identity.id, { method: "DELETE" });
      if (editingIdentityId === identity.id) setEditingIdentityId("");
      setNotice("Coordonnée supprimée."); await refreshCurrentCustomer();
    } catch (err) { setError(err instanceof Error ? err.message : "Impossible de supprimer cette coordonnée."); }
    finally { setSaving(false); }
  }

  async function addActivity(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    if (!businessId || !selectedCustomerId) return;
    setSaving(true);
    setError("");
    try {
      await api(`/commerce/businesses/${businessId}/customers/${selectedCustomerId}/activities`, {
        method: "POST",
        body: JSON.stringify(newActivity),
      });
      setNewActivity({ activity_type: "note", channel: "manual", direction: "internal", subject: "", content: "" });
      setNotice("Interaction ajoutée à l'historique.");
      await refreshCurrentCustomer();
    } catch (err) {
      setError(err instanceof Error ? err.message : "Impossible d'ajouter cette interaction.");
    } finally {
      setSaving(false);
    }
  }

  async function updateStatus(status: CustomerStatus) {
    if (!businessId || !selectedCustomerId) return;
    setSaving(true);
    setError("");
    try {
      await api(`/commerce/businesses/${businessId}/customers/${selectedCustomerId}`, {
        method: "PATCH",
        body: JSON.stringify({ status }),
      });
      setNotice("Statut du client mis à jour.");
      await refreshCurrentCustomer();
    } catch (err) {
      setError(err instanceof Error ? err.message : "Impossible de modifier le statut.");
    } finally {
      setSaving(false);
    }
  }

  function openCustomerEditor() {
    if (!detail) return;
    setEditCustomer({
      display_name: detail.customer.display_name,
      company_name: detail.customer.company_name || "",
      notes: detail.customer.notes || "",
    });
    setShowEditCustomer(true);
  }

  async function saveCustomerEdits(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    if (!businessId || !selectedCustomerId) return;
    setSaving(true);
    setError("");
    try {
      await api(`/commerce/businesses/${businessId}/customers/${selectedCustomerId}`, {
        method: "PATCH",
        body: JSON.stringify({
          display_name: editCustomer.display_name,
          company_name: editCustomer.company_name.trim() || null,
          notes: editCustomer.notes.trim() || null,
        }),
      });
      setShowEditCustomer(false);
      setNotice("Fiche client mise à jour.");
      await refreshCurrentCustomer();
    } catch (err) {
      setError(err instanceof Error ? err.message : "Impossible de mettre à jour la fiche client.");
    } finally {
      setSaving(false);
    }
  }

  function submitSearch(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    setOffset(0);
    setActiveSearch(searchInput.trim());
  }

  function channelOptions() {
    return Object.entries(CHANNEL_LABELS).map(([value, label]) => (
      <option key={value} value={value}>{label}</option>
    ));
  }

  return (
    <main className="min-h-screen bg-background text-foreground">
      <header className="sticky top-0 z-30 border-b border-border bg-background/90 backdrop-blur-xl">
        <div className="mx-auto flex max-w-[1500px] items-center justify-between gap-3 px-4 py-3 sm:px-6">
          <div className="flex min-w-0 items-center gap-3">
            <Link href="/chat" aria-label="Retour au chat" className="grid size-9 shrink-0 place-items-center rounded-xl border border-border hover:bg-surface-secondary">
              <ArrowLeft size={17} />
            </Link>
            <div className="grid size-9 shrink-0 place-items-center rounded-xl bg-foreground text-background">
              <Building2 size={19} />
            </div>
            <div className="min-w-0">
              <p className="text-sm font-semibold tracking-tight">ORIA <span className="font-normal text-muted">/ Activité</span></p>
              <p className="hidden text-[11px] text-muted sm:block">Gestion de votre activité</p>
            </div>
          </div>
          <div className="flex items-center gap-2">
            <Link href="/commerce/operations" className="hidden rounded-xl border border-border px-3 py-2 text-xs font-semibold hover:bg-surface-secondary sm:inline-flex">Opérations</Link>
            <Link href="/commerce/bilan-commercial" className="hidden rounded-xl border border-border px-3 py-2 text-xs font-semibold hover:bg-surface-secondary sm:inline-flex">Bilan commercial</Link>
            <Link href="/commerce/catalogue" className="hidden rounded-xl border border-border px-3 py-2 text-xs font-semibold hover:bg-surface-secondary sm:inline-flex">Catalogue</Link>
            <Link href="/commerce/demandes" className="hidden rounded-xl border border-border px-3 py-2 text-xs font-semibold hover:bg-surface-secondary sm:inline-flex">Demandes Assistant</Link>
            <Link href="/assistant" className="hidden rounded-xl border border-border px-3 py-2 text-xs font-semibold hover:bg-surface-secondary sm:inline-flex">ORIA Assistant</Link>
            {businesses.length > 0 && (
              <select
                aria-label="Activité active"
                value={businessId}
                onChange={event => { setBusinessId(event.target.value); setSelectedCustomerId(""); }}
                className="max-w-[180px] rounded-xl border border-border bg-surface px-3 py-2 text-xs font-semibold sm:max-w-[240px]"
              >
                {businesses.map(item => <option key={item.id} value={item.id}>{item.name}</option>)}
              </select>
            )}
            <button type="button" onClick={() => setShowCreateBusiness(true)} className="inline-flex items-center gap-1.5 rounded-xl bg-foreground px-3 py-2 text-xs font-semibold text-background hover:opacity-85">
              <Plus size={14} /><span className="hidden sm:inline">Créer mon activité</span>
            </button>
          </div>
        </div>
      </header>

      <div className="mx-auto max-w-[1500px] px-4 py-6 sm:px-6 lg:py-8">
        <div className="mb-6 flex flex-wrap items-end justify-between gap-4">
          <div>
            <p className="text-[11px] font-semibold uppercase tracking-[0.2em] text-muted">{BUSINESS_TYPE_LABELS[selectedBusiness?.business_type || ""] || "ACTIVITÉ"}</p>
            <h1 className="mt-2 text-2xl font-semibold tracking-tight sm:text-3xl">Clients</h1>
            <p className="mt-1 text-sm text-muted">Consulte et mets à jour les fiches de tes clients et leur historique.</p>
          </div>
          <div className="flex flex-wrap items-center gap-2">
            {businessId && canManageActivity && <button type="button" onClick={openActivityEditor} className="inline-flex items-center gap-2 rounded-xl border border-border px-3 py-3 text-xs font-semibold hover:bg-surface-secondary"><Pencil size={14} />Modifier l&apos;activité</button>}
            <button type="button" onClick={() => setViewMode(value => value === "table" ? "list" : "table")} className="inline-flex items-center gap-2 rounded-xl border border-border px-3 py-3 text-xs font-semibold hover:bg-surface-secondary">{viewMode === "table" ? <List size={15} /> : <Table2 size={15} />}{viewMode === "table" ? "Vue détaillée" : "Tableau clients"}</button>
            <Link href="/commerce/operations" className="inline-flex items-center gap-2 rounded-xl border border-border px-3 py-3 text-xs font-semibold hover:bg-surface-secondary">
              <Wallet size={15} /> Opérations
            </Link>
            <Link href="/commerce/bilan-commercial" className="inline-flex items-center gap-2 rounded-xl border border-border px-3 py-3 text-xs font-semibold hover:bg-surface-secondary">
              <BarChart3 size={15} /> Bilan commercial
            </Link>
            <Link href="/commerce/catalogue" className="inline-flex items-center gap-2 rounded-xl border border-border px-3 py-3 text-xs font-semibold hover:bg-surface-secondary">
              <Package size={15} /> Catalogue
            </Link>
            <Link href="/commerce/demandes" className="inline-flex items-center gap-2 rounded-xl border border-border px-3 py-3 text-xs font-semibold hover:bg-surface-secondary">
              <MessageCircle size={15} /> Demandes Assistant
            </Link>
            <Link href="/commerce/billetterie" className="inline-flex items-center gap-2 rounded-xl border border-border px-3 py-3 text-xs font-semibold hover:bg-surface-secondary">
              <Ticket size={15} /> Billetterie
            </Link>
            {businessId && canWrite && (
              <button type="button" onClick={() => setShowCreateCustomer(true)} className="inline-flex items-center gap-2 rounded-xl bg-foreground px-4 py-3 text-sm font-semibold text-background transition hover:opacity-85">
                <Plus size={16} /> Nouveau client
              </button>
            )}
          </div>
        </div>

        {error && (
          <div role="alert" className="mb-4 flex items-start justify-between gap-3 rounded-xl border border-red-300 bg-red-50 px-4 py-3 text-sm text-red-800">
            <span>{error}</span>
            <button type="button" onClick={() => setError("")} aria-label="Fermer le message"><X size={16} /></button>
          </div>
        )}
        {notice && (
          <div role="status" className="mb-4 flex items-center justify-between gap-3 rounded-xl border border-border bg-surface-secondary px-4 py-3 text-sm">
            <span className="inline-flex items-center gap-2"><Check size={15} />{notice}</span>
            <button type="button" onClick={() => setNotice("")} aria-label="Fermer le message"><X size={16} /></button>
          </div>
        )}

        {loading ? (
          <div className="flex min-h-[360px] items-center justify-center gap-3 text-sm text-muted"><LoaderCircle size={18} className="animate-spin" />Chargement de ton espace Commerce…</div>
        ) : businesses.length === 0 ? (
          <section className="mx-auto max-w-xl rounded-3xl border border-border bg-surface p-6 text-center shadow-sm sm:p-10">
            <span className="mx-auto grid size-14 place-items-center rounded-2xl bg-surface-secondary"><Building2 size={25} /></span>
            <h2 className="mt-5 text-xl font-semibold">Crée ton activité</h2>
            <p className="mt-2 text-sm leading-6 text-muted">Configure ton espace pour enregistrer tes clients et suivre ton activité professionnelle.</p>
            <button type="button" onClick={() => setShowCreateBusiness(true)} className="mt-6 rounded-xl bg-foreground px-5 py-3 text-sm font-semibold text-background">Créer mon activité</button>
          </section>
        ) : (
          viewMode === "table" ? (
            <section className="overflow-hidden rounded-2xl border border-border bg-surface">
              <div className="flex flex-wrap items-center justify-between gap-3 border-b border-border p-4">
                <div><h2 className="text-sm font-semibold">Tableau des clients</h2><p className="mt-1 text-xs text-muted">Modifie directement les informations utiles puis enregistre chaque fiche.</p></div>
                <span className="rounded-full bg-surface-secondary px-2.5 py-1 text-[11px] text-muted">{customers.length} fiche(s) affichée(s)</span>
              </div>
              <div className="flex flex-wrap items-center gap-2 border-b border-border p-4">
                <form onSubmit={submitSearch} className="flex min-w-[240px] flex-1 gap-2">
                  <label className="flex min-w-0 flex-1 items-center gap-2 rounded-xl border border-border bg-background px-3"><Search size={15} className="shrink-0 text-muted"/><input value={searchInput} onChange={event => setSearchInput(event.target.value)} placeholder="Nom, société, téléphone, e-mail…" className="min-w-0 flex-1 bg-transparent py-2.5 text-xs outline-none"/></label>
                  <button type="submit" className="rounded-xl bg-foreground px-3 text-xs font-semibold text-background">Chercher</button>
                </form>
                <select value={statusFilter} onChange={event => { setStatusFilter(event.target.value); setOffset(0); }} className="rounded-lg border border-border bg-background px-2.5 py-2.5 text-xs"><option value="">Tous les statuts</option>{Object.entries(STATUS_LABELS).map(([value,label]) => <option key={value} value={value}>{label}</option>)}</select>
                <button type="button" onClick={() => { setSearchInput(""); setActiveSearch(""); setStatusFilter(""); setOffset(0); }} className="text-xs text-muted underline underline-offset-2">Réinitialiser</button>
              </div>
              {listLoading ? <div className="p-8 text-sm text-muted">Actualisation…</div> : customers.length === 0 ? <div className="p-12 text-center"><Users size={25} className="mx-auto text-muted"/><p className="mt-3 text-sm font-semibold">Aucun client trouvé</p><p className="mt-1 text-xs text-muted">Ajoute un client pour commencer à suivre ton activité.</p></div> : (
                <div className="overflow-x-auto">
                  <table className="w-full min-w-[1180px] border-collapse text-left text-xs">
                    <thead className="bg-surface-secondary text-muted"><tr><th className="px-3 py-3 font-semibold">Nom du client</th><th className="px-3 py-3 font-semibold">Société</th><th className="px-3 py-3 font-semibold">Téléphone principal</th><th className="px-3 py-3 font-semibold">E-mail principal</th><th className="px-3 py-3 font-semibold">Notes</th><th className="px-3 py-3 font-semibold">Statut</th><th className="px-3 py-3 font-semibold">Dernière activité</th><th className="px-3 py-3 font-semibold">Action</th></tr></thead>
                    <tbody className="divide-y divide-border">
                      {customers.map(customer => {
                        const draft: CustomerDraft = customerDrafts[customer.id] || { display_name: customer.display_name, company_name: customer.company_name || "", notes: customer.notes || "", status: customer.status };
                        const changed = draft.display_name !== customer.display_name || draft.company_name !== (customer.company_name || "") || draft.notes !== (customer.notes || "") || draft.status !== customer.status;
                        return <tr key={customer.id} className="align-top hover:bg-surface-secondary/50">
                          <td className="min-w-[180px] px-3 py-2"><input aria-label="Nom du client" value={draft.display_name} onChange={event => updateCustomerDraft(customer.id,"display_name",event.target.value)} disabled={!canWrite} className="w-full rounded-lg border border-border bg-background px-2.5 py-2 font-medium disabled:border-transparent disabled:bg-transparent"/></td>
                          <td className="min-w-[150px] px-3 py-2"><input aria-label="Société du client" value={draft.company_name} onChange={event => updateCustomerDraft(customer.id,"company_name",event.target.value)} disabled={!canWrite} placeholder="—" className="w-full rounded-lg border border-border bg-background px-2.5 py-2 disabled:border-transparent disabled:bg-transparent"/></td>
                          <td className="min-w-[145px] px-3 py-2 text-muted">{customer.primary_phone || "—"}</td>
                          <td className="min-w-[180px] px-3 py-2 text-muted">{customer.primary_email || "—"}</td>
                          <td className="min-w-[210px] px-3 py-2"><input aria-label="Notes du client" value={draft.notes} onChange={event => updateCustomerDraft(customer.id,"notes",event.target.value)} disabled={!canWrite} placeholder="Ajouter une note…" className="w-full rounded-lg border border-border bg-background px-2.5 py-2 disabled:border-transparent disabled:bg-transparent"/></td>
                          <td className="min-w-[130px] px-3 py-2"><select aria-label="Statut du client" value={draft.status} onChange={event => updateCustomerDraft(customer.id,"status",event.target.value as CustomerStatus)} disabled={!canWrite} className="w-full rounded-lg border border-border bg-background px-2.5 py-2 disabled:border-transparent disabled:bg-transparent">{Object.entries(STATUS_LABELS).map(([value,label]) => <option key={value} value={value}>{label}</option>)}</select></td>
                          <td className="min-w-[135px] px-3 py-2 text-muted">{customer.last_activity_at ? formatDate(customer.last_activity_at) : "Aucune"}</td>
                          <td className="whitespace-nowrap px-3 py-2"><div className="flex items-center gap-1.5"><button type="button" onClick={() => { setSelectedCustomerId(customer.id); setViewMode("list"); }} className="rounded-lg border border-border px-2.5 py-2 text-[11px] font-semibold hover:bg-surface-secondary">Ouvrir</button>{canWrite && <button type="button" disabled={saving || !changed || !draft.display_name.trim()} onClick={() => void saveCustomerRow(customer)} className="rounded-lg bg-foreground px-2.5 py-2 text-[11px] font-semibold text-background disabled:opacity-40">Enregistrer</button>}</div></td>
                        </tr>;
                      })}
                    </tbody>
                  </table>
                </div>
              )}
              <div className="flex items-center justify-between border-t border-border px-4 py-3"><span className="text-[11px] text-muted">Page {Math.floor(offset / PAGE_SIZE) + 1}</span><div className="flex gap-2"><button type="button" disabled={offset===0||listLoading} onClick={() => setOffset(value=>Math.max(0,value-PAGE_SIZE))} className="rounded-lg border border-border px-3 py-1.5 text-xs disabled:opacity-40">Précédent</button><button type="button" disabled={!canLoadMore||listLoading} onClick={() => setOffset(value=>value+PAGE_SIZE)} className="rounded-lg border border-border px-3 py-1.5 text-xs disabled:opacity-40">Suivant</button></div></div>
            </section>
          ) : (
          <div className="grid items-start gap-5 xl:grid-cols-[minmax(340px,0.85fr)_minmax(0,1.45fr)]">
            <section className="min-w-0 overflow-hidden rounded-2xl border border-border bg-surface">
              <div className="border-b border-border p-4">
                <div className="mb-3 flex items-center justify-between gap-2">
                  <h2 className="text-sm font-semibold">Base clients</h2>
                  <span className="rounded-full bg-surface-secondary px-2.5 py-1 text-[11px] text-muted">{customers.length} affiché(s)</span>
                </div>
                <form onSubmit={submitSearch} className="flex gap-2">
                  <label className="flex min-w-0 flex-1 items-center gap-2 rounded-xl border border-border bg-background px-3">
                    <Search size={16} className="shrink-0 text-muted" />
                    <input value={searchInput} onChange={event => setSearchInput(event.target.value)} placeholder="Nom, société, téléphone, e-mail…" className="min-w-0 flex-1 bg-transparent py-2.5 text-xs outline-none" />
                  </label>
                  <button type="submit" className="rounded-xl bg-foreground px-3 text-xs font-semibold text-background">Chercher</button>
                </form>
                <div className="mt-3 flex flex-wrap items-center gap-2">
                  <select value={statusFilter} onChange={event => { setStatusFilter(event.target.value); setOffset(0); }} className="rounded-lg border border-border bg-background px-2.5 py-2 text-xs">
                    <option value="">Tous les statuts</option>
                    {Object.entries(STATUS_LABELS).map(([value, label]) => <option key={value} value={value}>{label}</option>)}
                  </select>
                  <button type="button" onClick={() => { setSearchInput(""); setActiveSearch(""); setStatusFilter(""); setOffset(0); }} className="text-xs text-muted underline underline-offset-2">Réinitialiser</button>
                </div>
              </div>

              {listLoading ? (
                <div className="flex items-center gap-2 p-6 text-sm text-muted"><LoaderCircle size={16} className="animate-spin" />Actualisation…</div>
              ) : customers.length === 0 ? (
                <div className="px-5 py-12 text-center">
                  <Users size={25} className="mx-auto text-muted" />
                  <p className="mt-3 text-sm font-semibold">Aucun client trouvé</p>
                  <p className="mt-1 text-xs leading-5 text-muted">{canWrite ? "Ajoute ton premier client pour commencer le suivi." : "Aucun résultat pour ces critères."}</p>
                  {canWrite && <button type="button" onClick={() => setShowCreateCustomer(true)} className="mt-4 rounded-lg border border-border px-3 py-2 text-xs font-semibold">Ajouter un client</button>}
                </div>
              ) : (
                <div className="divide-y divide-border">
                  {customers.map(customer => (
                    <button
                      key={customer.id}
                      type="button"
                      onClick={() => setSelectedCustomerId(customer.id)}
                      className={`block w-full p-4 text-left transition hover:bg-surface-secondary ${selectedCustomerId === customer.id ? "bg-surface-secondary" : ""}`}
                    >
                      <span className="flex items-start justify-between gap-3">
                        <span className="flex min-w-0 items-center gap-3">
                          <span className="grid size-10 shrink-0 place-items-center rounded-xl bg-surface-secondary text-sm font-semibold">{customer.display_name.trim().slice(0, 1).toUpperCase()}</span>
                          <span className="min-w-0">
                            <span className="block truncate text-sm font-semibold">{customer.display_name}</span>
                            <span className="mt-0.5 block truncate text-xs text-muted">{customer.company_name || CHANNEL_LABELS[customer.source_channel] || "Client"}</span>
                          </span>
                        </span>
                        <span className="shrink-0 rounded-full border border-border px-2 py-1 text-[10px] text-muted">{STATUS_LABELS[customer.status]}</span>
                      </span>
                      <span className="mt-3 flex items-center justify-between gap-2 pl-[52px] text-[10px] text-muted">
                        <span>{customer.identity_count || 0} coordonnée(s)</span>
                        <span>{customer.last_activity_at ? formatDate(customer.last_activity_at) : "Pas encore d'échange"}</span>
                      </span>
                    </button>
                  ))}
                </div>
              )}

              <div className="flex items-center justify-between border-t border-border px-4 py-3">
                <span className="text-[11px] text-muted">Page {Math.floor(offset / PAGE_SIZE) + 1}</span>
                <div className="flex gap-2">
                  <button type="button" disabled={offset === 0 || listLoading} onClick={() => setOffset(value => Math.max(0, value - PAGE_SIZE))} className="rounded-lg border border-border px-3 py-1.5 text-xs disabled:opacity-40">Précédent</button>
                  <button type="button" disabled={!canLoadMore || listLoading} onClick={() => setOffset(value => value + PAGE_SIZE)} className="rounded-lg border border-border px-3 py-1.5 text-xs disabled:opacity-40">Suivant</button>
                </div>
              </div>
            </section>

            <section className="min-w-0 space-y-5">
              {!selectedCustomerId ? (
                <div className="flex min-h-[440px] flex-col items-center justify-center rounded-2xl border border-dashed border-border p-8 text-center">
                  <UserRound size={30} className="text-muted" />
                  <h2 className="mt-4 text-lg font-semibold">Sélectionne un client</h2>
                  <p className="mt-2 max-w-sm text-sm leading-6 text-muted">Sa fiche, ses coordonnées par canal et l’historique commercial apparaîtront ici.</p>
                </div>
              ) : detailLoading || !detail ? (
                <div className="flex min-h-[300px] items-center justify-center gap-2 rounded-2xl border border-border text-sm text-muted"><LoaderCircle size={17} className="animate-spin" />Chargement de la fiche…</div>
              ) : (
                <>
                  <section className="rounded-2xl border border-border bg-surface p-5 sm:p-6">
                    <div className="flex flex-wrap items-start justify-between gap-4">
                      <div className="flex min-w-0 items-center gap-3">
                        <span className="grid size-12 shrink-0 place-items-center rounded-2xl bg-foreground text-lg font-semibold text-background">{detail.customer.display_name.trim().slice(0, 1).toUpperCase()}</span>
                        <div className="min-w-0">
                          <h2 className="truncate text-xl font-semibold">{detail.customer.display_name}</h2>
                          <p className="mt-1 truncate text-sm text-muted">{detail.customer.company_name || "Entreprise non renseignée"}</p>
                        </div>
                      </div>
                      <div className="flex items-center gap-2">
                        {canWrite && (
                          <button type="button" onClick={openCustomerEditor} className="rounded-xl border border-border px-3 py-2 text-xs font-semibold hover:bg-surface-secondary">Modifier</button>
                        )}
                        <select disabled={!canWrite || saving} value={detail.customer.status} onChange={event => void updateStatus(event.target.value as CustomerStatus)} className="rounded-xl border border-border bg-background px-3 py-2 text-xs font-semibold">
                          {Object.entries(STATUS_LABELS).map(([value, label]) => <option key={value} value={value}>{label}</option>)}
                        </select>
                      </div>
                    </div>
                    {detail.customer.notes && <p className="mt-5 whitespace-pre-wrap rounded-xl bg-surface-secondary p-3 text-sm leading-6">{detail.customer.notes}</p>}
                    <div className="mt-5 grid gap-3 text-xs text-muted sm:grid-cols-2">
                      <span>Créé le {formatDate(detail.customer.created_at)}</span>
                      <span>Dernière mise à jour : {formatDate(detail.customer.updated_at)}</span>
                    </div>
                  </section>

                  <section className="rounded-2xl border border-border bg-surface p-5 sm:p-6">
                    <div className="mb-4 flex items-center justify-between gap-3">
                      <div>
                        <h3 className="text-sm font-semibold">Coordonnées et identités</h3>
                        <p className="mt-1 text-xs text-muted">Chaque identité reste rattachée à son canal d’origine.</p>
                      </div>
                      <span className="rounded-full bg-surface-secondary px-2.5 py-1 text-[11px] text-muted">{detail.identities.length}</span>
                    </div>
                    {detail.identities.length === 0 ? (
                      <p className="rounded-xl bg-surface-secondary px-3 py-4 text-xs text-muted">Aucune coordonnée enregistrée pour ce client.</p>
                    ) : (
                      <div className="grid gap-2 sm:grid-cols-2">
                        {detail.identities.map(identity => (
                          <div key={identity.id} className="min-w-0 rounded-xl border border-border p-3">
                            <div className="flex items-center gap-3">
                              <span className="grid size-9 shrink-0 place-items-center rounded-lg bg-surface-secondary">{channelIcon(identity.channel)}</span>
                              <span className="min-w-0 flex-1"><span className="block truncate text-sm font-medium">{identity.value_display}</span><span className="mt-0.5 block text-[10px] text-muted">{CHANNEL_LABELS[identity.channel] || identity.channel} · {identity.identity_type}{identity.is_primary ? " · Principale" : ""}</span></span>
                              {canWrite && <div className="flex gap-1"><button type="button" onClick={() => openIdentityEditor(identity)} aria-label="Modifier la coordonnée" className="rounded-lg border border-border p-2"><Pencil size={13}/></button><button type="button" disabled={saving} onClick={() => void deleteIdentity(identity)} aria-label="Supprimer la coordonnée" className="rounded-lg border border-border p-2 text-red-600"><Trash2 size={13}/></button></div>}
                            </div>
                            {editingIdentityId === identity.id && <form onSubmit={saveIdentity} className="mt-3 grid gap-2">
                              <select value={editIdentity.channel} onChange={event => setEditIdentity(value => ({...value,channel:event.target.value as Channel}))} className="rounded-lg border border-border bg-background px-2.5 py-2 text-xs">{channelOptions()}</select>
                              <div className="grid grid-cols-[1fr_1.4fr] gap-2"><select value={editIdentity.identity_type} onChange={event => setEditIdentity(value => ({...value,identity_type:event.target.value as IdentityType}))} className="rounded-lg border border-border bg-background px-2.5 py-2 text-xs"><option value="phone">Téléphone</option><option value="email">E-mail</option><option value="handle">Identifiant / @</option><option value="external_id">ID externe</option></select><input required maxLength={320} value={editIdentity.value} onChange={event => setEditIdentity(value => ({...value,value:event.target.value}))} className="min-w-0 rounded-lg border border-border bg-background px-2.5 py-2 text-xs"/></div>
                              <label className="flex items-center gap-2 text-[11px] text-muted"><input type="checkbox" checked={editIdentity.is_primary} onChange={event => setEditIdentity(value => ({...value,is_primary:event.target.checked}))}/>Coordonnée principale de ce type</label>
                              <div className="flex justify-end gap-2"><button type="button" onClick={() => setEditingIdentityId("")} className="rounded-lg border border-border px-3 py-2 text-xs">Annuler</button><button type="submit" disabled={saving} className="rounded-lg bg-foreground px-3 py-2 text-xs font-semibold text-background">Enregistrer</button></div>
                            </form>}
                          </div>
                        ))}
                      </div>
                    )}
                    {canWrite && (
                      <form onSubmit={addIdentity} className="mt-4 grid gap-2 rounded-xl bg-surface-secondary p-3 sm:grid-cols-[1fr_1fr_1.3fr_auto]">
                        <select value={newIdentity.channel} onChange={event => setNewIdentity(value => ({ ...value, channel: event.target.value as Channel }))} className="min-w-0 rounded-lg border border-border bg-background px-2.5 py-2 text-xs">
                          {channelOptions()}
                        </select>
                        <select value={newIdentity.identity_type} onChange={event => setNewIdentity(value => ({ ...value, identity_type: event.target.value as IdentityType }))} className="min-w-0 rounded-lg border border-border bg-background px-2.5 py-2 text-xs">
                          <option value="phone">Téléphone</option><option value="email">E-mail</option><option value="handle">Identifiant / @</option><option value="external_id">ID externe</option>
                        </select>
                        <input required maxLength={320} value={newIdentity.value} onChange={event => setNewIdentity(value => ({ ...value, value: event.target.value }))} placeholder={newIdentity.identity_type === "phone" ? "+24106000000" : newIdentity.identity_type === "email" ? "contact@entreprise.ga" : newIdentity.identity_type === "handle" ? "@compte" : "Identifiant externe"} className="min-w-0 rounded-lg border border-border bg-background px-3 py-2 text-xs" />
                        <button disabled={saving} type="submit" className="inline-flex items-center justify-center gap-1 rounded-lg bg-foreground px-3 py-2 text-xs font-semibold text-background disabled:opacity-50"><Plus size={13} />Ajouter</button>
                        <label className="flex items-center gap-2 text-[11px] text-muted sm:col-span-4"><input type="checkbox" checked={newIdentity.is_primary} onChange={event => setNewIdentity(value => ({ ...value, is_primary: event.target.checked }))} />Définir comme coordonnée principale de ce type</label>
                      </form>
                    )}
                  </section>

                  <section className="rounded-2xl border border-border bg-surface p-5 sm:p-6">
                    <div className="mb-4 flex items-center justify-between gap-3">
                      <div>
                        <h3 className="text-sm font-semibold">Historique des interactions</h3>
                        <p className="mt-1 text-xs text-muted">Consigne ici les échanges qui ont déjà eu lieu avec ce client.</p>
                        <p className="mt-1 text-[11px] text-muted">Ce formulaire n&apos;envoie aucun message et ne passe aucun appel.</p>
                      </div>
                      <Clock3 size={17} className="text-muted" />
                    </div>
                    {activities.length === 0 ? (
                      <p className="rounded-xl bg-surface-secondary px-3 py-4 text-xs text-muted">Aucune interaction enregistrée pour le moment.</p>
                    ) : (
                      <div className="relative space-y-4 pl-1">
                        {activities.map(activity => (
                          <article key={activity.id} className="relative border-l border-border pl-4">
                            <span className="absolute -left-[5px] top-1 size-2 rounded-full bg-foreground" />
                            <div className="flex flex-wrap items-center justify-between gap-2">
                              <span className="text-xs font-semibold">{ACTIVITY_LABELS[activity.activity_type] || "Interaction"}</span>
                              <time className="text-[10px] text-muted">{formatDate(activity.occurred_at)}</time>
                            </div>
                            {activity.subject && <p className="mt-1 text-sm font-medium">{activity.subject}</p>}
                            {activity.content && <p className="mt-1 whitespace-pre-wrap text-xs leading-5 text-muted">{activity.content}</p>}
                            <p className="mt-1 text-[10px] text-muted">{activity.channel ? CHANNEL_LABELS[activity.channel] : "Interne"} · {activity.direction === "inbound" ? "Reçu du client" : activity.direction === "outbound" ? "Envoyé par l'activité" : "Interne"}</p>
                          </article>
                        ))}
                      </div>
                    )}
                    {canWrite && (
                      <form onSubmit={addActivity} className="mt-5 grid gap-3 rounded-xl bg-surface-secondary p-3">
                        <div className="grid gap-2 sm:grid-cols-3">
                          <select value={newActivity.activity_type} onChange={event => setNewActivity(value => ({ ...value, activity_type: event.target.value }))} className="rounded-lg border border-border bg-background px-3 py-2 text-xs">
                            <option value="note">Note interne</option><option value="call">Appel téléphonique consigné</option><option value="message">Message consigné</option><option value="email">E-mail consigné</option><option value="meeting">Rendez-vous consigné</option><option value="request">Demande reçue</option><option value="other">Autre échange</option>
                          </select>
                          <label className="grid gap-1 text-[10px] font-medium text-muted">Canal utilisé
                            <select value={newActivity.channel} onChange={event => setNewActivity(value => ({ ...value, channel: event.target.value as Channel }))} className="rounded-lg border border-border bg-background px-3 py-2 text-xs">{channelOptions()}</select>
                          </label>
                          <select value={newActivity.direction} onChange={event => setNewActivity(value => ({ ...value, direction: event.target.value as "inbound" | "outbound" | "internal" }))} className="rounded-lg border border-border bg-background px-3 py-2 text-xs">
                            <option value="internal">Interne</option><option value="inbound">Reçu du client</option><option value="outbound">Envoyé par l&apos;activité</option>
                          </select>
                        </div>
                        <input maxLength={180} value={newActivity.subject} onChange={event => setNewActivity(value => ({ ...value, subject: event.target.value }))} placeholder="Objet de l'échange (facultatif)" className="rounded-lg border border-border bg-background px-3 py-2 text-xs" />
                        <textarea required maxLength={6000} rows={3} value={newActivity.content} onChange={event => setNewActivity(value => ({ ...value, content: event.target.value }))} placeholder="Note, résumé de l'appel ou contenu du message…" className="resize-y rounded-lg border border-border bg-background px-3 py-2 text-xs leading-5" />
                        <div className="flex justify-end">
                          <button disabled={saving} type="submit" className="inline-flex items-center gap-2 rounded-lg bg-foreground px-4 py-2.5 text-xs font-semibold text-background disabled:opacity-50"><Send size={13} />Consigner l&apos;échange</button>
                        </div>
                      </form>
                    )}
                  </section>
                </>
              )}
            </section>
          </div>
          )
        )}

        {businessId && businessRoleBusinessId === businessId && !canWrite && businessRole === "reader" && (
          <p className="mt-4 text-xs text-muted">Accès en lecture seule pour ton rôle sur cette entreprise.</p>
        )}
      </div>

      {showCreateBusiness && (
        <div className="fixed inset-0 z-50 flex items-center justify-center overflow-y-auto bg-black/50 p-4" role="presentation" onMouseDown={event => { if (event.target === event.currentTarget) setShowCreateBusiness(false); }}>
          <form onSubmit={createBusiness} className="my-auto w-full max-w-lg rounded-2xl border border-border bg-surface p-5 shadow-2xl sm:p-7">
            <div className="mb-5 flex items-start justify-between gap-3">
              <div><h2 className="text-lg font-semibold">Créer mon activité</h2><p className="mt-1 text-xs text-muted">Choisis le secteur de ton activité. Tes clients et tes données resteront dans cet espace.</p></div>
              <button type="button" onClick={() => setShowCreateBusiness(false)} aria-label="Fermer" className="rounded-lg p-1 hover:bg-surface-secondary"><X size={18} /></button>
            </div>
            <label className="grid gap-1.5 text-xs font-semibold">Nom de l&apos;activité
              <input required minLength={1} maxLength={140} value={newBusiness.name} onChange={event => setNewBusiness(value => ({ ...value, name: event.target.value }))} placeholder="Ex. Location Auto Libreville" className="rounded-xl border border-border bg-background px-3 py-3 text-sm font-normal" />
            </label>
            <label className="mt-4 grid gap-1.5 text-xs font-semibold">Secteur d&apos;activité
              <select value={newBusiness.business_type} onChange={event => setNewBusiness(value => ({...value,business_type:event.target.value}))} className="rounded-xl border border-border bg-background px-3 py-3 text-sm font-normal">
                <option value="car_rental">Location de véhicules</option><option value="retail">Commerce / Boutique</option><option value="events">Événementiel</option><option value="restaurant">Restauration</option><option value="services">Prestations de services</option><option value="other">Autre activité</option>
              </select>
            </label>
            <label className="mt-4 grid gap-1.5 text-xs font-semibold">Description de l&apos;activité (facultatif)
              <textarea maxLength={2000} value={newBusiness.description} onChange={event => setNewBusiness(value => ({...value,description:event.target.value}))} placeholder="Décris brièvement ce que tu proposes à tes clients…" rows={3} className="resize-y rounded-xl border border-border bg-background px-3 py-3 text-sm font-normal"/>
            </label>
            <div className="mt-4 grid gap-3 sm:grid-cols-2">
              <label className="grid gap-1.5 text-xs font-semibold">Pays (code ISO)
                <input required minLength={2} maxLength={2} value={newBusiness.country_code} onChange={event => setNewBusiness(value => ({ ...value, country_code: event.target.value.toUpperCase() }))} className="rounded-xl border border-border bg-background px-3 py-3 text-sm font-normal" />
              </label>
              <label className="grid gap-1.5 text-xs font-semibold">Devise
                <input required minLength={3} maxLength={3} value={newBusiness.currency} onChange={event => setNewBusiness(value => ({ ...value, currency: event.target.value.toUpperCase() }))} className="rounded-xl border border-border bg-background px-3 py-3 text-sm font-normal" />
              </label>
            </div>
            <label className="mt-4 grid gap-1.5 text-xs font-semibold">Fuseau horaire
              <input required maxLength={80} value={newBusiness.timezone} onChange={event => setNewBusiness(value => ({ ...value, timezone: event.target.value }))} className="rounded-xl border border-border bg-background px-3 py-3 text-sm font-normal" />
            </label>
            <div className="mt-6 flex justify-end gap-2">
              <button type="button" onClick={() => setShowCreateBusiness(false)} className="rounded-xl border border-border px-4 py-2.5 text-xs font-semibold">Annuler</button>
              <button disabled={saving || !newBusiness.name.trim()} type="submit" className="inline-flex items-center gap-2 rounded-xl bg-foreground px-4 py-2.5 text-xs font-semibold text-background disabled:opacity-50">{saving ? <LoaderCircle size={14} className="animate-spin" /> : <Plus size={14} />}Créer mon activité</button>
            </div>
          </form>
        </div>
      )}

      {showEditBusiness && (
        <div className="fixed inset-0 z-50 flex items-center justify-center overflow-y-auto bg-black/50 p-4" role="presentation" onMouseDown={event => { if (event.target === event.currentTarget) setShowEditBusiness(false); }}>
          <form onSubmit={updateBusiness} className="my-auto w-full max-w-lg rounded-2xl border border-border bg-surface p-5 shadow-2xl sm:p-7">
            <div className="mb-5 flex items-start justify-between gap-3"><div><h2 className="text-lg font-semibold">Modifier l&apos;activité</h2><p className="mt-1 text-xs text-muted">Ces informations décrivent l&apos;espace de gestion et son secteur.</p></div><button type="button" onClick={() => setShowEditBusiness(false)} aria-label="Fermer" className="rounded-lg p-1 hover:bg-surface-secondary"><X size={18}/></button></div>
            <div className="grid gap-3">
              <label className="grid gap-1.5 text-xs font-semibold">Nom de l&apos;activité<input required maxLength={140} value={editBusiness.name} onChange={event => setEditBusiness(value => ({...value,name:event.target.value}))} className="rounded-xl border border-border bg-background px-3 py-3 text-sm font-normal"/></label>
              <label className="grid gap-1.5 text-xs font-semibold">Secteur d&apos;activité<select value={editBusiness.business_type} onChange={event => setEditBusiness(value => ({...value,business_type:event.target.value}))} className="rounded-xl border border-border bg-background px-3 py-3 text-sm font-normal"><option value="car_rental">Location de véhicules</option><option value="retail">Commerce / Boutique</option><option value="events">Événementiel</option><option value="restaurant">Restauration</option><option value="services">Prestations de services</option><option value="other">Autre activité</option></select></label>
              <label className="grid gap-1.5 text-xs font-semibold">Description<textarea rows={3} maxLength={2000} value={editBusiness.description} onChange={event => setEditBusiness(value => ({...value,description:event.target.value}))} className="resize-y rounded-xl border border-border bg-background px-3 py-3 text-sm font-normal"/></label>
              <div className="grid gap-3 sm:grid-cols-2"><label className="grid gap-1.5 text-xs font-semibold">Pays<input required maxLength={2} value={editBusiness.country_code} onChange={event => setEditBusiness(value => ({...value,country_code:event.target.value.toUpperCase()}))} className="rounded-xl border border-border bg-background px-3 py-3 text-sm font-normal"/></label><label className="grid gap-1.5 text-xs font-semibold">Devise<input required maxLength={3} value={editBusiness.currency} onChange={event => setEditBusiness(value => ({...value,currency:event.target.value.toUpperCase()}))} className="rounded-xl border border-border bg-background px-3 py-3 text-sm font-normal"/></label></div>
              <label className="grid gap-1.5 text-xs font-semibold">Fuseau horaire<input required maxLength={80} value={editBusiness.timezone} onChange={event => setEditBusiness(value => ({...value,timezone:event.target.value}))} className="rounded-xl border border-border bg-background px-3 py-3 text-sm font-normal"/></label>
            </div>
            <div className="mt-6 flex justify-end gap-2"><button type="button" onClick={() => setShowEditBusiness(false)} className="rounded-xl border border-border px-4 py-2.5 text-xs font-semibold">Annuler</button><button type="submit" disabled={saving || !editBusiness.name.trim()} className="rounded-xl bg-foreground px-4 py-2.5 text-xs font-semibold text-background">Enregistrer</button></div>
          </form>
        </div>
      )}

      {showEditCustomer && detail && (
        <div className="fixed inset-0 z-50 flex items-center justify-center overflow-y-auto bg-black/50 p-4" role="presentation" onMouseDown={event => { if (event.target === event.currentTarget) setShowEditCustomer(false); }}>
          <form onSubmit={saveCustomerEdits} className="my-auto w-full max-w-lg rounded-2xl border border-border bg-surface p-5 shadow-2xl sm:p-7">
            <div className="mb-5 flex items-start justify-between gap-3">
              <div><h2 className="text-lg font-semibold">Modifier la fiche client</h2><p className="mt-1 text-xs text-muted">{detail.customer.display_name}</p></div>
              <button type="button" onClick={() => setShowEditCustomer(false)} aria-label="Fermer" className="rounded-lg p-1 hover:bg-surface-secondary"><X size={18} /></button>
            </div>
            <div className="grid gap-4">
              <label className="grid gap-1.5 text-xs font-semibold">Nom du client
                <input required minLength={1} maxLength={160} value={editCustomer.display_name} onChange={event => setEditCustomer(value => ({ ...value, display_name: event.target.value }))} className="rounded-xl border border-border bg-background px-3 py-3 text-sm font-normal" />
              </label>
              <label className="grid gap-1.5 text-xs font-semibold">Entreprise
                <input maxLength={180} value={editCustomer.company_name} onChange={event => setEditCustomer(value => ({ ...value, company_name: event.target.value }))} placeholder="Société ou organisation" className="rounded-xl border border-border bg-background px-3 py-3 text-sm font-normal" />
              </label>
              <label className="grid gap-1.5 text-xs font-semibold">Notes
                <textarea rows={4} maxLength={4000} value={editCustomer.notes} onChange={event => setEditCustomer(value => ({ ...value, notes: event.target.value }))} placeholder="Contexte, besoins, préférences…" className="resize-y rounded-xl border border-border bg-background px-3 py-3 text-sm font-normal" />
              </label>
            </div>
            <div className="mt-6 flex justify-end gap-2">
              <button type="button" onClick={() => setShowEditCustomer(false)} className="rounded-xl border border-border px-4 py-2.5 text-xs font-semibold">Annuler</button>
              <button disabled={saving || !editCustomer.display_name.trim()} type="submit" className="inline-flex items-center gap-2 rounded-xl bg-foreground px-4 py-2.5 text-xs font-semibold text-background disabled:opacity-50">{saving ? <LoaderCircle size={14} className="animate-spin" /> : <Check size={14} />}Enregistrer</button>
            </div>
          </form>
        </div>
      )}

      {showCreateCustomer && (
        <div className="fixed inset-0 z-50 flex items-center justify-center overflow-y-auto bg-black/50 p-4" role="presentation" onMouseDown={event => { if (event.target === event.currentTarget) setShowCreateCustomer(false); }}>
          <form onSubmit={createCustomer} className="my-auto w-full max-w-lg rounded-2xl border border-border bg-surface p-5 shadow-2xl sm:p-7">
            <div className="mb-5 flex items-start justify-between gap-3">
              <div><h2 className="text-lg font-semibold">Nouveau client</h2><p className="mt-1 text-xs text-muted">{selectedBusiness?.name || "Entreprise active"}</p></div>
              <button type="button" onClick={() => setShowCreateCustomer(false)} aria-label="Fermer" className="rounded-lg p-1 hover:bg-surface-secondary"><X size={18} /></button>
            </div>
            <div className="grid gap-4">
              <label className="grid gap-1.5 text-xs font-semibold">Nom du client
                <input required maxLength={160} value={newCustomer.display_name} onChange={event => setNewCustomer(value => ({ ...value, display_name: event.target.value }))} placeholder="Nom et prénom ou nom public" className="rounded-xl border border-border bg-background px-3 py-3 text-sm font-normal" />
              </label>
              <label className="grid gap-1.5 text-xs font-semibold">Entreprise (facultatif)
                <input maxLength={180} value={newCustomer.company_name} onChange={event => setNewCustomer(value => ({ ...value, company_name: event.target.value }))} placeholder="Société ou organisation" className="rounded-xl border border-border bg-background px-3 py-3 text-sm font-normal" />
              </label>
              <label className="grid gap-1.5 text-xs font-semibold">Canal d&apos;origine
                <select value={newCustomer.source_channel} onChange={event => setNewCustomer(value => ({ ...value, source_channel: event.target.value as Channel }))} className="rounded-xl border border-border bg-background px-3 py-3 text-sm font-normal">{channelOptions()}</select>
              </label>
              <label className="grid gap-1.5 text-xs font-semibold">Notes initiales (facultatif)
                <textarea rows={3} maxLength={4000} value={newCustomer.notes} onChange={event => setNewCustomer(value => ({ ...value, notes: event.target.value }))} placeholder="Contexte, besoin, préférence…" className="resize-y rounded-xl border border-border bg-background px-3 py-3 text-sm font-normal" />
              </label>
            </div>
            <div className="mt-6 flex justify-end gap-2">
              <button type="button" onClick={() => setShowCreateCustomer(false)} className="rounded-xl border border-border px-4 py-2.5 text-xs font-semibold">Annuler</button>
              <button disabled={saving || !newCustomer.display_name.trim()} type="submit" className="inline-flex items-center gap-2 rounded-xl bg-foreground px-4 py-2.5 text-xs font-semibold text-background disabled:opacity-50">{saving ? <LoaderCircle size={14} className="animate-spin" /> : <Plus size={14} />}Créer la fiche</button>
            </div>
          </form>
        </div>
      )}
    </main>
  );
}
