"use client";

import Link from "next/link";
import { useCallback, useEffect, useMemo, useState, type FormEvent } from "react";
import { ArrowLeft, Bot, LoaderCircle, MessageCircle, RefreshCw, Send, UserRound } from "lucide-react";
import { createClient } from "@/lib/supabase/client";

const API_URL = (process.env.NEXT_PUBLIC_API_URL || "https://lbv-connect-api.onrender.com").replace(/\/$/, "");

type InboxMessage = {
  id: string;
  role: "user" | "assistant";
  sender_type?: "visitor" | "assistant" | "owner" | "system";
  content: string;
  created_at?: string;
};

type InboxConversation = {
  conversation_id: string;
  assistant_id: string;
  assistant_name: string;
  customer_id?: string | null;
  customer_name: string;
  created_at: string;
  human_takeover_active: boolean;
  last_message?: { role: string; sender_type?: string; content: string; created_at?: string } | null;
};

type CustomerProfile = {
  customer?: {
    display_name?: string;
    company_name?: string | null;
    status?: string;
    source_channel?: string;
    created_at?: string;
  };
  identities?: Array<{ identity_type: string; value_display: string; verified_at?: string | null }>;
  memory?: {
    attributes?: Record<string, unknown>;
    memory_summary?: string | null;
    first_seen_at?: string;
    last_seen_at?: string;
  } | null;
  activities?: Array<{
    id: string;
    activity_type: string;
    subject?: string | null;
    content?: string | null;
    occurred_at?: string;
    direction?: string;
  }>;
};

type ConversationDetail = {
  conversation: InboxConversation & { business_id?: string | null };
  customer_profile?: CustomerProfile | null;
  messages: InboxMessage[];
};

function shortDate(value?: string) {
  if (!value) return "";
  const date = new Date(value);
  return Number.isNaN(date.getTime())
    ? ""
    : new Intl.DateTimeFormat("fr-FR", { day: "2-digit", month: "short", hour: "2-digit", minute: "2-digit" }).format(date);
}

export default function AssistantInboxPage() {
  const supabase = useMemo(() => createClient(), []);
  const [conversations, setConversations] = useState<InboxConversation[]>([]);
  const [selectedId, setSelectedId] = useState("");
  const [detail, setDetail] = useState<ConversationDetail | null>(null);
  const [draft, setDraft] = useState("");
  const [loading, setLoading] = useState(true);
  const [detailLoading, setDetailLoading] = useState(false);
  const [sending, setSending] = useState(false);
  const [error, setError] = useState("");
  const [notice, setNotice] = useState("");

  const api = useCallback(async (path: string, init: RequestInit = {}) => {
    const { data: { session } } = await supabase.auth.getSession();
    if (!session?.user?.id || !session.access_token) throw new Error("Session ORIA expirée. Reconnecte-toi.");
    const headers = new Headers(init.headers);
    if (init.body && !headers.has("Content-Type")) headers.set("Content-Type", "application/json");
    headers.set("user-id", session.user.id);
    headers.set("authorization", `Bearer ${session.access_token}`);
    const response = await fetch(`${API_URL}${path}`, { ...init, headers, cache: "no-store" });
    const payload = await response.json().catch(() => ({}));
    if (!response.ok) throw new Error(payload.detail || "Une erreur est survenue.");
    return payload;
  }, [supabase]);

  const refreshList = useCallback(async () => {
    const payload = await api("/assistant/inbox/conversations?limit=60");
    const rows = Array.isArray(payload.conversations) ? payload.conversations as InboxConversation[] : [];
    setConversations(rows);
    setSelectedId(current => current || rows[0]?.conversation_id || "");
  }, [api]);

  const refreshDetail = useCallback(async (conversationId: string) => {
    if (!conversationId) return;
    const payload = await api(`/assistant/inbox/conversations/${encodeURIComponent(conversationId)}`);
    if (payload.conversation && Array.isArray(payload.messages)) {
      setDetail({
        conversation: payload.conversation as InboxConversation,
        customer_profile: payload.customer_profile as CustomerProfile | null,
        messages: payload.messages as InboxMessage[],
      });
    }
  }, [api]);

  const refresh = useCallback(async () => {
    try {
      await refreshList();
      if (selectedId) await refreshDetail(selectedId);
      setError("");
    } catch (err) {
      setError(err instanceof Error ? err.message : "Impossible d'actualiser la boîte de réception.");
    } finally {
      setLoading(false);
    }
  }, [refreshDetail, refreshList, selectedId]);

  useEffect(() => {
    let active = true;
    const loadInitialConversations = async () => {
      try {
        const payload = await api("/assistant/inbox/conversations?limit=60");
        if (!active) return;
        const rows = Array.isArray(payload.conversations) ? payload.conversations as InboxConversation[] : [];
        setConversations(rows);
        setSelectedId(current => current || rows[0]?.conversation_id || "");
        setError("");
      } catch (err) {
        if (active) setError(err instanceof Error ? err.message : "Impossible de charger les conversations.");
      } finally {
        if (active) setLoading(false);
      }
    };
    void loadInitialConversations();
    return () => { active = false; };
  }, [api]);

  useEffect(() => {
    if (!selectedId) return;
    let active = true;
    const loadSelectedConversation = async () => {
      try {
        const payload = await api(`/assistant/inbox/conversations/${encodeURIComponent(selectedId)}`);
        if (!active) return;
        if (payload.conversation && Array.isArray(payload.messages)) {
          setDetail({
            conversation: payload.conversation as InboxConversation,
            customer_profile: payload.customer_profile as CustomerProfile | null,
            messages: payload.messages as InboxMessage[],
          });
        }
      } catch (err) {
        if (active) setError(err instanceof Error ? err.message : "Conversation indisponible.");
      } finally {
        if (active) setDetailLoading(false);
      }
    };
    void loadSelectedConversation();
    return () => { active = false; };
  }, [api, selectedId]);

  useEffect(() => {
    const interval = window.setInterval(() => {
      void refreshList().catch(() => undefined);
      if (selectedId) void refreshDetail(selectedId).catch(() => undefined);
    }, 12000);
    return () => window.clearInterval(interval);
  }, [refreshDetail, refreshList, selectedId]);

  const send = async (event: FormEvent) => {
    event.preventDefault();
    const message = draft.trim();
    if (!selectedId || !message || sending) return;
    setSending(true);
    setError("");
    setNotice("");
    try {
      await api(`/assistant/inbox/conversations/${encodeURIComponent(selectedId)}/messages`, {
        method: "POST",
        body: JSON.stringify({ message }),
      });
      setDraft("");
      await refreshDetail(selectedId);
      await refreshList();
      setNotice("Message envoyé. La conversation est maintenant prise en charge par toi.");
    } catch (err) {
      setError(err instanceof Error ? err.message : "Le message n'a pas pu être envoyé.");
    } finally {
      setSending(false);
    }
  };

  const startTakeover = async () => {
    if (!selectedId) return;
    setError("");
    setNotice("");
    try {
      await api(`/assistant/inbox/conversations/${encodeURIComponent(selectedId)}/takeover`, {
        method: "PATCH",
        body: JSON.stringify({ active: true }),
      });
      await refreshDetail(selectedId);
      setNotice("Tu as pris la main sur cette conversation. Le client peut maintenant te répondre directement.");
    } catch (err) {
      setError(err instanceof Error ? err.message : "Impossible de prendre la main sur cette conversation.");
    }
  };

  const releaseTakeover = async () => {
    if (!selectedId || !detail) return;
    setError("");
    setNotice("");
    try {
      await api(`/assistant/inbox/conversations/${encodeURIComponent(selectedId)}/takeover`, {
        method: "PATCH",
        body: JSON.stringify({ active: false }),
      });
      await refreshDetail(selectedId);
      setNotice("ORIA Assistant a repris la conversation.");
    } catch (err) {
      setError(err instanceof Error ? err.message : "Impossible de rendre la main à ORIA.");
    }
  };

  const currentDetail = detail?.conversation.conversation_id === selectedId ? detail : null;
  const active = currentDetail?.conversation;
  const customerProfile = currentDetail?.customer_profile;
  const customerAttributes = customerProfile?.memory?.attributes || {};
  const selectedSummary = conversations.find(item => item.conversation_id === selectedId);

  return (
    <main className="min-h-screen bg-background text-foreground">
      <div className="mx-auto flex max-w-7xl flex-col gap-5 px-4 py-6 sm:px-6 lg:py-9">
        <header className="flex flex-wrap items-center justify-between gap-3">
          <div>
            <Link href="/assistant" className="mb-3 inline-flex items-center gap-2 text-xs font-medium text-muted hover:text-foreground">
              <ArrowLeft size={14} /> Retour à mes assistants
            </Link>
            <h1 className="text-2xl font-semibold tracking-tight">Boîte de réception</h1>
            <p className="mt-1 text-sm text-muted">Retrouve les échanges de tes assistants et réponds directement aux clients.</p>
          </div>
          <button type="button" onClick={() => void refresh()} className="inline-flex items-center gap-2 rounded-xl border border-border px-3 py-2.5 text-sm font-medium hover:bg-surface-secondary">
            <RefreshCw size={15} /> Actualiser
          </button>
        </header>

        {error && <p role="alert" className="rounded-xl border border-red-200 bg-red-50 px-4 py-3 text-sm text-red-800">{error}</p>}
        {notice && <p role="status" className="rounded-xl border border-border bg-surface-secondary px-4 py-3 text-sm">{notice}</p>}

        <section className="grid min-h-[68vh] overflow-hidden rounded-2xl border border-border bg-surface lg:grid-cols-[340px_minmax(0,1fr)]">
          <aside className="border-b border-border lg:border-b-0 lg:border-r">
            <div className="border-b border-border px-4 py-4">
              <p className="text-sm font-semibold">Conversations</p>
              <p className="mt-1 text-xs text-muted">{conversations.length} échange(s) chargé(s)</p>
            </div>
            <div className="max-h-[66vh] overflow-y-auto">
              {loading ? (
                <div className="flex items-center gap-2 px-4 py-8 text-sm text-muted"><LoaderCircle className="animate-spin" size={16} /> Chargement…</div>
              ) : conversations.length === 0 ? (
                <div className="px-5 py-10 text-center">
                  <MessageCircle className="mx-auto text-muted" size={24} />
                  <p className="mt-3 text-sm font-medium">Aucune conversation</p>
                  <p className="mt-1 text-xs leading-5 text-muted">Les prochains échanges de tes assistants apparaîtront ici.</p>
                </div>
              ) : conversations.map(item => (
                <button key={item.conversation_id} type="button" onClick={() => { setSelectedId(item.conversation_id); setNotice(""); setError(""); }} className={`block w-full border-b border-border px-4 py-4 text-left transition hover:bg-surface-secondary ${selectedId === item.conversation_id ? "bg-surface-secondary" : ""}`}>
                  <div className="flex items-start justify-between gap-2">
                    <span className="truncate text-sm font-semibold">{item.customer_name || "Visiteur"}</span>
                    {item.human_takeover_active && <span className="shrink-0 rounded-full bg-amber-100 px-2 py-0.5 text-[10px] font-semibold text-amber-800">En cours</span>}
                  </div>
                  <p className="mt-1 truncate text-[11px] text-muted">{item.assistant_name}</p>
                  <p className="mt-2 line-clamp-2 text-xs leading-5 text-muted">{item.last_message?.content || "Nouvelle conversation"}</p>
                  <p className="mt-2 text-[10px] text-muted">{shortDate(item.last_message?.created_at || item.created_at)}</p>
                </button>
              ))}
            </div>
          </aside>

          <section className="flex min-h-[68vh] flex-col">
            {!selectedId ? (
              <div className="flex flex-1 flex-col items-center justify-center px-6 py-16 text-center">
                <MessageCircle size={30} className="text-muted" />
                <p className="mt-3 text-sm font-medium">Sélectionne une conversation</p>
                <p className="mt-1 text-xs text-muted">Tu pourras consulter l&apos;historique et écrire au client.</p>
              </div>
            ) : (
              <>
                <div className="flex flex-wrap items-center justify-between gap-3 border-b border-border px-4 py-4 sm:px-6">
                  <div className="min-w-0">
                    <h2 className="truncate text-base font-semibold">{active?.customer_name || selectedSummary?.customer_name || "Visiteur"}</h2>
                    <p className="mt-1 text-xs text-muted">{active?.assistant_name || selectedSummary?.assistant_name || "Assistant ORIA"} · {active?.customer_id ? "Fiche client associée" : "Profil visiteur"}</p>
                  </div>
                  {active?.human_takeover_active && (
                    <button type="button" onClick={() => void releaseTakeover()} className="rounded-xl border border-border px-3 py-2 text-xs font-semibold hover:bg-surface-secondary">
                      Rendre la main à ORIA
                    </button>
                  )}
                </div>
                {customerProfile?.customer && (
                  <section className="grid gap-3 border-b border-border bg-surface px-4 py-4 sm:grid-cols-2 sm:px-6">
                    <div className="min-w-0">
                      <p className="text-[10px] font-semibold uppercase tracking-wider text-muted">Fiche client ORIA Commerce</p>
                      <p className="mt-1 truncate text-sm font-semibold">{customerProfile.customer.display_name || active?.customer_name || "Visiteur"}</p>
                      <p className="mt-1 text-xs text-muted">
                        {customerProfile.customer.company_name || "Client particulier"} · {customerProfile.customer.status || "lead"} · {customerProfile.customer.source_channel || "web"}
                      </p>
                      <p className="mt-2 text-[11px] text-muted">Créée le {shortDate(customerProfile.customer.created_at)}</p>
                    </div>
                    <div className="min-w-0 space-y-1.5 text-xs">
                      {(typeof customerAttributes.email_candidate === "string" || typeof customerAttributes.phone_candidate === "string") ? (
                        <>
                          <p className="font-semibold">Coordonnées communiquées · à confirmer</p>
                          {typeof customerAttributes.email_candidate === "string" && <p className="break-all text-muted">E-mail : {customerAttributes.email_candidate}</p>}
                          {typeof customerAttributes.phone_candidate === "string" && <p className="text-muted">Téléphone : {customerAttributes.phone_candidate}</p>}
                        </>
                      ) : <p className="text-muted">Aucune coordonnée communiquée pour le moment.</p>}
                      {customerProfile.memory?.memory_summary && <p className="mt-2 line-clamp-3 text-muted">{customerProfile.memory.memory_summary}</p>}
                      {customerProfile.identities?.filter(identity => identity.verified_at).map(identity => (
                        <p key={`${identity.identity_type}-${identity.value_display}`} className="text-muted">
                          {identity.identity_type === "email" ? "E-mail vérifié" : identity.identity_type === "phone" ? "Téléphone vérifié" : "Identité vérifiée"} : {identity.value_display}
                        </p>
                      ))}
                    </div>
                    {customerProfile.activities && customerProfile.activities.length > 0 && (
                      <div className="sm:col-span-2">
                        <p className="mb-2 text-[10px] font-semibold uppercase tracking-wider text-muted">Activités récentes</p>
                        <div className="grid gap-2 sm:grid-cols-2">
                          {customerProfile.activities.slice(0, 4).map(activity => (
                            <div key={activity.id} className="rounded-lg bg-surface-secondary px-3 py-2">
                              <p className="text-xs font-medium">{activity.subject || activity.activity_type}</p>
                              <p className="mt-1 line-clamp-2 text-[11px] leading-5 text-muted">{activity.content || "Activité enregistrée"}</p>
                            </div>
                          ))}
                        </div>
                      </div>
                    )}
                  </section>
                )}
                <div className="flex-1 space-y-4 overflow-y-auto bg-background/50 px-4 py-5 sm:px-6">
                  {detailLoading && !active ? <p className="text-sm text-muted">Chargement de la conversation…</p> : null}
                  {currentDetail?.messages.map(message => {
                    const fromOwner = message.sender_type === "owner";
                    const fromVisitor = message.sender_type === "visitor" || message.role === "user";
                    return (
                      <div key={message.id} className={`flex ${fromVisitor ? "justify-end" : "justify-start"}`}>
                        <div className={`max-w-[85%] rounded-2xl px-4 py-3 text-sm leading-6 shadow-sm ${fromVisitor ? "bg-foreground text-background" : "border border-border bg-surface"}`}>
                          <div className={`mb-1 flex items-center gap-1.5 text-[10px] font-semibold ${fromVisitor ? "text-background/70" : "text-muted"}`}>
                            {fromVisitor ? <UserRound size={12}/> : fromOwner ? <UserRound size={12}/> : <Bot size={12}/>}
                            {fromVisitor ? "Client" : fromOwner ? "Toi / équipe" : active?.assistant_name || "ORIA Assistant"}
                            <span>· {shortDate(message.created_at)}</span>
                          </div>
                          <p className="whitespace-pre-wrap break-words">{message.content}</p>
                        </div>
                      </div>
                    );
                  })}
                  {currentDetail?.messages.length === 0 && <p className="py-8 text-center text-xs text-muted">Aucun message enregistré.</p>}
                </div>
                {active?.human_takeover_active ? (
                  <form onSubmit={send} className="flex items-end gap-2 border-t border-border bg-surface px-4 py-4 sm:px-6">
                    <textarea value={draft} onChange={event => setDraft(event.target.value)} rows={2} maxLength={6000} placeholder="Répondre directement au client…" className="min-h-12 flex-1 resize-y rounded-xl border border-border bg-background px-3 py-3 text-sm outline-none focus:border-foreground" />
                    <button type="submit" disabled={!draft.trim() || sending} className="inline-flex h-11 shrink-0 items-center gap-2 rounded-xl bg-foreground px-4 text-sm font-semibold text-background disabled:opacity-50">
                      {sending ? <LoaderCircle className="animate-spin" size={15}/> : <Send size={15}/>} Envoyer
                    </button>
                  </form>
                ) : (
                  <div className="flex flex-wrap items-center justify-between gap-3 border-t border-border bg-surface px-4 py-4 sm:px-6">
                    <p className="text-xs leading-5 text-muted">ORIA Assistant gère actuellement cette conversation.</p>
                    <button type="button" onClick={() => void startTakeover()} className="rounded-xl border border-border px-3 py-2 text-xs font-semibold hover:bg-surface-secondary">Prendre la main</button>
                  </div>
                )}
              </>
            )}
          </section>
        </section>
      </div>
    </main>
  );
}
