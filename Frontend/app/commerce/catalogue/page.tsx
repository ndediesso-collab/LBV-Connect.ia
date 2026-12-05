"use client";

import Link from "next/link";
import { useCallback, useEffect, useMemo, useState, type FormEvent } from "react";
import { ArrowLeft, Check, Eye, EyeOff, ImagePlus, LoaderCircle, Package, Plus, RefreshCw, Save, Search, Trash2, X } from "lucide-react";
import { createClient } from "@/lib/supabase/client";

const API_URL = (process.env.NEXT_PUBLIC_API_URL || "https://lbv-connect-api.onrender.com").replace(/\/$/, "");
type Business = { id: string; name: string; currency: string; business_type?: string | null };
type CatalogImage = { id: string; image_url: string | null; alt_text: string | null; is_cover: boolean };
type CatalogItem = {
  id: string; business_id: string; item_type: "product" | "service"; name: string;
  description: string | null; category: string | null; price_mode: "fixed" | "from" | "on_request";
  price_amount: number | null; currency: string; price_unit: string;
  availability_status: "available" | "limited" | "sold_out" | "unavailable" | "on_request";
  quantity_available: number | null; availability_note: string | null;
  availability_from: string | null; availability_until: string | null; conditions: string | null;
  attributes: Record<string, string | number | boolean>; is_published: boolean;
  last_verified_at: string | null; images: CatalogImage[]; missing_fields: string[]; is_stale: boolean;
};
type Draft = {
  item_type: "product" | "service"; name: string; description: string; category: string;
  price_mode: "fixed" | "from" | "on_request"; price_amount: string; price_unit: string;
  availability_status: CatalogItem["availability_status"]; quantity_available: string;
  availability_note: string; availability_from: string; availability_until: string;
  conditions: string; attributes_json: string; is_published: boolean;
};
const EMPTY: Draft = {
  item_type: "product", name: "", description: "", category: "", price_mode: "on_request",
  price_amount: "", price_unit: "unité", availability_status: "on_request",
  quantity_available: "", availability_note: "", availability_from: "", availability_until: "",
  conditions: "", attributes_json: "{}", is_published: false,
};
const AVAILABILITY: Record<CatalogItem["availability_status"], string> = {
  available: "Disponible", limited: "Stock limité", sold_out: "Épuisé",
  unavailable: "Temporairement indisponible", on_request: "Sur réservation",
};
function money(value: number | null, currency: string, mode: string) {
  if (mode === "on_request" || value === null) return "Tarif sur demande";
  return new Intl.NumberFormat("fr-GA", { maximumFractionDigits: 0 }).format(value) + " " + currency;
}
function dateLabel(value?: string | null) {
  if (!value) return "Jamais vérifiée";
  const date = new Date(value);
  return Number.isNaN(date.getTime()) ? "Date inconnue" : new Intl.DateTimeFormat("fr-GA", { day: "2-digit", month: "short", year: "numeric" }).format(date);
}
function toDraft(item: CatalogItem): Draft {
  return {
    item_type: item.item_type, name: item.name, description: item.description || "",
    category: item.category || "", price_mode: item.price_mode,
    price_amount: item.price_amount === null ? "" : String(item.price_amount),
    price_unit: item.price_unit || "unité", availability_status: item.availability_status,
    quantity_available: item.quantity_available === null ? "" : String(item.quantity_available),
    availability_note: item.availability_note || "",
    availability_from: item.availability_from ? item.availability_from.slice(0, 16) : "",
    availability_until: item.availability_until ? item.availability_until.slice(0, 16) : "",
    conditions: item.conditions || "", attributes_json: JSON.stringify(item.attributes || {}, null, 2),
    is_published: item.is_published,
  };
}

export default function OriaCommerceCatalogPage() {
  const supabase = useMemo(() => createClient(), []);
  const [businesses, setBusinesses] = useState<Business[]>([]);
  const [businessId, setBusinessId] = useState("");
  const [items, setItems] = useState<CatalogItem[]>([]);
  const [selectedId, setSelectedId] = useState("");
  const [draft, setDraft] = useState<Draft>(EMPTY);
  const [search, setSearch] = useState("");
  const [loading, setLoading] = useState(true);
  const [saving, setSaving] = useState(false);
  const [uploading, setUploading] = useState(false);
  const [pendingPhoto, setPendingPhoto] = useState<File | null>(null);
  const [error, setError] = useState("");
  const [notice, setNotice] = useState("");
  const [role, setRole] = useState("");

  const api = useCallback(async <T,>(path: string, init: RequestInit = {}): Promise<T> => {
    const { data: { session } } = await supabase.auth.getSession();
    if (!session?.access_token) throw new Error("Session ORIA expirée. Reconnecte-toi.");
    const headers = new Headers(init.headers);
    headers.set("authorization", "Bearer " + session.access_token);
    headers.set("user-id", session.user.id);
    if (typeof init.body === "string" && !headers.has("Content-Type")) headers.set("Content-Type", "application/json");
    let response: Response;
    try {
      response = await fetch(API_URL + path, { ...init, headers, cache: "no-store" });
    } catch {
      throw new Error("Le backend ORIA est inaccessible.");
    }
    const payload = await response.json().catch(() => ({}));
    if (!response.ok) throw new Error(typeof payload.detail === "string" ? payload.detail : "Une erreur est survenue.");
    return payload as T;
  }, [supabase]);

  const loadItems = useCallback(async () => {
    if (!businessId) return;
    const payload = await api<{ items: CatalogItem[] }>("/commerce/businesses/" + businessId + "/catalog/items");
    const rows = Array.isArray(payload.items) ? payload.items : [];
    setItems(rows);
    setSelectedId(current => current && rows.some(item => item.id === current) ? current : rows[0]?.id || "");
  }, [api, businessId]);

  const loadBusinesses = useCallback(async () => {
    const payload = await api<{ businesses: Business[] }>("/commerce/activities");
    const rows = Array.isArray(payload.businesses) ? payload.businesses : [];
    setBusinesses(rows);
    setBusinessId(current => current && rows.some(item => item.id === current) ? current : rows[0]?.id || "");
  }, [api]);

  useEffect(() => {
    let active = true;
    void Promise.resolve().then(() => loadBusinesses()).catch(err => { if (active) setError(err instanceof Error ? err.message : "Impossible de charger les activités."); })
      .finally(() => { if (active) setLoading(false); });
    return () => { active = false; };
  }, [loadBusinesses]);

  useEffect(() => {
    if (!businessId) return;
    let active = true;
    void Promise.resolve().then(() => Promise.all([
      api<{ member: { role: string } }>("/commerce/businesses/" + businessId),
      loadItems(),
    ])).then(([context]) => { if (active) setRole(context.member?.role || ""); })
      .catch(err => { if (active) setError(err instanceof Error ? err.message : "Impossible de charger le catalogue."); });
    return () => { active = false; };
  }, [api, businessId, loadItems]);

  const selected = items.find(item => item.id === selectedId) || null;
  const filtered = items.filter(item => (item.name + " " + (item.description || "") + " " + (item.category || "")).toLocaleLowerCase("fr").includes(search.toLocaleLowerCase("fr")));
  const canWrite = role !== "" && role !== "reader";
  const selectedBusiness = businesses.find(item => item.id === businessId);

  function choose(item: CatalogItem) { setSelectedId(item.id); setDraft(toDraft(item)); setPendingPhoto(null); setError(""); setNotice(""); }
  function startNew() { setSelectedId(""); setDraft(EMPTY); setPendingPhoto(null); setError(""); setNotice(""); }

  async function saveItem(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    if (!businessId || !canWrite || saving) return;
    const photoToUpload = selectedId ? null : pendingPhoto;
    setSaving(true); setError(""); setNotice("");
    try {
      let attributes: Record<string, string | number | boolean>;
      try {
        const parsed = JSON.parse(draft.attributes_json || "{}") as unknown;
        if (!parsed || typeof parsed !== "object" || Array.isArray(parsed)) throw new Error();
        attributes = parsed as Record<string, string | number | boolean>;
      } catch { throw new Error("Les caractéristiques doivent être un objet JSON valide."); }
      if (draft.price_mode !== "on_request" && !draft.price_amount.trim()) throw new Error("Renseigne un prix ou choisis « Tarif sur demande ».");
      const body = {
        item_type: draft.item_type, name: draft.name.trim(), description: draft.description.trim() || null,
        category: draft.category.trim() || null, price_mode: draft.price_mode,
        price_amount: draft.price_mode === "on_request" ? null : Number(draft.price_amount),
        price_unit: draft.price_unit.trim() || "unité", availability_status: draft.availability_status,
        quantity_available: draft.quantity_available.trim() ? Number(draft.quantity_available) : null,
        availability_note: draft.availability_note.trim() || null,
        availability_from: draft.availability_from ? new Date(draft.availability_from).toISOString() : null,
        availability_until: draft.availability_until ? new Date(draft.availability_until).toISOString() : null,
        conditions: draft.conditions.trim() || null, attributes, is_published: draft.is_published,
      };
      const path = "/commerce/businesses/" + businessId + "/catalog/items" + (selectedId ? "/" + selectedId : "");
      const payload = await api<{ item: CatalogItem }>(path, { method: selectedId ? "PATCH" : "POST", body: JSON.stringify(body) });
      await loadItems();
      setSelectedId(payload.item.id); setDraft(toDraft(payload.item));
      setNotice(draft.is_published ? "Fiche enregistrée et publiée dans le catalogue public." : "Fiche enregistrée comme brouillon.");
      if (photoToUpload) {
        setPendingPhoto(null);
        await uploadPhoto(photoToUpload, payload.item.id);
      }
    } catch (err) { setError(err instanceof Error ? err.message : "Impossible d'enregistrer cette fiche."); }
    finally { setSaving(false); }
  }

  async function uploadPhoto(file?: File, targetItemId?: string) {
    if (!file || !businessId || !canWrite || uploading) return;
    setError(""); setNotice("");
    try {
      if (!["image/jpeg", "image/png", "image/webp"].includes(file.type)) throw new Error("Utilise une photo JPG, PNG ou WebP.");
      if (file.size > 5 * 1024 * 1024) throw new Error("La photo ne peut pas dépasser 5 Mo.");
      const itemId = targetItemId || selectedId;
      if (!itemId) {
        setPendingPhoto(file);
        setNotice("Photo prête. Elle sera ajoutée automatiquement après l’enregistrement de la fiche.");
        return;
      }
      setUploading(true);
      const { data: { session } } = await supabase.auth.getSession();
      if (!session?.access_token) throw new Error("Session ORIA expirée.");
      const params = new URLSearchParams({ alt_text: file.name });
      const response = await fetch(API_URL + "/commerce/businesses/" + businessId + "/catalog/items/" + itemId + "/media?" + params.toString(), {
        method: "POST",
        headers: { authorization: "Bearer " + session.access_token, "user-id": session.user.id, "Content-Type": file.type },
        body: file,
      });
      const payload = await response.json().catch(() => ({}));
      if (!response.ok) throw new Error(typeof payload.detail === "string" ? payload.detail : "La photo n'a pas pu être envoyée.");
      setPendingPhoto(null);
      await loadItems(); setNotice("Photo ajoutée au catalogue.");
    } catch (err) { setError(err instanceof Error ? err.message : "Impossible d'ajouter cette photo."); }
    finally { setUploading(false); }
  }

  async function verifyItem(item: CatalogItem) {
    if (!businessId || saving) return;
    setSaving(true); setError("");
    try {
      await api("/commerce/businesses/" + businessId + "/catalog/items/" + item.id + "/verify", { method: "POST", body: "{}" });
      await loadItems(); setNotice("La fiche est marquée comme vérifiée aujourd'hui.");
    } catch (err) { setError(err instanceof Error ? err.message : "Impossible de vérifier cette fiche."); }
    finally { setSaving(false); }
  }

  async function archiveItem(item: CatalogItem) {
    if (!businessId || saving || !window.confirm("Archiver « " + item.name + " » ?")) return;
    setSaving(true); setError("");
    try {
      await api("/commerce/businesses/" + businessId + "/catalog/items/" + item.id, { method: "DELETE" });
      await loadItems(); startNew(); setNotice("Fiche archivée. Elle n'est plus visible publiquement.");
    } catch (err) { setError(err instanceof Error ? err.message : "Impossible d'archiver cette fiche."); }
    finally { setSaving(false); }
  }

  async function deleteImage(imageId: string) {
    if (!businessId || saving) return;
    setSaving(true); setError("");
    try {
      await api("/commerce/businesses/" + businessId + "/catalog/media/" + imageId, { method: "DELETE" });
      await loadItems(); setNotice("Photo supprimée.");
    } catch (err) { setError(err instanceof Error ? err.message : "Impossible de supprimer cette photo."); }
    finally { setSaving(false); }
  }

  return (
    <main className="min-h-screen bg-background text-foreground">
      <header className="sticky top-0 z-20 border-b border-border bg-background/90 backdrop-blur-xl">
        <div className="mx-auto flex max-w-7xl flex-wrap items-center justify-between gap-3 px-4 py-3 sm:px-6">
          <Link href="/commerce" className="flex items-center gap-3 font-semibold tracking-tight">
            <span className="grid size-9 place-items-center rounded-xl bg-foreground text-background"><Package size={18} /></span>
            <span>ORIA <span className="font-normal text-muted">/ Catalogue</span></span>
          </Link>
          <div className="flex items-center gap-2">
            {businesses.length > 0 && <select aria-label="Activité active" value={businessId} onChange={event => { setBusinessId(event.target.value); setSelectedId(""); }} className="max-w-[220px] rounded-xl border border-border bg-surface px-3 py-2 text-xs font-semibold">{businesses.map(item => <option key={item.id} value={item.id}>{item.name}</option>)}</select>}
          </div>
        </div>
      </header>
      <div className="mx-auto max-w-7xl px-4 py-7 sm:px-6 lg:py-9">
        <div className="mb-6 flex flex-wrap items-end justify-between gap-4">
          <div><p className="text-[11px] font-semibold uppercase tracking-[0.18em] text-muted">{selectedBusiness?.name || "Espace de gestion"}</p><h1 className="mt-2 text-2xl font-semibold tracking-tight sm:text-3xl">Catalogue de l’activité</h1><p className="mt-1 max-w-2xl text-sm leading-6 text-muted">Enregistre tes produits et services, leurs prix et leur disponibilité. Seules les fiches publiées sont visibles par les visiteurs de ton Assistant.</p></div>
          <button type="button" onClick={startNew} disabled={!canWrite || !businessId} className="inline-flex items-center gap-2 rounded-xl bg-foreground px-4 py-3 text-sm font-semibold text-background disabled:opacity-50"><Plus size={16} /> Nouvelle fiche</button>
        </div>
        {error && <div role="alert" className="mb-4 flex items-start justify-between gap-3 rounded-xl border border-red-300 bg-red-50 px-4 py-3 text-sm text-red-800"><span>{error}</span><button type="button" onClick={() => setError("")} aria-label="Fermer"><X size={15} /></button></div>}
        {notice && <div role="status" className="mb-4 flex items-center gap-2 rounded-xl border border-border bg-surface-secondary px-4 py-3 text-sm"><Check size={15} />{notice}</div>}
        {loading ? <div className="flex min-h-[320px] items-center justify-center gap-2 text-sm text-muted"><LoaderCircle size={17} className="animate-spin" />Chargement des activités…</div> :
          businesses.length === 0 ? <section className="rounded-2xl border border-dashed border-border p-8 text-center"><h2 className="text-lg font-semibold">Aucune activité configurée</h2><p className="mt-2 text-sm text-muted">Crée d’abord une activité dans ton espace Commerce.</p><Link href="/commerce" className="mt-4 inline-flex rounded-xl bg-foreground px-4 py-2.5 text-sm font-semibold text-background">Créer une activité</Link></section> :
          <div className="grid items-start gap-5 lg:grid-cols-[minmax(280px,0.8fr)_minmax(420px,1.2fr)]">
            <section className="overflow-hidden rounded-2xl border border-border bg-surface">
              <div className="border-b border-border p-4"><div className="flex items-center justify-between gap-2"><h2 className="text-sm font-semibold">Fiches catalogue</h2><span className="rounded-full bg-surface-secondary px-2.5 py-1 text-[11px] text-muted">{items.length}</span></div><label className="mt-3 flex items-center gap-2 rounded-xl border border-border bg-background px-3 py-2"><Search size={14} className="text-muted" /><input value={search} onChange={event => setSearch(event.target.value)} placeholder="Rechercher un produit ou service" className="w-full bg-transparent text-xs outline-none" /></label></div>
              <div className="max-h-[760px] divide-y divide-border overflow-y-auto">
                {filtered.length === 0 ? <p className="p-5 text-sm text-muted">Aucune fiche catalogue pour cette activité.</p> : filtered.map(item => (
                  <button key={item.id} type="button" onClick={() => choose(item)} className={"w-full p-4 text-left transition hover:bg-surface-secondary " + (selectedId === item.id ? "bg-surface-secondary" : "")}>
                    <span className="flex items-start gap-3">
                      {item.images?.[0]?.image_url ? <img src={item.images.find(image => image.is_cover)?.image_url || item.images[0].image_url || ""} alt={item.images[0].alt_text || item.name} className="size-14 rounded-xl border border-border object-cover" /> : <span className="grid size-14 shrink-0 place-items-center rounded-xl bg-surface-secondary"><Package size={19} className="text-muted" /></span>}
                      <span className="min-w-0 flex-1"><span className="flex flex-wrap items-center gap-2"><span className="truncate text-sm font-semibold">{item.name}</span><span className="rounded-full border border-border px-2 py-0.5 text-[10px]">{item.item_type === "product" ? "Produit" : "Service"}</span></span><span className="mt-1 block text-xs text-muted">{money(item.price_amount, item.currency, item.price_mode)}</span><span className="mt-1 block text-[10px] text-muted">{AVAILABILITY[item.availability_status]} · {item.is_published ? "Publiée" : "Brouillon"}</span></span>
                    </span>
                    {(item.missing_fields.length > 0 || item.is_stale) && <span className="mt-3 block rounded-lg bg-amber-50 px-2.5 py-2 text-[10px] leading-4 text-amber-900">{item.missing_fields.length ? "À compléter : " + item.missing_fields.join(", ") + ". " : ""}{item.is_stale ? "À vérifier : fiche non vérifiée depuis plus de 30 jours." : ""}</span>}
                  </button>
                ))}
              </div>
            </section>
            <section className="rounded-2xl border border-border bg-surface p-5 sm:p-6">
              <div className="mb-5 flex flex-wrap items-start justify-between gap-3">
                <div><p className="text-[10px] font-semibold uppercase tracking-[0.17em] text-muted">{selected ? "Modifier la fiche" : "Nouvel élément"}</p><h2 className="mt-1 text-lg font-semibold">{selected?.name || "Créer un produit ou service"}</h2></div>
                {selected && <div className="flex flex-wrap gap-2"><button type="button" onClick={() => void verifyItem(selected)} disabled={saving || !canWrite} className="inline-flex items-center gap-1.5 rounded-lg border border-border px-3 py-2 text-[11px] font-semibold disabled:opacity-40"><RefreshCw size={13} />Vérifier</button><button type="button" onClick={() => void archiveItem(selected)} disabled={saving || !canWrite} className="inline-flex items-center gap-1.5 rounded-lg border border-red-200 px-3 py-2 text-[11px] font-semibold text-red-700 disabled:opacity-40"><Trash2 size={13} />Archiver</button></div>}
              </div>
              <form onSubmit={saveItem} className="space-y-4">
                <div className="grid gap-3 sm:grid-cols-2">
                  <label className="grid gap-1.5 text-xs font-medium text-muted">Type<select value={draft.item_type} onChange={event => setDraft(value => ({ ...value, item_type: event.target.value as Draft["item_type"] }))} disabled={!canWrite} className="rounded-xl border border-border bg-background px-3 py-2.5 text-sm text-foreground"><option value="product">Produit</option><option value="service">Service</option></select></label>
                  <label className="grid gap-1.5 text-xs font-medium text-muted">Catégorie<input value={draft.category} onChange={event => setDraft(value => ({ ...value, category: event.target.value }))} disabled={!canWrite} maxLength={100} className="rounded-xl border border-border bg-background px-3 py-2.5 text-sm text-foreground" placeholder="Ex. Location, vêtements, coiffure…" /></label>
                </div>
                <label className="grid gap-1.5 text-xs font-medium text-muted">Nom<input required value={draft.name} onChange={event => setDraft(value => ({ ...value, name: event.target.value }))} disabled={!canWrite} maxLength={160} className="rounded-xl border border-border bg-background px-3 py-3 text-sm text-foreground" placeholder="Nom du produit ou service" /></label>
                <label className="grid gap-1.5 text-xs font-medium text-muted">Description<textarea value={draft.description} onChange={event => setDraft(value => ({ ...value, description: event.target.value }))} disabled={!canWrite} maxLength={5000} rows={3} className="resize-y rounded-xl border border-border bg-background px-3 py-3 text-sm text-foreground" placeholder="Décris précisément ce qui est proposé…" /></label>
                <div className="grid gap-3 sm:grid-cols-[1fr_1fr_1fr]">
                  <label className="grid gap-1.5 text-xs font-medium text-muted">Tarification<select value={draft.price_mode} onChange={event => setDraft(value => ({ ...value, price_mode: event.target.value as Draft["price_mode"] }))} disabled={!canWrite} className="rounded-xl border border-border bg-background px-3 py-2.5 text-sm text-foreground"><option value="fixed">Prix fixe</option><option value="from">À partir de</option><option value="on_request">Sur demande</option></select></label>
                  <label className="grid gap-1.5 text-xs font-medium text-muted">Prix ({selectedBusiness?.currency || "XAF"})<input type="number" min="0" step="1" value={draft.price_amount} onChange={event => setDraft(value => ({ ...value, price_amount: event.target.value }))} disabled={!canWrite || draft.price_mode === "on_request"} className="rounded-xl border border-border bg-background px-3 py-2.5 text-sm text-foreground disabled:opacity-50" placeholder="Ex. 25000" /></label>
                  <label className="grid gap-1.5 text-xs font-medium text-muted">Unité<input value={draft.price_unit} onChange={event => setDraft(value => ({ ...value, price_unit: event.target.value }))} disabled={!canWrite} maxLength={40} className="rounded-xl border border-border bg-background px-3 py-2.5 text-sm text-foreground" placeholder="jour, pièce, heure…" /></label>
                </div>
                <div className="grid gap-3 sm:grid-cols-2">
                  <label className="grid gap-1.5 text-xs font-medium text-muted">Disponibilité<select value={draft.availability_status} onChange={event => setDraft(value => ({ ...value, availability_status: event.target.value as Draft["availability_status"] }))} disabled={!canWrite} className="rounded-xl border border-border bg-background px-3 py-2.5 text-sm text-foreground">{Object.entries(AVAILABILITY).map(([value, label]) => <option key={value} value={value}>{label}</option>)}</select></label>
                  <label className="grid gap-1.5 text-xs font-medium text-muted">Quantité disponible (facultatif)<input type="number" min="0" step="1" value={draft.quantity_available} onChange={event => setDraft(value => ({ ...value, quantity_available: event.target.value }))} disabled={!canWrite} className="rounded-xl border border-border bg-background px-3 py-2.5 text-sm text-foreground" placeholder="Laisser vide si non applicable" /></label>
                </div>
                <label className="grid gap-1.5 text-xs font-medium text-muted">Précision sur la disponibilité<input value={draft.availability_note} onChange={event => setDraft(value => ({ ...value, availability_note: event.target.value }))} disabled={!canWrite} maxLength={1000} className="rounded-xl border border-border bg-background px-3 py-2.5 text-sm text-foreground" placeholder="Ex. Disponible du lundi au samedi…" /></label>
                <div className="grid gap-3 sm:grid-cols-2">
                  <label className="grid gap-1.5 text-xs font-medium text-muted">Disponible à partir du<input type="datetime-local" value={draft.availability_from} onChange={event => setDraft(value => ({ ...value, availability_from: event.target.value }))} disabled={!canWrite} className="rounded-xl border border-border bg-background px-3 py-2.5 text-sm text-foreground" /></label>
                  <label className="grid gap-1.5 text-xs font-medium text-muted">Jusqu’au<input type="datetime-local" value={draft.availability_until} onChange={event => setDraft(value => ({ ...value, availability_until: event.target.value }))} disabled={!canWrite} className="rounded-xl border border-border bg-background px-3 py-2.5 text-sm text-foreground" /></label>
                </div>
                <label className="grid gap-1.5 text-xs font-medium text-muted">Conditions particulières<textarea value={draft.conditions} onChange={event => setDraft(value => ({ ...value, conditions: event.target.value }))} disabled={!canWrite} maxLength={3000} rows={2} className="resize-y rounded-xl border border-border bg-background px-3 py-3 text-sm text-foreground" placeholder="Caution, documents, délais, réservation…" /></label>
                <label className="grid gap-1.5 text-xs font-medium text-muted">Caractéristiques complémentaires (JSON)<textarea value={draft.attributes_json} onChange={event => setDraft(value => ({ ...value, attributes_json: event.target.value }))} disabled={!canWrite} rows={3} className="resize-y rounded-xl border border-border bg-background px-3 py-3 font-mono text-xs text-foreground" placeholder='{"modèle":"Toyota Corolla","couleur":"Noir"}' /></label>
                <label className="flex items-center gap-3 rounded-xl border border-border bg-background px-3 py-3 text-xs"><input type="checkbox" checked={draft.is_published} onChange={event => setDraft(value => ({ ...value, is_published: event.target.checked }))} disabled={!canWrite} className="size-4" /><span><strong>Publier cette fiche</strong><span className="mt-0.5 block text-[11px] text-muted">La fiche apparaîtra dans le catalogue de l’Assistant public. Vérifie les prix et les disponibilités avant publication.</span></span></label>
                <div className="flex flex-wrap items-center justify-end gap-2 border-t border-border pt-4">{selected && <button type="button" onClick={startNew} className="rounded-xl border border-border px-4 py-2.5 text-xs font-semibold">Annuler</button>}<button type="submit" disabled={!canWrite || saving || !businessId} className="inline-flex items-center gap-2 rounded-xl bg-foreground px-5 py-2.5 text-xs font-semibold text-background disabled:opacity-50">{saving ? <LoaderCircle size={14} className="animate-spin" /> : <Save size={14} />}{selected ? "Enregistrer les modifications" : "Créer la fiche"}</button></div>
              </form>
              <div className="mt-7 border-t border-border pt-5">
                <div className="flex flex-wrap items-center justify-between gap-3">
                  <div>
                    <h3 className="text-sm font-semibold">Photographies</h3>
                    <p className="mt-1 text-[11px] text-muted">JPG, PNG ou WebP · 5 Mo maximum</p>
                  </div>
                  <label className={"inline-flex cursor-pointer items-center gap-2 rounded-xl border border-border px-3 py-2.5 text-xs font-semibold " + (!canWrite || uploading ? "pointer-events-none opacity-50" : "hover:bg-surface-secondary")}>
                    <ImagePlus size={14} />{uploading ? "Envoi…" : selected ? "Ajouter une photo" : "Choisir une photo"}
                    <input type="file" accept="image/jpeg,image/png,image/webp" disabled={!canWrite || uploading} className="hidden" onChange={event => { void uploadPhoto(event.target.files?.[0]); event.currentTarget.value = ""; }} />
                  </label>
                </div>
                {pendingPhoto && !selected && (
                  <p className="mt-3 rounded-xl border border-dashed border-border bg-surface-secondary p-3 text-xs text-muted">
                    Photo en attente : <strong className="text-foreground">{pendingPhoto.name}</strong>. Elle sera envoyée après la création de la fiche.
                  </p>
                )}
                {selected ? (
                  (selected.images || []).length === 0
                    ? <p className="mt-3 rounded-xl bg-surface-secondary p-4 text-xs text-muted">Aucune photo enregistrée. Une photo aide les visiteurs à identifier rapidement l’offre.</p>
                    : <div className="mt-4 grid grid-cols-2 gap-3 sm:grid-cols-3">{selected.images.map(image => <div key={image.id} className="relative overflow-hidden rounded-xl border border-border">{image.image_url && <img src={image.image_url} alt={image.alt_text || selected.name} className="aspect-square w-full object-cover" />}{image.is_cover && <span className="absolute left-2 top-2 rounded-full bg-white/90 px-2 py-1 text-[10px] font-semibold">Couverture</span>}{canWrite && <button type="button" onClick={() => void deleteImage(image.id)} aria-label="Supprimer la photo" className="absolute right-2 top-2 grid size-8 place-items-center rounded-full bg-white/90 text-red-700"><Trash2 size={14} /></button>}</div>)}</div>
                ) : !pendingPhoto ? (
                  <p className="mt-3 rounded-xl bg-surface-secondary p-4 text-xs text-muted">Tu peux choisir une photo dès maintenant : elle sera ajoutée automatiquement une fois la fiche créée.</p>
                ) : null}
              </div>
              {selected && <div className="mt-5 flex flex-wrap items-center justify-between gap-3 rounded-xl bg-surface-secondary p-3"><div><p className="text-xs font-semibold">État de la fiche</p><p className="mt-1 text-[11px] text-muted">Dernière vérification : {dateLabel(selected.last_verified_at)}</p></div><div className="flex items-center gap-2 text-xs">{selected.is_published ? <><Eye size={14} />Publiée</> : <><EyeOff size={14} />Brouillon</>}</div></div>}
            </section>
          </div>
        }
        {role === "reader" && <p className="mt-5 text-xs text-muted">Accès en lecture seule pour ton rôle sur cette activité.</p>}
      </div>
    </main>
  );
}
