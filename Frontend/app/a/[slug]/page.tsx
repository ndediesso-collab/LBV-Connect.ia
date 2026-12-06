"use client";


import { OriaRichMessage } from "@/components/oria-chat/OriaRichMessage";
import Link from "next/link";
import { useParams } from "next/navigation";
import { useCallback, useEffect, useMemo, useRef, useState, type FormEvent } from "react";
import {
  ArrowLeft, ArrowRight, ArrowUp, Bell, Building2, CalendarDays, CarFront, Check, Copy, Download, Eye, FileText, Hotel, LoaderCircle,
  LockKeyhole, MapPin, MessageCircle, Plus, Smartphone, Store, Ticket, X,
} from "lucide-react";

const API_URL = (process.env.NEXT_PUBLIC_API_URL || "https://lbv-connect-api.onrender.com").replace(/\/$/, "");

type PublicAssistant = {
  name: string;
  description: string;
  welcome_message: string;
  slug: string;
  ticketing_enabled?: boolean;
  catalog_enabled?: boolean;
  ticketing_notice?: string;
  banner_url?: string | null;
  visitor_push_public_key?: string | null;
};
type PublicTicketType = {
  id: string;
  name: string;
  description: string | null;
  unit_price: number;
  available: number;
};
type PublicTicketEvent = {
  id: string;
  slug: string;
  title: string;
  description: string | null;
  venue: string;
  starts_at: string;
  ends_at: string | null;
  timezone: string;
  currency: string;
  airtel_money_number: string | null;
  moov_money_number: string | null;
  payment_instructions: string | null;
  ticket_types: PublicTicketType[];
};
type AssistantTicketOrder = {
  order_id: string;
  event_id: string;
  event_title: string;
  event_slug: string;
  ticket_type_id: string;
  ticket_type_name: string;
  quantity: number;
  unit_price: number;
  total_amount: number;
  currency: string;
  payment_method: "airtel_money" | "moov_money";
  payment_status: string;
  payment_reference: string | null;
  buyer_name: string;
  buyer_phone: string;
  payer_name: string | null;
  payer_phone: string | null;
  reference: string;
  expires_at: string | null;
  airtel_money_number: string | null;
  moov_money_number: string | null;
  payment_instructions: string | null;
  document?: { id: string; title: string; file_name: string; published_at: string } | null;
};
type PublicAttachment = {
  id: string;
  document_type: "ticket" | "receipt" | "other";
  title: string;
  file_name: string;
  content_type: "application/pdf";
  published_at?: string;
};
type Message = {
  id: string;
  role: "user" | "assistant";
  sender_type?: "visitor" | "assistant" | "owner" | "system";
  content: string;
  created_at?: string;
  attachments?: PublicAttachment[];
};
type VisitorSession = { conversation_id: string; visitor_token: string };
type ConversationSummary = { conversation_id: string; created_at: string };
type VisitorIdentityStore = {
  visitor_token: string;
  active_conversation_id: string;
  conversations: ConversationSummary[];
};
type PendingRequest = {
  draft_id: string;
  request_type: string;
  summary: string;
  customer_name: string;
  customer_phone: string;
  customer_email?: string | null;
  details: Record<string, string>;
};
type PublicCatalogItem = {
  id: string;
  item_type: "product" | "service";
  name: string;
  description: string | null;
  category: string | null;
  price_mode: "fixed" | "from" | "on_request";
  price_amount: number | null;
  currency: string;
  price_unit: string;
  availability_status: "available" | "limited" | "sold_out" | "unavailable" | "on_request";
  quantity_available: number | null;
  availability_note: string | null;
  availability_from: string | null;
  availability_until: string | null;
  conditions: string | null;
  attributes: Record<string, string | number | boolean>;
  images: Array<{ id: string; image_url: string | null; alt_text?: string | null; is_cover: boolean }>;
};
type PublicRequestWorkflow = {
  id: string;
  request_type: string;
  summary: string;
  created_at: string;
  workflow: {
    workflow_status: string;
    owner_message?: string | null;
    rejection_reason?: string | null;
    payment_amount?: number | null;
    currency?: string | null;
    payment_instructions?: string | null;
    payment_due_at?: string | null;
    payment_method?: string | null;
    payment_reference?: string | null;
    payment_submitted_at?: string | null;
    payment_confirmed_at?: string | null;
  };
};
type RequestPaymentDraft = { payment_method: "airtel_money" | "moov_money" | "cash" | "bank_transfer" | "other"; payment_reference: string; payer_name: string; payer_phone: string };

class PublicApiError extends Error {
  status: number;
  constructor(message: string, status: number) {
    super(message);
    this.status = status;
  }
}

function decodeVapidPublicKey(value: string): ArrayBuffer {
  const normalized = value.replace(/-/g, "+").replace(/_/g, "/");
  const padded = normalized + "=".repeat((4 - normalized.length % 4) % 4);
  const raw = atob(padded);
  const buffer = new ArrayBuffer(raw.length);
  const bytes = new Uint8Array(buffer);
  for (let index = 0; index < raw.length; index += 1) bytes[index] = raw.charCodeAt(index);
  return buffer;
}

function initialsFromName(name: string): string {
  const words = name.trim().split(/\s+/).filter(Boolean);
  if (!words.length) return "IA";
  return words.slice(0, 2).map((word) => Array.from(word)[0]?.toUpperCase() || "").join("") || "IA";
}

function suggestionsFor(name: string, description: string): string[] {
  const value = `${name} ${description}`.toLocaleLowerCase("fr");
  if (/(location|voiture|véhicule|automobile|transport|chauffeur)/.test(value)) {
    return ["Quels véhicules proposez-vous ?", "Quelles sont les conditions de location ?", "Comment réserver un véhicule ?"];
  }
  if (/(hôtel|hotel|hébergement|chambre|séjour)/.test(value)) {
    return ["Quels sont vos tarifs ?", "Quels services proposez-vous ?", "Comment réserver ?"];
  }
  if (/(boutique|vente|vêtement|mode|produit|commande)/.test(value)) {
    return ["Quels produits proposez-vous ?", "Quels sont vos tarifs ?", "Comment passer une commande ?"];
  }
  return ["Quels sont vos services ?", "Quels sont vos tarifs ?", "Comment vous contacter ?"];
}

function userFacingError(error: unknown): string {
  if (error instanceof PublicApiError) {
    if (error.status === 400 || error.status === 422) return error.message || "Vérifiez votre message puis réessayez.";
    if (error.status === 402) return "Cet assistant est momentanément indisponible. Merci de contacter directement l'entreprise.";
    if (error.status === 401 || error.status === 404) return "Cette session n'est plus valide. Utilisez « Recommencer » pour ouvrir une nouvelle conversation.";
    if (error.status === 409) return "Une réponse précédente doit être terminée. Patientez quelques instants avant de réessayer.";
    if (error.status === 429) return "Un grand nombre de demandes vient d'être envoyé. Patientez un instant avant de réessayer.";
    if (error.status >= 500) return "Le service rencontre actuellement un problème temporaire. Votre message est conservé dans le champ : vous pourrez réessayer dans un instant.";
    return error.message || "Votre demande n'a pas pu être traitée.";
  }
  return "La connexion au service a été interrompue. Vérifiez votre connexion puis réessayez.";
}

type PublicAssistantView = "chat" | "catalogue" | "billetterie";

export function PublicAssistantPage({ view = "chat" }: { view?: PublicAssistantView } = {}) {
  const params = useParams<{ slug: string }>();
  const slug = String(params.slug || "");
  const [assistant, setAssistant] = useState<PublicAssistant | null>(null);
  const [messages, setMessages] = useState<Message[]>([]);
  const [pendingRequest, setPendingRequest] = useState<PendingRequest | null>(null);
  const [catalogItems, setCatalogItems] = useState<PublicCatalogItem[]>([]);
  const [catalogLoading, setCatalogLoading] = useState(false);
  const [catalogError, setCatalogError] = useState("");
  const [visitorRequestWorkflows, setVisitorRequestWorkflows] = useState<PublicRequestWorkflow[]>([]);
  const [requestPaymentDrafts, setRequestPaymentDrafts] = useState<Record<string, RequestPaymentDraft>>({});
  const [submittingRequestPaymentId, setSubmittingRequestPaymentId] = useState<string | null>(null);
  const [requestWorkflowNotice, setRequestWorkflowNotice] = useState("");
  const [humanTakeoverActive, setHumanTakeoverActive] = useState(false);
  const [visitorPushEnabled, setVisitorPushEnabled] = useState(false);
  const [visitorPushBusy, setVisitorPushBusy] = useState(false);
  const [visitorPushNotice, setVisitorPushNotice] = useState("");
  const [identityRecoveryOpen, setIdentityRecoveryOpen] = useState(false);
  const [identityRecoveryMode, setIdentityRecoveryMode] = useState<"idle" | "created" | "verify" | "email">("idle");
  const [identityRecoveryBundle, setIdentityRecoveryBundle] = useState("");
  const [identityRecoveryInput, setIdentityRecoveryInput] = useState("");
  const [identityRecoveryEmailInput, setIdentityRecoveryEmailInput] = useState("");
  const [identityRecoveryEmailCode, setIdentityRecoveryEmailCode] = useState("");
  const [identityRecoveryEmailChallengeId, setIdentityRecoveryEmailChallengeId] = useState("");
  const [identityRecoveryExpiresAt, setIdentityRecoveryExpiresAt] = useState("");
  const [identityRecoveryBusy, setIdentityRecoveryBusy] = useState(false);
  const [identityRecoveryNotice, setIdentityRecoveryNotice] = useState("");
  const [identityRecoveryError, setIdentityRecoveryError] = useState("");
  const [identityRecoveryCopied, setIdentityRecoveryCopied] = useState(false);
  const [identityRecoveryCodeVisible, setIdentityRecoveryCodeVisible] = useState(false);
  const [confirmingRequest, setConfirmingRequest] = useState(false);
  const [copiedMessageId, setCopiedMessageId] = useState<string | null>(null);
  const [visitor, setVisitor] = useState<VisitorSession | null>(null);
  const [conversationList, setConversationList] = useState<ConversationSummary[]>([]);
  const [draft, setDraft] = useState("");
  const [loading, setLoading] = useState(true);
  const [sending, setSending] = useState(false);
  const [restarting, setRestarting] = useState(false);
  const [error, setError] = useState("");
  const [ticketEvents, setTicketEvents] = useState<PublicTicketEvent[]>([]);
  const [ticketOrders, setTicketOrders] = useState<AssistantTicketOrder[]>([]);
  const [ticketingLoading, setTicketingLoading] = useState(true);
  const [ticketingError, setTicketingError] = useState("");
  const [ticketingNotice, setTicketingNotice] = useState("");
  const [selectedTicketEventSlug, setSelectedTicketEventSlug] = useState("");
  const [selectedTicketTypeId, setSelectedTicketTypeId] = useState("");
  const [ticketQuantity, setTicketQuantity] = useState(1);
  const [ticketBuyerName, setTicketBuyerName] = useState("");
  const [ticketBuyerPhone, setTicketBuyerPhone] = useState("");
  const [ticketBuyerEmail, setTicketBuyerEmail] = useState("");
  const [ticketPaymentMethod, setTicketPaymentMethod] = useState<"airtel_money" | "moov_money">("airtel_money");
  const [creatingTicketOrder, setCreatingTicketOrder] = useState(false);
  const [paymentPayerNameDrafts, setPaymentPayerNameDrafts] = useState<Record<string, string>>({});
  const [paymentPayerPhoneDrafts, setPaymentPayerPhoneDrafts] = useState<Record<string, string>>({});
  const [submittingPaymentOrderId, setSubmittingPaymentOrderId] = useState<string | null>(null);
  const ticketOrderRequestRef = useRef<{ fingerprint: string; requestId: string } | null>(null);
  const conversationRef = useRef<HTMLElement>(null);
  const inputRef = useRef<HTMLTextAreaElement>(null);
  const bottomRef = useRef<HTMLDivElement>(null);
  const pendingRequestRef = useRef<{ message: string; requestId: string } | null>(null);
  const storageKey = useMemo(() => `oria-assistant-session:${slug}`, [slug]);

  const fetchPublic = useCallback(async (path: string, init: RequestInit = {}) => {
    const headers = new Headers(init.headers);
    if (init.body && !headers.has("Content-Type")) headers.set("Content-Type", "application/json");
    let response: Response;
    try {
      response = await fetch(`${API_URL}${path}`, { ...init, headers, cache: "no-store" });
    } catch {
      throw new PublicApiError("Connexion au service indisponible.", 0);
    }
    const raw = await response.text();
    let payload: Record<string, unknown> = {};
    try {
      payload = raw ? JSON.parse(raw) as Record<string, unknown> : {};
    } catch {
      payload = {};
    }
    if (!response.ok) {
      const detail = typeof payload.detail === "string" ? payload.detail : "";
      throw new PublicApiError(detail, response.status);
    }
    return payload;
  }, []);

  const loadMessages = useCallback(async (session: VisitorSession) => {
    const payload = await fetchPublic(
      `/assistant/public/${encodeURIComponent(slug)}/conversations/${encodeURIComponent(session.conversation_id)}/messages`,
      { headers: { "x-oria-visitor-token": session.visitor_token } },
    );
    const incomingMessages = Array.isArray(payload.messages) ? payload.messages as Message[] : [];
    setMessages(current => {
      const unchanged = current.length === incomingMessages.length && current.every((item, index) => {
        const incoming = incomingMessages[index];
        return item.id === incoming.id
          && item.content === incoming.content
          && JSON.stringify(item.attachments || []) === JSON.stringify(incoming.attachments || []);
      });
      return unchanged ? current : incomingMessages;
    });
    setPendingRequest(payload.pending_request && typeof payload.pending_request === "object" ? payload.pending_request as PendingRequest : null);
    setHumanTakeoverActive(payload.human_takeover_active === true);
  }, [fetchPublic, slug]);

  const loadTicketingData = useCallback(async (session: VisitorSession) => {
    const eventPayload = await fetchPublic(
      `/assistant/public/${encodeURIComponent(slug)}/ticketing/events`,
    );
    const orderPayload = await fetchPublic(
      `/assistant/public/${encodeURIComponent(slug)}/conversations/${encodeURIComponent(session.conversation_id)}/ticket-orders`,
      { headers: { "x-oria-visitor-token": session.visitor_token } },
    );
    const events = Array.isArray(eventPayload.events) ? eventPayload.events as PublicTicketEvent[] : [];
    const orders = Array.isArray(orderPayload.orders) ? orderPayload.orders as AssistantTicketOrder[] : [];
    setTicketEvents(events);
    setTicketOrders(orders);
    setSelectedTicketEventSlug(current => events.some(item => item.slug === current) ? current : events[0]?.slug || "");
    setSelectedTicketTypeId(current => {
      const selectedEvent = events.find(item => item.slug === selectedTicketEventSlug) || events[0];
      return selectedEvent?.ticket_types.some(item => item.id === current)
        ? current
        : selectedEvent?.ticket_types[0]?.id || "";
    });
    setTicketingError("");
  }, [fetchPublic, selectedTicketEventSlug, slug]);

  const loadPublicCatalog = useCallback(async () => {
    setCatalogLoading(true);
    setCatalogError("");
    try {
      const payload = await fetchPublic(`/assistant/public/${encodeURIComponent(slug)}/catalog`);
      setCatalogItems(Array.isArray(payload.items) ? payload.items as PublicCatalogItem[] : []);
    } catch (err) {
      setCatalogError(err instanceof PublicApiError ? err.message : "Le catalogue est momentanément indisponible.");
    } finally {
      setCatalogLoading(false);
    }
  }, [fetchPublic, slug]);

  const loadVisitorRequestWorkflows = useCallback(async (session: VisitorSession) => {
    const payload = await fetchPublic(
      `/assistant/public/${encodeURIComponent(slug)}/conversations/${encodeURIComponent(session.conversation_id)}/requests`,
      { headers: { "x-oria-visitor-token": session.visitor_token } },
    );
    setVisitorRequestWorkflows(Array.isArray(payload.requests) ? payload.requests as PublicRequestWorkflow[] : []);
  }, [fetchPublic, slug]);

  const createVisitorSession = useCallback(async (existingVisitorToken?: string): Promise<VisitorSession> => {
    const started = await fetchPublic(
      `/assistant/public/${encodeURIComponent(slug)}/conversations`,
      {
        method: "POST",
        body: JSON.stringify(existingVisitorToken ? { visitor_token: existingVisitorToken } : {}),
      },
    );
    const session = {
      conversation_id: String(started.conversation_id || ""),
      visitor_token: String(started.visitor_token || existingVisitorToken || ""),
    };
    if (!session.conversation_id || !session.visitor_token) {
      throw new PublicApiError("Impossible de démarrer cette conversation.", 503);
    }
    return session;
  }, [fetchPublic, slug]);

  const listVisitorConversations = useCallback(async (visitorToken: string): Promise<ConversationSummary[]> => {
    const payload = await fetchPublic(
      `/assistant/public/${encodeURIComponent(slug)}/conversations`,
      { headers: { "x-oria-visitor-token": visitorToken } },
    );
    return Array.isArray(payload.conversations) ? payload.conversations as ConversationSummary[] : [];
  }, [fetchPublic, slug]);

  const persistVisitorIdentity = useCallback((
    visitorToken: string,
    activeConversationId: string,
    list: ConversationSummary[],
  ) => {
    setConversationList(list);
    const value: VisitorIdentityStore = {
      visitor_token: visitorToken,
      active_conversation_id: activeConversationId,
      conversations: list,
    };
    try { window.localStorage.setItem(storageKey, JSON.stringify(value)); } catch { /* session valable dans l'onglet */ }
  }, [storageKey]);

  useEffect(() => {
    let active = true;
    async function initialize() {
      setLoading(true);
      setError("");
      try {
        const info = await fetchPublic(`/assistant/public/${encodeURIComponent(slug)}`);
        if (!active) return;
        const publicAssistant = info.assistant as PublicAssistant;
        if (!publicAssistant?.name) throw new PublicApiError("Cet assistant n'est pas disponible publiquement.", 404);
        setAssistant(publicAssistant);
        setVisitorPushNotice("");
        if (view === "chat") {
          const prefilledMessage = new URLSearchParams(window.location.search).get("message");
          if (prefilledMessage) {
            setDraft(prefilledMessage.slice(0, 8000));
            window.history.replaceState({}, "", window.location.pathname);
          }
        }

        if (view === "catalogue") {
          setVisitor(null);
          setMessages([]);
          setConversationList([]);
          return;
        }

        let storedToken = "";
        let activeConversationId = "";
        try {
          const stored = window.localStorage.getItem(storageKey);
          if (stored) {
            const parsed = JSON.parse(stored) as Partial<VisitorIdentityStore & VisitorSession>;
            storedToken = String(parsed.visitor_token || "");
            activeConversationId = String(parsed.active_conversation_id || parsed.conversation_id || "");
          }
        } catch {
          storedToken = "";
          activeConversationId = "";
        }

        let session: VisitorSession | null = null;
        if (storedToken) {
          try {
            let list = await listVisitorConversations(storedToken);
            if (!active) return;
            let activeId = list.some(item => item.conversation_id === activeConversationId)
              ? activeConversationId
              : list[0]?.conversation_id || "";

            // Compatibility: older browser storage held one conversation only.
            if (!activeId && activeConversationId) {
              const legacySession = { conversation_id: activeConversationId, visitor_token: storedToken };
              try {
                await loadMessages(legacySession);
                list = [{ conversation_id: activeConversationId, created_at: new Date().toISOString() }];
                activeId = activeConversationId;
                session = legacySession;
              } catch {
                session = null;
              }
            }

            if (activeId && !session) {
              session = { conversation_id: activeId, visitor_token: storedToken };
              await loadMessages(session);
            }
            if (session) {
              persistVisitorIdentity(storedToken, session.conversation_id, list);
            } else {
              session = await createVisitorSession(storedToken);
              list = [{ conversation_id: session.conversation_id, created_at: new Date().toISOString() }, ...list];
              persistVisitorIdentity(storedToken, session.conversation_id, list);
              if (active) setMessages([]);
            }
          } catch {
            session = null;
          }
        }

        if (!session) {
          session = await createVisitorSession();
          const list = [{ conversation_id: session.conversation_id, created_at: new Date().toISOString() }];
          persistVisitorIdentity(session.visitor_token, session.conversation_id, list);
          if (active) setMessages([]);
        }
        if (active) setVisitor(session);
      } catch (err) {
        if (active) {
          setError(userFacingError(err));
          if (view === "billetterie") setTicketingLoading(false);
        }
      } finally {
        if (active) setLoading(false);
      }
    }
    if (slug) void initialize();
    return () => { active = false; };
  }, [createVisitorSession, fetchPublic, listVisitorConversations, loadMessages, persistVisitorIdentity, slug, storageKey, view]);

  useEffect(() => {
    if (view !== "catalogue" || !assistant?.catalog_enabled || loading) return;
    void Promise.resolve().then(() => loadPublicCatalog());
  }, [view, assistant?.catalog_enabled, loading, loadPublicCatalog]);

  useEffect(() => {
    if (view !== "chat" || !visitor || loading) return;
    void Promise.resolve()
      .then(() => loadVisitorRequestWorkflows(visitor))
      .catch(() => { /* Keep the current request state during a temporary public API failure. */ });
  }, [view, visitor, loading, loadVisitorRequestWorkflows]);

  useEffect(() => {
    if (view !== "chat") return;
    bottomRef.current?.scrollIntoView({ behavior: "smooth", block: "end" });
  }, [view, messages, sending]);

  // Refresh the active transcript while the visitor keeps the shop open so a
  // merchant's newly published ticket or receipt appears without a reload.
  useEffect(() => {
    if (view !== "chat" || !visitor || loading) return;
    const refresh = () => {
      if (document.visibilityState === "visible") {
        void loadMessages(visitor).catch(() => { /* keep the current transcript during transient outages */ });
        void loadVisitorRequestWorkflows(visitor).catch(() => { /* keep previous request status */ });
      }
    };
    const interval = window.setInterval(refresh, 25_000);
    window.addEventListener("focus", refresh);
    return () => {
      window.clearInterval(interval);
      window.removeEventListener("focus", refresh);
    };
  }, [view, visitor, loading, loadMessages, loadVisitorRequestWorkflows]);

  useEffect(() => {
    if (view !== "billetterie" || !assistant?.ticketing_enabled || loading) return;
    if (!visitor) return;
    let active = true;
    const refresh = () => {
      if (document.visibilityState !== "visible") return;
      void loadTicketingData(visitor)
        .catch((err) => {
          if (active) setTicketingError(err instanceof PublicApiError ? err.message : "La billetterie est momentanément indisponible.");
        })
        .finally(() => { if (active) setTicketingLoading(false); });
    };
    // Start the first fetch from a scheduled callback rather than synchronously
    // from the effect; this keeps the subscription effect render-neutral.
    const initialRefresh = window.setTimeout(refresh, 0);
    const interval = window.setInterval(refresh, 20_000);
    window.addEventListener("focus", refresh);
    return () => {
      active = false;
      window.clearTimeout(initialRefresh);
      window.clearInterval(interval);
      window.removeEventListener("focus", refresh);
    };
  }, [view, assistant?.ticketing_enabled, visitor, loading, loadTicketingData]);

  const selectedTicketEvent = ticketEvents.find(item => item.slug === selectedTicketEventSlug) || ticketEvents[0] || null;
  const selectedTicketType = selectedTicketEvent?.ticket_types.find(item => item.id === selectedTicketTypeId)
    || selectedTicketEvent?.ticket_types[0] || null;

  const createAssistantTicketOrder = async (event: FormEvent) => {
    event.preventDefault();
    if (!visitor || !selectedTicketEvent || !selectedTicketType || creatingTicketOrder) return;
    setCreatingTicketOrder(true);
    setTicketingError("");
    setTicketingNotice("");
    const orderInput = {
      ticket_type_id: selectedTicketType.id,
      quantity: ticketQuantity,
      buyer_name: ticketBuyerName.trim(),
      buyer_phone: ticketBuyerPhone.trim(),
      buyer_email: ticketBuyerEmail.trim() || null,
      payment_method: ticketPaymentMethod,
    };
    const fingerprint = JSON.stringify(orderInput);
    if (!ticketOrderRequestRef.current || ticketOrderRequestRef.current.fingerprint !== fingerprint) {
      ticketOrderRequestRef.current = { fingerprint, requestId: crypto.randomUUID() };
    }
    try {
      const created = await fetchPublic(
        `/assistant/public/${encodeURIComponent(slug)}/conversations/${encodeURIComponent(visitor.conversation_id)}/ticket-orders`,
        {
          method: "POST",
          headers: { "x-oria-visitor-token": visitor.visitor_token },
          body: JSON.stringify({ ...orderInput, request_id: ticketOrderRequestRef.current.requestId }),
        },
      );
      setTicketingNotice("Votre commande est enregistrée. Suivez les instructions de paiement ci-dessous ; le marchand doit confirmer l'encaissement avant l'émission des billets.");
      setTicketBuyerName("");
      setTicketBuyerPhone("");
      setTicketBuyerEmail("");
      await loadTicketingData(visitor);
      if (!created.order) throw new PublicApiError("La commande n'a pas pu être récupérée.", 503);
      ticketOrderRequestRef.current = null;
    } catch (err) {
      setTicketingError(err instanceof PublicApiError ? err.message : "La commande n'a pas pu être enregistrée. Vérifiez votre connexion puis réessayez.");
    } finally {
      setCreatingTicketOrder(false);
    }
  };

  const submitVisitorRequestPayment = async (request: PublicRequestWorkflow) => {
    if (!visitor || submittingRequestPaymentId) return;
    const draft = requestPaymentDrafts[request.id] || {
      payment_method: "airtel_money", payment_reference: "", payer_name: "", payer_phone: "",
    };
    if (!draft.payment_reference.trim() || draft.payer_name.trim().length < 2 || !/^\\+[1-9][0-9]{7,14}$/.test(draft.payer_phone.trim())) {
      setRequestWorkflowNotice("Vérifiez la référence du transfert, le nom du payeur et son numéro au format international.");
      return;
    }
    setSubmittingRequestPaymentId(request.id);
    setRequestWorkflowNotice("");
    try {
      const result = await fetchPublic(
        `/assistant/public/${encodeURIComponent(slug)}/conversations/${encodeURIComponent(visitor.conversation_id)}/requests/${encodeURIComponent(request.id)}/payment`,
        {
          method: "POST",
          headers: { "x-oria-visitor-token": visitor.visitor_token },
          body: JSON.stringify({ ...draft, payment_reference: draft.payment_reference.trim(), payer_name: draft.payer_name.trim(), payer_phone: draft.payer_phone.trim() }),
        },
      );
      setRequestWorkflowNotice(String(result.message || "Déclaration enregistrée. Le propriétaire doit vérifier le transfert réel."));
      await loadVisitorRequestWorkflows(visitor);
    } catch (err) {
      setRequestWorkflowNotice(err instanceof PublicApiError ? err.message : "Impossible d'enregistrer la déclaration de paiement.");
    } finally {
      setSubmittingRequestPaymentId(null);
    }
  };

  const cancelVisitorRequest = async (request: PublicRequestWorkflow) => {
    if (!visitor) return;
    setRequestWorkflowNotice("");
    try {
      const result = await fetchPublic(
        `/assistant/public/${encodeURIComponent(slug)}/conversations/${encodeURIComponent(visitor.conversation_id)}/requests/${encodeURIComponent(request.id)}/cancel`,
        { method: "POST", headers: { "x-oria-visitor-token": visitor.visitor_token }, body: JSON.stringify({}) },
      );
      setRequestWorkflowNotice(String(result.message || "Demande annulée."));
      await loadVisitorRequestWorkflows(visitor);
    } catch (err) {
      setRequestWorkflowNotice(err instanceof PublicApiError ? err.message : "Impossible d'annuler cette demande.");
    }
  };

  const submitAssistantTicketPayment = async (order: AssistantTicketOrder) => {
    const payerName = (paymentPayerNameDrafts[order.order_id] ?? order.payer_name ?? order.buyer_name ?? "").trim();
    const payerPhone = (paymentPayerPhoneDrafts[order.order_id] ?? order.payer_phone ?? order.buyer_phone ?? "").trim();
    if (!visitor || payerName.length < 2 || !/^\+[1-9][0-9]{7,14}$/.test(payerPhone) || submittingPaymentOrderId) return;
    setSubmittingPaymentOrderId(order.order_id);
    setTicketingError("");
    setTicketingNotice("");
    try {
      await fetchPublic(
        `/assistant/public/${encodeURIComponent(slug)}/conversations/${encodeURIComponent(visitor.conversation_id)}/ticket-orders/${encodeURIComponent(order.order_id)}/payment`,
        {
          method: "POST",
          headers: { "x-oria-visitor-token": visitor.visitor_token },
          body: JSON.stringify({ payer_name: payerName, payer_phone: payerPhone }),
        },
      );
      setPaymentPayerNameDrafts(current => ({ ...current, [order.order_id]: "" }));
      setPaymentPayerPhoneDrafts(current => ({ ...current, [order.order_id]: "" }));
      setTicketingNotice("Nom et numéro du compte payeur transmis. Le marchand vérifiera le transfert Airtel Money ou Moov Money avant de valider les billets.");
      await loadTicketingData(visitor);
    } catch (err) {
      setTicketingError(err instanceof PublicApiError ? err.message : "Les coordonnées du compte payeur n'ont pas pu être transmises. Réessayez.");
    } finally {
      setSubmittingPaymentOrderId(null);
    }
  };

  const enableVisitorPush = async () => {
    if (!assistant?.visitor_push_public_key || !visitor || visitorPushBusy) return;
    setVisitorPushBusy(true);
    setVisitorPushNotice("");
    try {
      if (!("Notification" in window) || !("serviceWorker" in navigator)) {
        throw new Error("Les notifications navigateur ne sont pas prises en charge sur cet appareil.");
      }
      const permission = await Notification.requestPermission();
      if (permission !== "granted") throw new Error("Autorisez les notifications dans votre navigateur pour recevoir les réponses de l'entreprise.");
      const registration = await navigator.serviceWorker.register("/oria-assistant-push-sw.js");
      const ready = await navigator.serviceWorker.ready;
      const existing = await ready.pushManager.getSubscription();
      const subscription = existing || await registration.pushManager.subscribe({
        userVisibleOnly: true,
        applicationServerKey: decodeVapidPublicKey(assistant.visitor_push_public_key),
      });
      const json = subscription.toJSON();
      const endpoint = subscription.endpoint;
      const p256dh = json.keys?.p256dh || "";
      const auth = json.keys?.auth || "";
      if (!endpoint || !p256dh || !auth) throw new Error("Le navigateur n'a pas fourni une inscription Push complète.");
      await fetchPublic(
        `/assistant/public/${encodeURIComponent(slug)}/conversations/${encodeURIComponent(visitor.conversation_id)}/push-subscriptions`,
        {
          method: "POST",
          headers: { "x-oria-visitor-token": visitor.visitor_token },
          body: JSON.stringify({ endpoint, keys: { p256dh, auth } }),
        },
      );
      setVisitorPushEnabled(true);
      setVisitorPushNotice("Notifications activées : vous serez averti lorsqu'un membre de l'entreprise vous répondra ou qu'un document sera prêt.");
    } catch (err) {
      setVisitorPushNotice(err instanceof Error ? err.message : "Impossible d'activer les notifications.");
    } finally {
      setVisitorPushBusy(false);
    }
  };

  const createIdentityRecoveryCode = async () => {
    if (!visitor || !assistant?.ticketing_enabled || identityRecoveryBusy) return;
    setIdentityRecoveryBusy(true);
    setIdentityRecoveryError("");
    setIdentityRecoveryNotice("");
    setIdentityRecoveryBundle("");
    setIdentityRecoveryCopied(false);
    try {
      const payload = await fetchPublic(
        `/assistant/public/${encodeURIComponent(slug)}/conversations/${encodeURIComponent(visitor.conversation_id)}/identity/recovery/start`,
        {
          method: "POST",
          headers: { "x-oria-visitor-token": visitor.visitor_token },
        },
      );
      const challengeId = String(payload.challenge_id || "");
      const recoveryCode = String(payload.recovery_code || "");
      if (!challengeId || !recoveryCode) throw new Error("Le code de récupération n'a pas pu être créé.");
      setIdentityRecoveryBundle(`${challengeId}.${recoveryCode}`);
      setIdentityRecoveryExpiresAt(String(payload.expires_at || ""));
      setIdentityRecoveryMode("created");
      setIdentityRecoveryOpen(true);
      setIdentityRecoveryCodeVisible(true);
      setIdentityRecoveryNotice("Code créé. Copiez-le pour le saisir sur votre nouvel appareil.");
    } catch (err) {
      setIdentityRecoveryError(err instanceof PublicApiError ? err.message : err instanceof Error ? err.message : "Impossible de créer le code de récupération.");
    } finally {
      setIdentityRecoveryBusy(false);
    }
  };

  const copyIdentityRecoveryCode = async () => {
    if (!identityRecoveryBundle) return;
    try {
      await navigator.clipboard.writeText(identityRecoveryBundle);
      setIdentityRecoveryCopied(true);
      setIdentityRecoveryNotice("Code copié. Conservez-le dans un endroit privé.");
    } catch {
      setIdentityRecoveryError("La copie automatique est indisponible. Sélectionnez et copiez le code manuellement.");
    }
  };

  const completeIdentityRecovery = async (session: VisitorSession) => {
    const conversations = await listVisitorConversations(session.visitor_token);
    const previousConversation = conversations.find(item => item.conversation_id !== session.conversation_id);
    const restoredSession = previousConversation
      ? { ...session, conversation_id: previousConversation.conversation_id }
      : session;
    await loadMessages(restoredSession);
    setVisitor(restoredSession);
    persistVisitorIdentity(restoredSession.visitor_token, restoredSession.conversation_id, conversations);
    setIdentityRecoveryMode("idle");
    setIdentityRecoveryOpen(false);
    setIdentityRecoveryCodeVisible(false);
    setIdentityRecoveryInput("");
    setIdentityRecoveryEmailCode("");
    setIdentityRecoveryEmailChallengeId("");
    setIdentityRecoveryNotice(
      previousConversation
        ? "Votre fiche et vos anciennes conversations ont été retrouvées. La discussion précédente la plus récente est rouverte."
        : "Votre fiche client a été retrouvée. ORIA pourra désormais utiliser votre contexte commercial précédent dans cette boutique.",
    );
  };

  const verifyIdentityRecoveryCode = async () => {
    if (!visitor || identityRecoveryBusy) return;
    const [challengeId = "", recoveryCode = ""] = identityRecoveryInput.trim().split(".");
    if (!challengeId || !recoveryCode || identityRecoveryInput.trim().split(".").length !== 2) {
      setIdentityRecoveryError("Collez le code complet au format affiché sur votre appareil déjà reconnu.");
      return;
    }
    setIdentityRecoveryBusy(true);
    setIdentityRecoveryError("");
    setIdentityRecoveryNotice("");
    try {
      await fetchPublic(
        `/assistant/public/${encodeURIComponent(slug)}/conversations/${encodeURIComponent(visitor.conversation_id)}/identity/recovery/verify`,
        {
          method: "POST",
          headers: { "x-oria-visitor-token": visitor.visitor_token },
          body: JSON.stringify({ challenge_id: challengeId, recovery_code: recoveryCode }),
        },
      );
      await completeIdentityRecovery(visitor);
    } catch (err) {
      setIdentityRecoveryError(err instanceof PublicApiError ? err.message : err instanceof Error ? err.message : "Impossible de vérifier ce code.");
    } finally {
      setIdentityRecoveryBusy(false);
    }
  };

  const startEmailIdentityRecovery = async () => {
    if (!visitor || identityRecoveryBusy) return;
    const email = identityRecoveryEmailInput.trim().toLowerCase();
    if (!email) {
      setIdentityRecoveryError("Saisissez l'adresse e-mail utilisée lors de vos précédentes discussions.");
      return;
    }
    setIdentityRecoveryBusy(true);
    setIdentityRecoveryError("");
    setIdentityRecoveryNotice("");
    setIdentityRecoveryEmailChallengeId("");
    setIdentityRecoveryEmailCode("");
    try {
      const payload = await fetchPublic(
        `/assistant/public/${encodeURIComponent(slug)}/conversations/${encodeURIComponent(visitor.conversation_id)}/identity/recovery/email/start`,
        {
          method: "POST",
          headers: { "x-oria-visitor-token": visitor.visitor_token },
          body: JSON.stringify({ email }),
        },
      );
      const challengeId = String(payload.challenge_id || "");
      if (!challengeId) throw new Error("La demande de récupération n'a pas pu être initialisée.");
      setIdentityRecoveryEmailChallengeId(challengeId);
      setIdentityRecoveryEmailInput(email);
      setIdentityRecoveryNotice(String(payload.message || "Si cette adresse correspond à une fiche client, un code vient d'être envoyé."));
    } catch (err) {
      setIdentityRecoveryError(err instanceof PublicApiError ? err.message : err instanceof Error ? err.message : "Impossible d'envoyer le code de vérification.");
    } finally {
      setIdentityRecoveryBusy(false);
    }
  };

  const verifyEmailIdentityRecovery = async () => {
    if (!visitor || identityRecoveryBusy || !identityRecoveryEmailChallengeId) return;
    const code = identityRecoveryEmailCode.trim();
    if (!/^\\d{8}$/.test(code)) {
      setIdentityRecoveryError("Saisissez le code à 8 chiffres reçu par e-mail.");
      return;
    }
    setIdentityRecoveryBusy(true);
    setIdentityRecoveryError("");
    setIdentityRecoveryNotice("");
    try {
      await fetchPublic(
        `/assistant/public/${encodeURIComponent(slug)}/conversations/${encodeURIComponent(visitor.conversation_id)}/identity/recovery/email/verify`,
        {
          method: "POST",
          headers: { "x-oria-visitor-token": visitor.visitor_token },
          body: JSON.stringify({ challenge_id: identityRecoveryEmailChallengeId, code }),
        },
      );
      await completeIdentityRecovery(visitor);
    } catch (err) {
      setIdentityRecoveryError(err instanceof PublicApiError ? err.message : err instanceof Error ? err.message : "Impossible de vérifier ce code.");
    } finally {
      setIdentityRecoveryBusy(false);
    }
  };

  const sendMessage = async (rawText: string) => {
    const text = rawText.trim();
    if (!text || !visitor || sending) return;
    setSending(true);
    setError("");
    const requestId = pendingRequestRef.current?.message === text
      ? pendingRequestRef.current.requestId
      : crypto.randomUUID();
    const optimisticId = `optimistic-${requestId}`;
    pendingRequestRef.current = { message: text, requestId };
    setMessages((current) => [...current, { id: optimisticId, role: "user", content: text }]);
    setDraft("");
    if (inputRef.current) inputRef.current.style.height = "auto";
    try {
      const payload = await fetchPublic(
        `/assistant/public/${encodeURIComponent(slug)}/conversations/${encodeURIComponent(visitor.conversation_id)}/messages`,
        {
          method: "POST",
          headers: { "x-oria-visitor-token": visitor.visitor_token },
          body: JSON.stringify({ request_id: requestId, message: text }),
        },
      );
      pendingRequestRef.current = null;
      setMessages((current) => current.map((item) => item.id === optimisticId
        ? { ...item, id: `user-${crypto.randomUUID()}`, sender_type: "visitor" }
        : item));
      setPendingRequest(payload.request_confirmation && typeof payload.request_confirmation === "object"
        ? payload.request_confirmation as PendingRequest : null);
      if (payload.human_takeover_active === true || payload.owner_reply_pending === true) {
        setHumanTakeoverActive(true);
        await loadMessages(visitor);
      } else {
        setMessages((current) => [
          ...current,
          { id: `answer-${crypto.randomUUID()}`, role: "assistant", sender_type: "assistant", content: String(payload.message || "") },
        ]);
      }
    } catch (err) {
      setMessages((current) => current.filter((item) => item.id !== optimisticId));
      setDraft(text);
      if (err instanceof PublicApiError && err.status > 0 && err.status < 500 && err.status !== 409) {
        pendingRequestRef.current = null;
      }
      setError(userFacingError(err));
    } finally {
      setSending(false);
      window.setTimeout(() => inputRef.current?.focus(), 0);
    }
  };

  const submit = (event: FormEvent) => {
    event.preventDefault();
    void sendMessage(draft);
  };

  const copyMessage = async (message: Message) => {
    try {
      await navigator.clipboard.writeText(message.content);
      setCopiedMessageId(message.id);
      window.setTimeout(() => {
        setCopiedMessageId((current) => current === message.id ? null : current);
      }, 1800);
    } catch {
      setError("La copie du message n'a pas pu être effectuée. Vérifiez les autorisations de votre navigateur.");
    }
  };

  const openDocument = async (attachment: PublicAttachment, download = false) => {
    if (!visitor) return;
    const openedWindow = download ? null : window.open("about:blank", "_blank");
    try {
      const response = await fetch(
        `${API_URL}/assistant/public/${encodeURIComponent(slug)}/conversations/${encodeURIComponent(visitor.conversation_id)}/documents/${encodeURIComponent(attachment.id)}?download=${download ? "true" : "false"}`,
        { headers: { "x-oria-visitor-token": visitor.visitor_token }, cache: "no-store" },
      );
      if (!response.ok) {
        const payload = await response.json().catch(() => ({}));
        throw new PublicApiError(typeof payload.detail === "string" ? payload.detail : "Le document ne peut pas être ouvert.", response.status);
      }
      const blob = await response.blob();
      const url = URL.createObjectURL(blob);
      if (download) {
        const anchor = document.createElement("a");
        anchor.href = url;
        anchor.download = attachment.file_name || "document.pdf";
        document.body.appendChild(anchor);
        anchor.click();
        anchor.remove();
      } else if (openedWindow) {
        openedWindow.location.replace(url);
      } else {
        const anchor = document.createElement("a");
        anchor.href = url;
        anchor.target = "_blank";
        anchor.rel = "noopener noreferrer";
        anchor.click();
      }
      window.setTimeout(() => URL.revokeObjectURL(url), 60_000);
    } catch (err) {
      openedWindow?.close();
      setError(userFacingError(err));
    }
  };

  const confirmPendingRequest = async () => {
    if (!pendingRequest || !visitor || confirmingRequest) return;
    setConfirmingRequest(true);
    setError("");
    try {
      const payload = await fetchPublic(
        `/assistant/public/${encodeURIComponent(slug)}/conversations/${encodeURIComponent(visitor.conversation_id)}/requests/confirm`,
        {
          method: "POST",
          headers: { "x-oria-visitor-token": visitor.visitor_token },
          body: JSON.stringify({ draft_id: pendingRequest.draft_id }),
        },
      );
      setMessages((current) => [...current, {
        id: `request-confirmed-${crypto.randomUUID()}`,
        role: "assistant",
        content: String(payload.message || "Votre demande est enregistrée dans l'espace professionnel de l'entreprise."),
      }]);
      setPendingRequest(null);
      // Re-read the server transcript after the durable confirmation.
      try { await loadMessages(visitor); } catch { /* la demande est déjà confirmée côté serveur */ }
    } catch (err) {
      try { await loadMessages(visitor); } catch { /* la session reste récupérable au prochain chargement */ }
      setError(userFacingError(err));
    } finally {
      setConfirmingRequest(false);
    }
  };

  const cancelPendingRequest = async () => {
    if (!pendingRequest || !visitor || confirmingRequest) return;
    setConfirmingRequest(true);
    setError("");
    try {
      const payload = await fetchPublic(
        `/assistant/public/${encodeURIComponent(slug)}/conversations/${encodeURIComponent(visitor.conversation_id)}/requests/cancel`,
        {
          method: "POST",
          headers: { "x-oria-visitor-token": visitor.visitor_token },
          body: JSON.stringify({ draft_id: pendingRequest.draft_id }),
        },
      );
      setPendingRequest(null);
      setMessages((current) => [...current, {
        id: `request-cancelled-${crypto.randomUUID()}`,
        role: "assistant",
        content: String(payload.message || "D'accord, aucune information n'a été transmise à l'entreprise. Nous pouvons continuer la discussion."),
      }]);
    } catch (err) {
      try { await loadMessages(visitor); } catch { /* la session reste récupérable au prochain chargement */ }
      setError(userFacingError(err));
    } finally {
      setConfirmingRequest(false);
    }
  };

  const restartConversation = async () => {
    if (restarting || sending) return;
    setRestarting(true);
    setError("");
    try {
      const session = await createVisitorSession(visitor?.visitor_token);
      const list = [
        { conversation_id: session.conversation_id, created_at: new Date().toISOString() },
        ...conversationList.filter(item => item.conversation_id !== session.conversation_id),
      ];
      persistVisitorIdentity(session.visitor_token, session.conversation_id, list);
      pendingRequestRef.current = null;
      setVisitor(session);
      setMessages([]);
      setPendingRequest(null);
      setDraft("");
      if (inputRef.current) inputRef.current.style.height = "auto";
    } catch (err) {
      setError(userFacingError(err));
    } finally {
      setRestarting(false);
    }
  };

  const switchConversation = async (conversationId: string) => {
    if (!visitor || !conversationId || visitor.conversation_id === conversationId || sending) return;
    setLoading(true);
    setError("");
    const nextSession = { conversation_id: conversationId, visitor_token: visitor.visitor_token };
    try {
      await loadMessages(nextSession);
      setVisitor(nextSession);
      persistVisitorIdentity(visitor.visitor_token, conversationId, conversationList);
      pendingRequestRef.current = null;
      setDraft("");
      if (inputRef.current) inputRef.current.style.height = "auto";
    } catch (err) {
      setError(userFacingError(err));
    } finally {
      setLoading(false);
    }
  };

  const name = assistant?.name || "Assistant ORIA";
  const description = assistant?.description || "Assistant officiel · Renseignements et accompagnement";
  const initials = initialsFromName(name);
  const suggestions = suggestionsFor(name, description);
  const ActivityIcon = /(location|voiture|véhicule|automobile|transport)/i.test(`${name} ${description}`)
    ? CarFront
    : /(hôtel|hotel|hébergement|chambre)/i.test(`${name} ${description}`)
      ? Hotel
      : /(boutique|vente|commerce|produit)/i.test(`${name} ${description}`)
        ? Store
        : Building2;

  return (
    <main className="oria-public-page">
      <style jsx global>{`
        :root { color-scheme: light; }
        html, body { height: 100%; min-height: 100%; }
        body { margin: 0; background: #f7f7f6; color: #171717; -webkit-font-smoothing: antialiased; }
        button, textarea { font: inherit; }
        button { -webkit-tap-highlight-color: transparent; }
        .oria-public-page { width: 100%; height: 100dvh; min-height: 100svh; overflow: hidden; background: #fff; color: #171717; font-family: Inter, ui-sans-serif, system-ui, -apple-system, BlinkMacSystemFont, "Segoe UI", sans-serif; }
        .oria-app-shell { width: 100%; height: 100dvh; min-height: 100svh; display: flex; align-items: stretch; justify-content: stretch; padding: 0; overflow: hidden; }
        .oria-chat-card { width: 100%; height: 100dvh; min-height: 100svh; display: flex; flex-direction: column; overflow: hidden; background: #fff; border: 0; border-radius: 0; box-shadow: none; }
        .oria-business-header { position: relative; z-index: 2; display: flex; align-items: center; justify-content: space-between; gap: 16px; padding: 20px clamp(20px, 4vw, 64px); border-bottom: 1px solid #e9e9e7; background: rgba(255,255,255,.98); flex-shrink: 0; }
        .oria-business-banner { position: relative; display: flex; align-items: flex-end; flex-shrink: 0; width: 100%; height: clamp(112px, 20vh, 190px); overflow: hidden; background-color: #242424; background-position: center; background-size: cover; }
        .oria-business-banner::before { position: absolute; inset: 0; content: ""; background: linear-gradient(90deg, rgba(0,0,0,.56), rgba(0,0,0,.08) 78%), linear-gradient(0deg, rgba(0,0,0,.24), transparent 65%); }
        .oria-business-banner-copy { position: relative; z-index: 1; max-width: 100%; padding: 18px clamp(20px, 5vw, 72px); color: #fff; font-size: clamp(18px, 3vw, 28px); font-weight: 760; letter-spacing: -.035em; text-shadow: 0 1px 12px rgba(0,0,0,.25); overflow-wrap: anywhere; }
        @media (max-width: 640px) { .oria-business-banner { height: 116px; } .oria-business-banner-copy { padding: 14px 20px; } }
        .oria-business-identity { display: flex; align-items: center; gap: 14px; min-width: 0; }
        .oria-avatar { flex: 0 0 48px; width: 48px; height: 48px; display: grid; place-items: center; border-radius: 16px; background: #171717; color: #fff; font-size: 14px; font-weight: 750; letter-spacing: -.04em; }
        .oria-identity-copy { min-width: 0; }
        .oria-eyebrow { margin: 0 0 3px; color: #858585; font-size: 10px; font-weight: 750; letter-spacing: .15em; text-transform: uppercase; }
        .oria-business-name { margin: 0; font-size: 16px; font-weight: 720; letter-spacing: -.035em; line-height: 1.25; overflow-wrap: anywhere; }
        .oria-business-description { margin: 4px 0 0; color: #777; font-size: 12px; line-height: 1.45; display: -webkit-box; -webkit-line-clamp: 1; -webkit-box-orient: vertical; overflow: hidden; }
        .oria-header-actions { position: relative; display: flex; align-items: center; gap: 9px; flex-shrink: 0; }
        .oria-header-tool-button { display: inline-flex; align-items: center; justify-content: center; gap: 6px; min-height: 34px; padding: 7px 10px; border: 1px solid #e9e9e7; border-radius: 999px; background: #fff; color: #444; font-size: 11px; font-weight: 650; white-space: nowrap; cursor: pointer; transition: background .18s, border-color .18s; }
        .oria-header-tool-button:hover { background: #f5f5f4; border-color: #d4d4d0; }
        .oria-header-tool-button:disabled { cursor: wait; opacity: .55; }
        .oria-header-tool-panel { position: absolute; top: calc(100% + 11px); right: 0; z-index: 30; width: min(440px, calc(100vw - 24px)); max-height: min(72dvh, 620px); overflow-y: auto; padding: 15px; border: 1px solid #e5e5e3; border-radius: 16px; background: #fff; color: #222; box-shadow: 0 18px 48px rgba(0,0,0,.16); }
        .oria-header-tool-panel button { cursor: pointer; }
        .oria-header-tool-panel button:disabled { cursor: wait; opacity: .5; }
        .oria-header-push-feedback { position: absolute; top: calc(100% + 11px); right: 0; z-index: 31; width: min(340px, calc(100vw - 24px)); padding: 10px 12px; border: 1px solid #ead7d7; border-radius: 12px; background: #fffafa; color: #7b3535; box-shadow: 0 12px 30px rgba(0,0,0,.1); font-size: 11px; line-height: 1.5; }
        .oria-header-shop-link { display: inline-flex; align-items: center; justify-content: center; gap: 6px; min-height: 34px; padding: 7px 10px; border: 1px solid #e9e9e7; border-radius: 999px; background: #fff; color: #444; font-size: 11px; font-weight: 650; white-space: nowrap; transition: background .18s, border-color .18s; }
        .oria-header-shop-link:hover { background: #f5f5f4; border-color: #d4d4d0; }
        .oria-status { display: inline-flex; align-items: center; gap: 7px; padding: 8px 11px; border: 1px solid #e9e9e7; border-radius: 999px; color: #555; font-size: 11px; white-space: nowrap; }
        .oria-status-dot { width: 7px; height: 7px; border-radius: 50%; background: #242424; box-shadow: 0 0 0 3px #ededeb; }
        .oria-icon-button { width: 36px; height: 36px; display: grid; place-items: center; border: 1px solid #e9e9e7; border-radius: 50%; background: #fff; color: #555; cursor: pointer; transition: background .18s, transform .18s; }
        .oria-icon-button:hover { background: #f5f5f4; transform: translateY(-1px); }
        .oria-icon-button:disabled { cursor: wait; opacity: .45; }
        .oria-conversation { flex: 1; min-height: 0; display: flex; flex-direction: column; overflow-y: auto; overscroll-behavior: contain; padding: clamp(28px, 5vh, 52px) clamp(20px, 5vw, 80px) 28px; scroll-behavior: smooth; }
        .oria-welcome-block { width: 100%; max-width: 760px; margin: 12px auto 32px; text-align: center; }
        .oria-welcome-mark { width: 42px; height: 42px; margin: 0 auto 16px; display: grid; place-items: center; border: 1px solid #e9e9e7; border-radius: 14px; background: #fff; }
        .oria-welcome-block h1 { margin: 0; font-size: clamp(22px, 4vw, 29px); font-weight: 720; letter-spacing: -.055em; }
        .oria-welcome-block p { margin: 10px auto 0; max-width: 470px; color: #777; font-size: 13px; line-height: 1.65; }
        .oria-welcome-note { display: inline-flex; align-items: center; gap: 7px; margin-top: 15px; color: #777; font-size: 11px; }
        .oria-suggestions { width: 100%; max-width: 1100px; display: flex; flex-wrap: wrap; justify-content: center; gap: 9px; margin: 0 auto 34px; }
        .oria-suggestion { min-height: 36px; padding: 8px 13px; border: 1px solid #e8e8e6; border-radius: 999px; background: white; color: #4c4c4c; font-size: 11px; cursor: pointer; transition: all .18s; }
        .oria-suggestion:hover { border-color: #bdbdb9; background: #f8f8f7; color: #111; }
        .oria-messages { width: 100%; max-width: 1040px; margin: 0 auto; display: flex; flex-direction: column; gap: 18px; }
        .oria-message-row { display: flex; align-items: flex-end; gap: 9px; animation: oria-appear .22s ease-out; }
        .oria-message-row.user { justify-content: flex-end; }
        .oria-mini-avatar { flex: 0 0 27px; width: 27px; height: 27px; display: grid; place-items: center; border-radius: 9px; background: #171717; color: white; font-size: 9px; font-weight: 750; }
        .oria-message-content { max-width: min(84%, 760px); min-width: 0; }
        .oria-message-meta { margin: 0 0 5px 2px; color: #888; font-size: 10px; }
        .oria-bubble { padding: 12px 15px; border-radius: 16px 16px 16px 5px; background: #f4f4f2; color: #292929; font-size: 13px; line-height: 1.65; white-space: pre-wrap; overflow-wrap: anywhere; }
        .oria-bubble-markdown { white-space: normal; overflow-wrap: anywhere; }
        .oria-bubble-markdown > div { min-width: 0; max-width: 100%; }
        .oria-bubble-markdown pre { max-width: 100%; overflow-x: auto; }
        .oria-bubble-markdown table { max-width: 100%; }
        .oria-bubble-markdown a { overflow-wrap: anywhere; }
        .oria-message-row.user .oria-bubble { border-radius: 16px 16px 5px 16px; background: #171717; color: #fff; }
        .oria-message-row.user .oria-message-meta { text-align: right; margin-right: 2px; }
        .oria-typing { display: inline-flex; align-items: center; gap: 4px; min-width: 46px; padding: 15px; }
        .oria-typing span { width: 5px; height: 5px; background: #777; border-radius: 50%; animation: oria-pulse 1s infinite ease-in-out; }
        .oria-typing span:nth-child(2) { animation-delay: .15s; }
        .oria-typing span:nth-child(3) { animation-delay: .3s; }
        .oria-composer-wrap { flex-shrink: 0; padding: 15px clamp(20px, 5vw, 80px) 14px; border-top: 1px solid #e9e9e7; background: #fff; }
        .oria-composer { width: 100%; max-width: 1100px; margin: 0 auto; display: flex; align-items: flex-end; gap: 10px; padding: 8px 9px 8px 16px; border: 1px solid #dededb; border-radius: 17px; background: #fff; box-shadow: 0 3px 12px rgba(0,0,0,.025); transition: border-color .18s, box-shadow .18s; }
        .oria-composer:focus-within { border-color: #999; box-shadow: 0 0 0 3px rgba(0,0,0,.045); }
        .oria-composer textarea { flex: 1; min-width: 0; max-height: 130px; min-height: 27px; resize: none; border: 0; outline: 0; padding: 5px 0; color: #222; background: transparent; font-size: 16px; line-height: 1.45; }
        .oria-composer textarea::placeholder { color: #a0a09d; }
        .oria-send-button { flex: 0 0 38px; width: 38px; height: 38px; display: grid; place-items: center; border: 0; border-radius: 12px; background: #171717; color: white; cursor: pointer; transition: background .18s, transform .18s; }
        .oria-send-button:hover { background: #393939; transform: translateY(-1px); }
        .oria-send-button:disabled { cursor: not-allowed; opacity: .35; transform: none; }
        .oria-composer-hint { width: 100%; max-width: 1100px; margin: 9px auto 0; display: flex; align-items: center; justify-content: space-between; gap: 10px; color: #999; font-size: 10px; }
        .oria-privacy { display: inline-flex; align-items: center; gap: 5px; white-space: nowrap; }
        .oria-error { width: calc(100% - 40px); max-width: 1100px; margin: 0 auto 12px; padding: 11px 14px; border: 1px solid #e7d8d8; border-radius: 12px; background: #fff8f8; color: #7b3535; font-size: 12px; line-height: 1.5; flex-shrink: 0; }
        .oria-footer { width: 100%; max-width: 1100px; margin: 0 auto; padding: 12px 20px max(14px, env(safe-area-inset-bottom)); text-align: center; color: #92928f; font-size: 10px; letter-spacing: .01em; flex-shrink: 0; }
        .oria-footer strong { color: #555; font-weight: 700; }
        .oria-footer a { color: inherit; text-decoration: none; }
        .oria-footer a:hover { color: #222; text-decoration: underline; }
        .oria-loading { flex: 1; min-height: 0; display: grid; place-items: center; gap: 10px; color: #777; font-size: 13px; }
        @keyframes oria-appear { from { opacity: 0; transform: translateY(5px); } to { opacity: 1; transform: translateY(0); } }
        @keyframes oria-pulse { 0%, 60%, 100% { transform: translateY(0); opacity: .45; } 30% { transform: translateY(-4px); opacity: 1; } }
        @media (max-width: 640px) {
          .oria-app-shell { width: 100%; height: 100dvh; min-height: 100svh; padding: 0; }
          .oria-chat-card { width: 100%; height: 100dvh; min-height: 100svh; border: 0; border-radius: 0; box-shadow: none; }
          .oria-business-header { flex-wrap: wrap; padding: 15px 16px; padding-top: max(15px, env(safe-area-inset-top)); gap: 8px; }
          .oria-header-actions { flex: 1 1 100%; width: 100%; max-width: 100%; flex-wrap: wrap; justify-content: flex-end; gap: 5px; }
          .oria-header-tool-button { width: 30px; min-width: 30px; min-height: 30px; height: 30px; padding: 0; }
          .oria-header-tool-button span { display: none; }
          .oria-header-tool-panel { right: 0; max-height: calc(100dvh - 110px); }
          .oria-avatar { width: 42px; height: 42px; flex-basis: 42px; border-radius: 14px; }
          .oria-business-name { font-size: 14px; }
          .oria-business-description { max-width: 190px; font-size: 11px; }
          .oria-status { padding: 7px 9px; font-size: 10px; }
          .oria-status-label { display: none; }
          .oria-business-identity { flex: 1; min-width: 0; }
          .oria-header-actions { gap: 4px; }
          .oria-header-shop-link { width: 30px; min-width: 30px; min-height: 30px; padding: 0; }
          .oria-header-shop-link span { display: none; }
          .oria-header-actions select { max-width: 78px !important; }
          .oria-status { gap: 0; padding: 7px; }
          .oria-icon-button { width: 30px; height: 30px; }
          .oria-conversation { min-height: 0; padding: 24px 16px 18px; }
          .oria-welcome-block { margin-top: 8px; margin-bottom: 24px; }
          .oria-welcome-block h1 { font-size: 25px; }
          .oria-welcome-block p { font-size: 12px; }
          .oria-suggestions { gap: 7px; margin-bottom: 24px; }
          .oria-suggestion { min-height: 35px; padding: 8px 11px; font-size: 10px; }
          .oria-message-content { max-width: 90%; }
          .oria-bubble { padding: 11px 13px; font-size: 13px; }
          .oria-composer-wrap { padding: 11px 13px calc(10px + env(safe-area-inset-bottom)); }
          .oria-composer { border-radius: 16px; padding-left: 13px; }
          .oria-composer-hint { font-size: 9px; flex-wrap: wrap; }
          .oria-footer { padding: 10px 15px calc(13px + env(safe-area-inset-bottom)); }
        }
        @media (prefers-reduced-motion: reduce) {
          *, *::before, *::after { scroll-behavior: auto !important; animation-duration: .01ms !important; animation-iteration-count: 1 !important; transition-duration: .01ms !important; }
        }
      `}</style>

      <div className="oria-app-shell">
        <main className="oria-chat-card" aria-label={`Conversation avec ${name}`}>
          <header className="oria-business-header">
            <div className="oria-business-identity">
              <div className="oria-avatar" aria-hidden="true">{initials}</div>
              <div className="oria-identity-copy">
                <p className="oria-eyebrow">Assistant officiel</p>
                <h2 className="oria-business-name">{name}</h2>
                <p className="oria-business-description">{description}</p>
              </div>
            </div>
            {view === "chat" ? (
              <div className="oria-header-actions">
                {assistant?.catalog_enabled && (
                  <Link href={`/a/${encodeURIComponent(slug)}/catalogue`} className="oria-header-shop-link" aria-label="Voir le catalogue">
                    <Store size={14} /><span>Catalogue</span>
                  </Link>
                )}
                {assistant?.ticketing_enabled && (
                  <Link href={`/a/${encodeURIComponent(slug)}/billetterie`} className="oria-header-shop-link" aria-label="Acheter des billets">
                    <Ticket size={14} /><span>Billets</span>
                  </Link>
                )}
                {assistant?.ticketing_enabled && visitor && (
                  <>
                    <button
                      className="oria-header-tool-button"
                      type="button"
                      onClick={() => {
                        setIdentityRecoveryOpen(value => !value);
                        setIdentityRecoveryError("");
                        setIdentityRecoveryNotice("");
                      }}
                      aria-expanded={identityRecoveryOpen}
                      aria-label="Récupérer ma fiche sur un autre appareil"
                      title="Récupérer ma fiche"
                    >
                      <Smartphone size={14} /><span>Récupérer ma fiche</span>
                    </button>
                    {identityRecoveryOpen && (
                      <div className="oria-header-tool-panel" role="dialog" aria-label="Récupérer ma fiche">
                        <div className="mb-3 flex items-start justify-between gap-3">
                          <div>
                            <p className="text-sm font-semibold text-neutral-900">Récupérer ma fiche</p>
                            <p className="mt-1 text-[11px] leading-4 text-neutral-500">Retrouvez vos informations sur un autre appareil.</p>
                          </div>
                          <button type="button" onClick={() => setIdentityRecoveryOpen(false)} className="grid size-8 shrink-0 place-items-center rounded-full border border-neutral-200 text-neutral-500 hover:bg-neutral-50" aria-label="Fermer">
                            <X size={15} />
                          </button>
                        </div>
                        {identityRecoveryMode === "created" && identityRecoveryBundle ? (
                          <div className="rounded-xl border border-emerald-200 bg-emerald-50 p-3" role="status">
                            <p className="text-xs font-semibold text-emerald-900">Code créé · valable 15 minutes</p>
                            <p className="mt-1 text-[11px] leading-4 text-emerald-800">Utilisez-le sur votre nouvel appareil pour retrouver votre fiche.</p>
                            {identityRecoveryCodeVisible && (
                              <code className="mt-3 block break-all rounded-lg bg-white p-3 font-mono text-[11px] font-semibold text-neutral-900">{identityRecoveryBundle}</code>
                            )}
                            <div className="mt-3 flex flex-wrap gap-2">
                              <button type="button" onClick={() => void copyIdentityRecoveryCode()} className="rounded-lg border border-emerald-200 bg-white px-3 py-2 text-[11px] font-semibold text-emerald-900">
                                {identityRecoveryCopied ? "Code copié" : "Copier le code"}
                              </button>
                              <button type="button" onClick={() => setIdentityRecoveryCodeVisible(value => !value)} className="rounded-lg px-2 py-2 text-[11px] font-semibold text-emerald-900 underline">
                                {identityRecoveryCodeVisible ? "Masquer" : "Afficher"}
                              </button>
                              <button type="button" onClick={() => { setIdentityRecoveryBundle(""); setIdentityRecoveryMode("idle"); setIdentityRecoveryCodeVisible(false); setIdentityRecoveryCopied(false); setIdentityRecoveryNotice(""); setIdentityRecoveryOpen(false); }} className="rounded-lg px-2 py-2 text-[11px] font-semibold text-emerald-900">
                                Terminer
                              </button>
                            </div>
                          </div>
                        ) : (
                          <>
                            <div className="flex flex-wrap gap-2">
                              <button
                                type="button"
                                onClick={() => void createIdentityRecoveryCode()}
                                disabled={identityRecoveryBusy}
                                className="rounded-lg bg-neutral-950 px-3 py-2 text-[11px] font-semibold text-white disabled:opacity-50"
                              >
                                {identityRecoveryBusy && identityRecoveryMode !== "verify" && identityRecoveryMode !== "email" ? "Création…" : "Créer un code ici"}
                              </button>
                              <button
                                type="button"
                                onClick={() => {
                                  setIdentityRecoveryMode("verify");
                                  setIdentityRecoveryError("");
                                  setIdentityRecoveryNotice("");
                                }}
                                disabled={identityRecoveryBusy}
                                className="rounded-lg border border-neutral-300 bg-white px-3 py-2 text-[11px] font-semibold text-neutral-700 disabled:opacity-50"
                              >
                                J&apos;ai un code
                              </button>
                              <button
                                type="button"
                                onClick={() => {
                                  setIdentityRecoveryMode("email");
                                  setIdentityRecoveryError("");
                                  setIdentityRecoveryNotice("");
                                  setIdentityRecoveryEmailChallengeId("");
                                  setIdentityRecoveryEmailCode("");
                                }}
                                disabled={identityRecoveryBusy}
                                className="rounded-lg border border-neutral-300 bg-white px-3 py-2 text-[11px] font-semibold text-neutral-700 disabled:opacity-50"
                              >
                                J&apos;ai changé d&apos;appareil
                              </button>
                            </div>
                            {identityRecoveryMode === "verify" && (
                              <form onSubmit={event => { event.preventDefault(); void verifyIdentityRecoveryCode(); }} className="mt-3 flex flex-col gap-2 sm:flex-row">
                                <input
                                  value={identityRecoveryInput}
                                  onChange={event => setIdentityRecoveryInput(event.target.value)}
                                  maxLength={180}
                                  autoComplete="off"
                                  spellCheck={false}
                                  placeholder="Collez votre code complet"
                                  aria-label="Code complet de récupération"
                                  className="h-10 min-w-0 flex-1 rounded-lg border border-neutral-200 bg-white px-3 text-xs outline-none focus:border-neutral-500"
                                />
                                <button type="submit" disabled={identityRecoveryBusy || !identityRecoveryInput.trim()} className="inline-flex h-10 items-center justify-center gap-2 rounded-lg bg-neutral-950 px-4 text-[11px] font-semibold text-white disabled:opacity-50">
                                  {identityRecoveryBusy ? <LoaderCircle size={13} className="animate-spin" /> : null}
                                  Vérifier
                                </button>
                              </form>
                            )}
                            {identityRecoveryMode === "email" && (
                              <div className="mt-3 rounded-lg border border-neutral-200 bg-neutral-50 p-3">
                                {!identityRecoveryEmailChallengeId ? (
                                  <form onSubmit={event => { event.preventDefault(); void startEmailIdentityRecovery(); }} className="flex flex-col gap-2 sm:flex-row">
                                    <input
                                      type="email"
                                      value={identityRecoveryEmailInput}
                                      onChange={event => setIdentityRecoveryEmailInput(event.target.value)}
                                      maxLength={254}
                                      autoComplete="email"
                                      required
                                      placeholder="Adresse e-mail utilisée auparavant"
                                      aria-label="Adresse e-mail de récupération"
                                      className="h-10 min-w-0 flex-1 rounded-lg border border-neutral-200 bg-white px-3 text-xs outline-none focus:border-neutral-500"
                                    />
                                    <button type="submit" disabled={identityRecoveryBusy || !identityRecoveryEmailInput.trim()} className="inline-flex h-10 items-center justify-center gap-2 rounded-lg bg-neutral-950 px-4 text-[11px] font-semibold text-white disabled:opacity-50">
                                      {identityRecoveryBusy ? <LoaderCircle size={13} className="animate-spin" /> : null}
                                      Envoyer le code
                                    </button>
                                  </form>
                                ) : (
                                  <form onSubmit={event => { event.preventDefault(); void verifyEmailIdentityRecovery(); }} className="flex flex-col gap-2 sm:flex-row">
                                    <input
                                      inputMode="numeric"
                                      type="text"
                                      value={identityRecoveryEmailCode}
                                      onChange={event => setIdentityRecoveryEmailCode(event.target.value.replace(/[^0-9]/g, "").slice(0, 8))}
                                      maxLength={8}
                                      autoComplete="one-time-code"
                                      required
                                      placeholder="Code reçu par e-mail · 8 chiffres"
                                      aria-label="Code de récupération reçu par e-mail"
                                      className="h-10 min-w-0 flex-1 rounded-lg border border-neutral-200 bg-white px-3 font-mono text-xs tracking-[0.2em] outline-none focus:border-neutral-500"
                                    />
                                    <button type="submit" disabled={identityRecoveryBusy || identityRecoveryEmailCode.length !== 8} className="inline-flex h-10 items-center justify-center gap-2 rounded-lg bg-neutral-950 px-4 text-[11px] font-semibold text-white disabled:opacity-50">
                                      {identityRecoveryBusy ? <LoaderCircle size={13} className="animate-spin" /> : null}
                                      Vérifier
                                    </button>
                                    <button
                                      type="button"
                                      onClick={() => {
                                        setIdentityRecoveryEmailChallengeId("");
                                        setIdentityRecoveryEmailCode("");
                                        setIdentityRecoveryNotice("");
                                        setIdentityRecoveryError("");
                                      }}
                                      disabled={identityRecoveryBusy}
                                      className="h-10 rounded-lg border border-neutral-200 px-3 text-[11px] font-semibold text-neutral-700 disabled:opacity-50"
                                    >
                                      Changer d&apos;adresse
                                    </button>
                                  </form>
                                )}
                                <p className="mt-2 text-[10px] leading-4 text-neutral-500">Un code ne sera envoyé que si cette adresse figure déjà dans votre fiche client. Il expire après 10 minutes.</p>
                              </div>
                            )}
                            {identityRecoveryNotice && <p className="mt-3 text-[11px] leading-4 text-neutral-600" role="status">{identityRecoveryNotice}</p>}
                            {identityRecoveryError && <p className="mt-2 text-[11px] leading-4 text-red-700" role="alert">{identityRecoveryError}</p>}
                          </>
                        )}
                      </div>
                    )}
                  </>
                )}
                {assistant?.visitor_push_public_key && visitor && (
                  <button
                    className="oria-header-tool-button"
                    type="button"
                    onClick={() => void enableVisitorPush()}
                    disabled={visitorPushBusy || visitorPushEnabled}
                    aria-label={visitorPushEnabled ? "Notifications activées" : "Activer les notifications"}
                    title={visitorPushNotice || "Activer les notifications"}
                  >
                    {visitorPushBusy ? <LoaderCircle size={14} className="animate-spin" /> : visitorPushEnabled ? <Check size={14} /> : <Bell size={14} />}
                    <span>{visitorPushBusy ? "Activation…" : visitorPushEnabled ? "Notifications activées" : "Activer notifications"}</span>
                  </button>
                )}
                {assistant?.visitor_push_public_key && visitor && visitorPushNotice && !visitorPushEnabled && (
                  <div className="oria-header-push-feedback" role="status">{visitorPushNotice}</div>
                )}
                <div className="oria-status" aria-label="Assistant disponible">
                  <span className="oria-status-dot" />
                  <span className="oria-status-label">Assistant disponible</span>
                </div>
                <select
                  value={visitor?.conversation_id || ""}
                  onChange={event => void switchConversation(event.target.value)}
                  disabled={!visitor || restarting || sending}
                  aria-label="Choisir une conversation précédente"
                  title="Historique des conversations"
                  className="max-w-[138px] rounded-xl border border-neutral-200 bg-white px-2 py-2 text-[11px] text-neutral-700 outline-none sm:max-w-[190px] sm:px-3"
                >
                  {conversationList.map((item, index) => (
                    <option key={item.conversation_id} value={item.conversation_id}>
                      Discussion {conversationList.length - index} · {item.created_at ? new Date(item.created_at).toLocaleDateString("fr-GA") : "Historique"}
                    </option>
                  ))}
                </select>
                <button className="oria-icon-button" type="button" onClick={() => void restartConversation()} disabled={!visitor || restarting || sending} aria-label="Nouvelle conversation" title="Nouvelle conversation">
                  {restarting ? <LoaderCircle size={15} className="animate-spin" /> : <Plus size={15} />}
                </button>
              </div>
            ) : (
              <Link href={`/a/${encodeURIComponent(slug)}`} className="inline-flex items-center gap-2 rounded-xl border border-neutral-200 bg-white px-3 py-2 text-xs font-semibold text-neutral-800 transition hover:bg-neutral-50">
                <ArrowLeft size={14} /> Retour à l&apos;assistant
              </Link>
            )}
          </header>

          {assistant?.banner_url && (
            <div
              className="oria-business-banner"
              role="img"
              aria-label={`Bannière de ${name}`}
              style={{ backgroundImage: `url("${assistant.banner_url}")` }}
            >
              <div className="oria-business-banner-copy">{name}</div>
            </div>
          )}




          <section className="oria-conversation" ref={conversationRef} aria-live="polite">
            {loading ? (
              <div className="oria-loading"><LoaderCircle size={19} className="animate-spin" /> Chargement de l&apos;assistant…</div>
            ) : error && !assistant ? (
              <div className="oria-welcome-block">
                <div className="oria-welcome-mark"><MessageCircle size={19} /></div>
                <h1>Assistant indisponible</h1>
                <p>{error}</p>
              </div>
            ) : assistant ? (
              <>
                {view === "catalogue" && !assistant.catalog_enabled && (
                  <section className="mx-auto w-full max-w-5xl rounded-2xl border border-neutral-200 bg-white p-6 text-center">
                    <h1 className="text-base font-bold text-neutral-950">Catalogue indisponible</h1>
                    <p className="mt-2 text-xs leading-5 text-neutral-600">Cette activité ne publie pas de catalogue pour le moment.</p>
                  </section>
                )}
                {view === "billetterie" && !assistant.ticketing_enabled && (
                  <section className="mx-auto w-full max-w-5xl rounded-2xl border border-neutral-200 bg-white p-6 text-center">
                    <h1 className="text-base font-bold text-neutral-950">Billetterie indisponible</h1>
                    <p className="mt-2 text-xs leading-5 text-neutral-600">Aucune billetterie publique n&apos;est activée pour cette activité.</p>
                  </section>
                )}
                {view === "catalogue" && assistant.catalog_enabled && (
                  <section className="mx-auto mb-8 w-full max-w-5xl rounded-3xl border border-neutral-200 bg-white p-4 shadow-sm sm:p-6" aria-label="Catalogue de produits et services">
                    <div className="flex flex-wrap items-center justify-between gap-3">
                      <div className="flex items-center gap-3">
                        <span className="grid size-11 place-items-center rounded-2xl bg-neutral-950 text-white"><Store size={19} /></span>
                        <div><p className="text-[10px] font-bold uppercase tracking-[0.16em] text-neutral-500">Offres de l&apos;activité</p><h2 className="text-base font-bold tracking-tight text-neutral-950">Catalogue</h2><p className="mt-1 text-[10px] text-neutral-500">Informations publiées par le propriétaire de cette activité.</p></div>
                      </div>
                      <span className="rounded-full border border-neutral-200 px-3 py-1.5 text-[10px] font-semibold text-neutral-600">{catalogItems.length} offre{catalogItems.length > 1 ? "s" : ""}</span>
                    </div>
                    {catalogLoading ? <div className="flex items-center justify-center gap-2 py-8 text-xs text-neutral-500"><LoaderCircle size={15} className="animate-spin" /> Chargement du catalogue…</div>
                      : catalogError ? <p role="alert" className="mt-4 rounded-xl border border-red-200 bg-red-50 p-3 text-xs text-red-800">{catalogError}</p>
                      : catalogItems.length === 0 ? <p className="mt-4 rounded-xl bg-neutral-50 p-4 text-xs leading-5 text-neutral-600">Aucun produit ou service n&apos;est publié pour le moment. Vous pouvez poser une question à l&apos;Assistant.</p>
                      : <div className="mt-4 grid gap-3 sm:grid-cols-2">
                        {catalogItems.map(item => {
                          const cover = item.images?.find(image => image.is_cover)?.image_url || item.images?.[0]?.image_url;
                          const price = item.price_mode === "on_request" || item.price_amount === null
                            ? "Tarif sur demande"
                            : (item.price_mode === "from" ? "À partir de " : "") + new Intl.NumberFormat("fr-GA", { maximumFractionDigits: 0 }).format(Number(item.price_amount)) + " " + item.currency + (item.price_unit ? " / " + item.price_unit : "");
                          const availability = item.availability_status === "available" ? "Disponible"
                            : item.availability_status === "limited" ? "Stock limité"
                              : item.availability_status === "sold_out" ? "Épuisé"
                                : item.availability_status === "unavailable" ? "Temporairement indisponible" : "Sur réservation";
                          const requestMessage = "Je souhaite faire une demande concernant « " + item.name + " ». Aide-moi à préciser les informations nécessaires (quantité, dates ou options), puis soumets ma demande au propriétaire pour validation avant tout paiement.";
                          const contactMessage = "Je préfère être contacté par le propriétaire au sujet de « " + item.name + " ». Aide-moi à transmettre mes coordonnées et ma préférence de contact.";
                          return <article key={item.id} className="overflow-hidden rounded-2xl border border-neutral-200 bg-white">
                            {cover && <img src={cover} alt={item.images?.[0]?.alt_text || item.name} className="aspect-[16/9] w-full object-cover" />}
                            <div className="p-4">
                              <div className="flex flex-wrap items-start justify-between gap-2"><div><p className="text-[10px] font-semibold uppercase tracking-[0.12em] text-neutral-500">{item.item_type === "product" ? "Produit" : "Service"}{item.category ? " · " + item.category : ""}</p><h3 className="mt-1 text-sm font-bold text-neutral-950">{item.name}</h3></div><span className="rounded-full border border-neutral-200 px-2.5 py-1 text-[10px] font-semibold">{availability}</span></div>
                              {item.description && <p className="mt-2 whitespace-pre-wrap text-xs leading-5 text-neutral-600">{item.description}</p>}
                              <p className="mt-3 text-sm font-bold text-neutral-950">{price}</p>
                              {item.quantity_available !== null && <p className="mt-1 text-[10px] text-neutral-500">Quantité indiquée : {item.quantity_available}</p>}
                              {item.availability_note && <p className="mt-1 text-[10px] text-neutral-600">{item.availability_note}</p>}
                              {item.availability_from && <p className="mt-1 text-[10px] text-neutral-500">Disponible à partir du {new Date(item.availability_from).toLocaleString("fr-GA")}</p>}
                              {item.availability_until && <p className="mt-1 text-[10px] text-neutral-500">Jusqu&apos;au {new Date(item.availability_until).toLocaleString("fr-GA")}</p>}
                              {item.conditions && <p className="mt-2 rounded-lg bg-neutral-50 p-2 text-[10px] leading-4 text-neutral-600"><strong>Conditions :</strong> {item.conditions}</p>}
                              {item.attributes && Object.keys(item.attributes).length > 0 && <dl className="mt-2 grid grid-cols-2 gap-2">{Object.entries(item.attributes).map(([key, value]) => <div key={key}><dt className="text-[9px] text-neutral-500">{key}</dt><dd className="text-[11px] font-semibold text-neutral-800">{String(value)}</dd></div>)}</dl>}
                              <div className="mt-4 flex flex-wrap gap-2">
                                <Link href={`/a/${encodeURIComponent(slug)}?message=${encodeURIComponent(requestMessage)}`} className={`rounded-xl bg-neutral-950 px-3 py-2.5 text-[10px] font-semibold text-white ${["sold_out", "unavailable"].includes(item.availability_status) ? "pointer-events-none opacity-40" : "hover:bg-neutral-700"}`}>Faire une demande</Link>
                                <Link href={`/a/${encodeURIComponent(slug)}?message=${encodeURIComponent(contactMessage)}`} className="rounded-xl border border-neutral-300 px-3 py-2.5 text-[10px] font-semibold text-neutral-700 hover:bg-neutral-50">Être contacté</Link>
                              </div>
                            </div>
                          </article>;
                        })}
                      </div>}
                  </section>
                )}

                {view === "billetterie" && assistant.ticketing_enabled && (
                  <section className="mx-auto mb-8 w-full max-w-5xl rounded-3xl border border-neutral-200 bg-white p-4 shadow-sm sm:p-6" aria-label="Événements et billetterie">
                    <div className="flex flex-wrap items-center justify-between gap-3">
                      <div className="flex items-center gap-3">
                        <span className="grid size-11 place-items-center rounded-2xl bg-neutral-950 text-white"><Ticket size={19} /></span>
                        <div>
                          <p className="text-[10px] font-bold uppercase tracking-[0.16em] text-neutral-500">Boutique officielle</p>
                          <h2 className="text-base font-bold tracking-tight text-neutral-950">Événements & billets</h2>
                          {assistant.ticketing_notice && <p className="mt-1 max-w-xl text-[10px] leading-4 text-neutral-500">{assistant.ticketing_notice}</p>}
                        </div>
                      </div>
                      <span className="inline-flex items-center gap-1.5 rounded-full border border-neutral-200 px-3 py-1.5 text-[10px] font-semibold text-neutral-600">
                        <span className="size-1.5 rounded-full bg-neutral-900" /> Paiement vérifié par le marchand
                      </span>
                    </div>

                    {ticketingLoading && ticketEvents.length === 0 ? (
                      <div className="mt-5 flex items-center gap-2 text-xs text-neutral-500"><LoaderCircle size={15} className="animate-spin" /> Chargement des événements…</div>
                    ) : ticketEvents.length === 0 ? (
                      <div className="mt-5 rounded-2xl bg-neutral-50 p-4 text-sm text-neutral-600">
                        Aucun événement publié n&apos;est actuellement disponible à la vente.
                      </div>
                    ) : (
                      <>
                        <div className="mt-5 grid gap-3 md:grid-cols-2">
                          {ticketEvents.map(eventItem => (
                            <article key={eventItem.id} className="rounded-2xl border border-neutral-200 p-4">
                              <div className="flex items-start justify-between gap-3">
                                <h3 className="text-sm font-bold text-neutral-950">{eventItem.title}</h3>
                                <span className="shrink-0 rounded-full bg-neutral-100 px-2 py-1 text-[9px] font-semibold text-neutral-600">{eventItem.ticket_types.length} catégorie{eventItem.ticket_types.length > 1 ? "s" : ""}</span>
                              </div>
                              <p className="mt-2 flex items-center gap-1.5 text-[11px] text-neutral-600"><CalendarDays size={13} /> {new Date(eventItem.starts_at).toLocaleString("fr-GA", { dateStyle: "medium", timeStyle: "short" })}</p>
                              <p className="mt-1 flex items-center gap-1.5 text-[11px] text-neutral-600"><MapPin size={13} /> {eventItem.venue}</p>
                              {eventItem.description && <p className="mt-2 line-clamp-2 text-xs leading-5 text-neutral-500">{eventItem.description}</p>}
                              <div className="mt-4 flex flex-wrap items-center justify-between gap-3">
                                <p className="text-[10px] text-neutral-500">
                                  {eventItem.ticket_types.length
                                    ? "Réservation et paiement sur la billetterie officielle."
                                    : "Aucune catégorie de billet disponible."}
                                </p>
                                <a
                                  href={`/e/${encodeURIComponent(eventItem.slug)}`}
                                  className="inline-flex h-10 items-center justify-center gap-2 rounded-xl bg-neutral-950 px-4 text-xs font-bold text-white transition hover:bg-neutral-700"
                                >
                                  <Ticket size={14} /> Acheter vos billets
                                </a>
                              </div>
                            </article>
                          ))}
                        </div>
                      </>
                    )}

                    {ticketOrders.length > 0 && (
                      <div className="mt-6">
                        <h3 className="mb-3 text-xs font-bold uppercase tracking-[0.14em] text-neutral-500">Mes commandes de billets</h3>
                        <div className="grid gap-3">
                          {ticketOrders.map(order => (
                            <div key={order.order_id} className="rounded-2xl border border-neutral-200 p-4">
                              <div className="flex flex-wrap items-start justify-between gap-3">
                                <div>
                                  <p className="text-sm font-bold text-neutral-950">{order.event_title}</p>
                                  <p className="mt-1 text-[11px] text-neutral-600">{order.ticket_type_name} · {order.quantity} billet{order.quantity > 1 ? "s" : ""} · Réf. {order.reference}</p>
                                </div>
                                <div className="text-right">
                                  <p className="text-sm font-bold text-neutral-950">{new Intl.NumberFormat("fr-GA").format(order.total_amount)} {order.currency}</p>
                                  <p className="mt-1 text-[10px] font-semibold text-neutral-600">{order.payment_status === "paid" ? "Paiement validé" : order.payment_status === "payment_submitted" ? "Coordonnées du payeur transmises · vérification en cours" : order.payment_status === "rejected" ? "Paiement refusé" : order.payment_status === "expired" ? "Réservation expirée" : order.payment_status === "cancelled" ? "Commande annulée" : "En attente de paiement"}</p>
                                </div>
                              </div>
                              {(order.payment_status === "pending_payment" || order.payment_status === "rejected") && (
                                <div className="mt-3 rounded-xl bg-neutral-50 p-3 text-[11px] leading-5 text-neutral-600">
                                  <strong className="text-neutral-900">À régler :</strong>{" "}
                                  {order.payment_method === "airtel_money" ? "Airtel Money · " + (order.airtel_money_number || "numéro non configuré") : "Moov Money · " + (order.moov_money_number || "numéro non configuré")}
                                  {order.payment_instructions && <p className="mt-1 whitespace-pre-wrap">{order.payment_instructions}</p>}
                                </div>
                              )}
                              {order.payment_status === "paid" && !order.document && <p className="mt-3 rounded-xl bg-neutral-50 p-3 text-[11px] leading-5 text-neutral-600">Paiement confirmé. La livraison du PDF dans cette conversation est en cours de synchronisation ; actualisez dans quelques instants.</p>}
                              {order.document && <p className="mt-3 text-[11px] text-neutral-600">Le PDF du billet est disponible dans l&apos;historique de cette conversation, ci-dessous ou plus haut.</p>}
                              {(order.payment_status === "pending_payment" || order.payment_status === "rejected") && (
                                <form onSubmit={event => { event.preventDefault(); void submitAssistantTicketPayment(order); }} className="mt-3 rounded-xl bg-neutral-50 p-3">
                                  <p className="text-[11px] font-semibold text-neutral-800">Après votre transfert {order.payment_method === "airtel_money" ? "Airtel Money" : "Moov Money"}, indiquez les coordonnées du compte qui a réellement envoyé l&apos;argent.</p>
                                  <div className="mt-2 grid gap-2 sm:grid-cols-2">
                                    <label className="grid gap-1 text-[10px] font-semibold text-neutral-700">
                                      Nom du titulaire du compte
                                      <input
                                        value={paymentPayerNameDrafts[order.order_id] ?? order.payer_name ?? order.buyer_name ?? ""}
                                        onChange={event => setPaymentPayerNameDrafts(current => ({ ...current, [order.order_id]: event.target.value }))}
                                        minLength={2} maxLength={160} required autoComplete="name"
                                        placeholder="Nom associé au compte"
                                        className="h-10 rounded-xl border border-neutral-200 bg-white px-3 text-xs font-normal outline-none focus:border-neutral-500"
                                      />
                                    </label>
                                    <label className="grid gap-1 text-[10px] font-semibold text-neutral-700">
                                      Numéro du compte payeur
                                      <input
                                        type="tel"
                                        value={paymentPayerPhoneDrafts[order.order_id] ?? order.payer_phone ?? order.buyer_phone ?? ""}
                                        onChange={event => setPaymentPayerPhoneDrafts(current => ({ ...current, [order.order_id]: event.target.value }))}
                                        minLength={9} maxLength={16} pattern="\+[1-9][0-9]{7,14}" required autoComplete="tel"
                                        placeholder="+24106000000"
                                        className="h-10 rounded-xl border border-neutral-200 bg-white px-3 text-xs font-normal outline-none focus:border-neutral-500"
                                      />
                                    </label>
                                  </div>
                                  <div className="mt-2 flex flex-wrap items-center justify-between gap-2">
                                    <p className="text-[10px] text-neutral-500">Le marchand vérifiera le nom et le numéro sur son compte avant d&apos;émettre les billets.</p>
                                    <button
                                      type="submit"
                                      disabled={submittingPaymentOrderId === order.order_id
                                        || (paymentPayerNameDrafts[order.order_id] ?? order.payer_name ?? order.buyer_name ?? "").trim().length < 2
                                        || !/^\+[1-9][0-9]{7,14}$/.test((paymentPayerPhoneDrafts[order.order_id] ?? order.payer_phone ?? order.buyer_phone ?? "").trim())}
                                      className="inline-flex h-9 items-center gap-2 rounded-lg bg-neutral-950 px-3 text-[10px] font-semibold text-white disabled:opacity-40"
                                    >
                                      {submittingPaymentOrderId === order.order_id && <LoaderCircle size={12} className="animate-spin" />}
                                      Envoyer les coordonnées
                                    </button>
                                  </div>
                                </form>
                              )}
                            </div>
                          ))}
                        </div>
                      </div>
                    )}
                    {ticketingNotice && <p className="mt-4 rounded-xl border border-neutral-200 bg-neutral-50 p-3 text-[11px] leading-5 text-neutral-700" role="status">{ticketingNotice}</p>}
                    {ticketingError && <p className="mt-4 rounded-xl border border-red-200 bg-red-50 p-3 text-[11px] leading-5 text-red-800" role="alert">{ticketingError}</p>}
                    <p className="mt-4 text-[10px] leading-4 text-neutral-500">Les billets avec QR code sont générés uniquement après vérification manuelle du paiement par le marchand. La commande et les places sont gérées par ORIA Commerce.</p>
                  </section>
                )}
                {view === "chat" && visitorRequestWorkflows.length > 0 && (
                  <section className="mx-auto mb-6 w-full max-w-5xl rounded-2xl border border-neutral-200 bg-white p-4 shadow-sm sm:p-5" aria-label="Suivi des demandes">
                    <h2 className="text-sm font-bold text-neutral-950">Suivi de vos demandes</h2>
                    <p className="mt-1 text-[10px] leading-4 text-neutral-500">Les demandes sont vérifiées par le propriétaire. Un paiement déclaré n&apos;est pas confirmé tant que le transfert n&apos;a pas été contrôlé.</p>
                    <div className="mt-3 grid gap-3">
                      {visitorRequestWorkflows.map(request => {
                        const status = request.workflow.workflow_status;
                        const draft = requestPaymentDrafts[request.id] || { payment_method: "airtel_money" as const, payment_reference: "", payer_name: "", payer_phone: "" };
                        const canPay = status === "accepted";
                        const label = status === "new" ? "Nouvelle · en attente de traitement" : status === "in_verification" ? "En vérification par le propriétaire" : status === "information_requested" ? "Informations complémentaires demandées" : status === "accepted" ? "Acceptée · paiement attendu" : status === "payment_pending" ? "Paiement déclaré · vérification en cours" : status === "paid" ? "Paiement confirmé" : status === "rejected" ? "Demande refusée" : status === "expired" ? "Délai dépassé" : "Demande annulée";
                        return <article key={request.id} className="rounded-xl border border-neutral-200 p-3">
                          <div className="flex flex-wrap items-start justify-between gap-2"><div><p className="text-xs font-semibold text-neutral-950">{request.request_type}</p><p className="mt-1 text-[10px] leading-4 text-neutral-500">{request.summary}</p></div><span className="rounded-full border border-neutral-200 px-2.5 py-1 text-[10px] font-semibold">{label}</span></div>
                          {request.workflow.owner_message && <p className="mt-2 rounded-lg bg-neutral-50 p-2 text-[11px] leading-5 text-neutral-700">{request.workflow.owner_message}</p>}
                          {request.workflow.rejection_reason && <p className="mt-2 rounded-lg bg-neutral-50 p-2 text-[11px] leading-5 text-neutral-700">Motif : {request.workflow.rejection_reason}</p>}
                          {canPay && <div className="mt-3 rounded-xl bg-neutral-50 p-3">
                            {request.workflow.payment_amount !== null && request.workflow.payment_amount !== undefined && <p className="text-xs font-bold text-neutral-950">Montant : {new Intl.NumberFormat("fr-GA").format(Number(request.workflow.payment_amount))} {request.workflow.currency || "XAF"}</p>}
                            {request.workflow.payment_due_at && <p className="mt-1 text-[10px] text-neutral-500">À régler avant le {new Date(request.workflow.payment_due_at).toLocaleString("fr-GA")}</p>}
                            {request.workflow.payment_instructions && <p className="mt-2 whitespace-pre-wrap text-[11px] leading-5 text-neutral-700">{request.workflow.payment_instructions}</p>}
                            <form onSubmit={event => { event.preventDefault(); void submitVisitorRequestPayment(request); }} className="mt-3 grid gap-2 sm:grid-cols-2">
                              <label className="grid gap-1 text-[10px] font-semibold text-neutral-700">Moyen de paiement<select value={draft.payment_method} onChange={event => setRequestPaymentDrafts(current => ({ ...current, [request.id]: { ...draft, payment_method: event.target.value as RequestPaymentDraft["payment_method"] } }))} className="h-10 rounded-lg border border-neutral-200 bg-white px-2 text-xs font-normal"><option value="airtel_money">Airtel Money</option><option value="moov_money">Moov Money</option><option value="cash">Espèces</option><option value="bank_transfer">Virement bancaire</option><option value="other">Autre</option></select></label>
                              <label className="grid gap-1 text-[10px] font-semibold text-neutral-700">Référence du transfert<input required maxLength={160} value={draft.payment_reference} onChange={event => setRequestPaymentDrafts(current => ({ ...current, [request.id]: { ...draft, payment_reference: event.target.value } }))} className="h-10 rounded-lg border border-neutral-200 bg-white px-2 text-xs font-normal" placeholder="Référence de transaction" /></label>
                              <label className="grid gap-1 text-[10px] font-semibold text-neutral-700">Nom du payeur<input required minLength={2} maxLength={160} value={draft.payer_name} onChange={event => setRequestPaymentDrafts(current => ({ ...current, [request.id]: { ...draft, payer_name: event.target.value } }))} className="h-10 rounded-lg border border-neutral-200 bg-white px-2 text-xs font-normal" /></label>
                              <label className="grid gap-1 text-[10px] font-semibold text-neutral-700">Téléphone du payeur<input required minLength={7} maxLength={40} value={draft.payer_phone} onChange={event => setRequestPaymentDrafts(current => ({ ...current, [request.id]: { ...draft, payer_phone: event.target.value } }))} className="h-10 rounded-lg border border-neutral-200 bg-white px-2 text-xs font-normal" placeholder="+241…" /></label>
                              <button type="submit" disabled={submittingRequestPaymentId === request.id} className="inline-flex h-10 items-center justify-center gap-2 rounded-lg bg-neutral-950 px-4 text-[10px] font-semibold text-white disabled:opacity-40 sm:col-span-2">{submittingRequestPaymentId === request.id && <LoaderCircle size={12} className="animate-spin" />}Déclarer le paiement effectué</button>
                            </form>
                          </div>}
                          {status === "payment_pending" && <p className="mt-2 text-[11px] leading-5 text-amber-800">Le propriétaire vérifie le transfert. Aucun reçu n&apos;est émis avant confirmation.</p>}
                          {status === "paid" && <p className="mt-2 text-[11px] font-semibold text-neutral-700">Encaissement confirmé le {request.workflow.payment_confirmed_at ? new Date(request.workflow.payment_confirmed_at).toLocaleString("fr-GA") : "récemment"}.</p>}
                          {["new", "in_verification", "information_requested", "accepted"].includes(status) && <button type="button" onClick={() => void cancelVisitorRequest(request)} className="mt-3 rounded-lg border border-neutral-200 px-3 py-2 text-[10px] font-semibold text-neutral-600">Annuler cette demande</button>}
                        </article>;
                      })}
                    </div>
                    {requestWorkflowNotice && <p role="status" className="mt-3 rounded-lg border border-neutral-200 bg-neutral-50 p-3 text-[11px] leading-5 text-neutral-700">{requestWorkflowNotice}</p>}
                  </section>
                )}
                {view === "chat" && messages.length === 0 && (
                  <>
                    <div className="oria-welcome-block">
                      <div className="oria-welcome-mark"><ActivityIcon size={19} strokeWidth={1.7} /></div>
                      <h1>Bienvenue chez {assistant.name}</h1>
                      <p>{assistant.description || `Je suis l&apos;assistant officiel de ${assistant.name}. Posez-moi votre question concernant ses services.`}</p>
                      <div className="oria-welcome-note"><Check size={13} /> Réponses basées sur les informations de l&apos;entreprise</div>
                    </div>
                    <div className="oria-suggestions" aria-label="Questions suggérées">
                      {suggestions.map((question) => (
                        <button key={question} className="oria-suggestion" type="button" onClick={() => void sendMessage(question)} disabled={!visitor || sending}>{question}</button>
                      ))}
                    </div>
                  </>
                )}
                {view === "chat" && <div className="oria-messages">
                  {messages.length === 0 && (
                    <div className="oria-message-row">
                      <div className="oria-mini-avatar" aria-hidden="true">{initials}</div>
                      <div className="oria-message-content">
                        <div className="oria-message-meta">{assistant.name} · à l&apos;instant</div>
                        <div className="oria-bubble oria-bubble-markdown"><OriaRichMessage content={assistant.welcome_message} language="fr" /></div>
                      </div>
                    </div>
                  )}
                  {messages.map((message) => (
                    <div key={message.id} className={`oria-message-row ${message.role === "user" ? "user" : ""}`}>
                      {message.role !== "user" && <div className="oria-mini-avatar" aria-hidden="true">{initials}</div>}
                      <div className="oria-message-content">
                        <div className="oria-message-meta">{message.role === "user" || message.sender_type === "visitor" ? "Vous · à l'instant" : message.sender_type === "owner" ? "Équipe · à l'instant" : `${assistant.name} · à l'instant`}</div>
                        <div className="oria-bubble oria-bubble-markdown"><OriaRichMessage content={message.content} language="fr" /></div>
                        {message.attachments?.map(attachment => (
                          <div key={attachment.id} className="mt-2 rounded-xl border border-neutral-200 bg-white p-3 text-neutral-900 shadow-sm">
                            <div className="flex items-center gap-2">
                              <span className="grid size-9 shrink-0 place-items-center rounded-lg bg-red-50 text-red-700"><FileText size={18} /></span>
                              <div className="min-w-0 flex-1">
                                <p className="truncate text-xs font-semibold">{attachment.title}</p>
                                <p className="mt-0.5 truncate text-[10px] text-neutral-500">{attachment.file_name} · PDF</p>
                              </div>
                            </div>
                            <div className="mt-3 flex flex-wrap gap-2">
                              <button type="button" onClick={() => void openDocument(attachment)} className="inline-flex items-center gap-1.5 rounded-lg border border-neutral-200 px-3 py-2 text-[11px] font-semibold hover:bg-neutral-50">
                                <Eye size={13} /> Consulter
                              </button>
                              <button type="button" onClick={() => void openDocument(attachment, true)} className="inline-flex items-center gap-1.5 rounded-lg bg-neutral-900 px-3 py-2 text-[11px] font-semibold text-white hover:bg-neutral-700">
                                <Download size={13} /> Télécharger
                              </button>
                            </div>
                          </div>
                        ))}
                        <div className="mt-1 flex justify-end">
                          <button type="button" onClick={() => void copyMessage(message)} className="inline-flex items-center gap-1.5 rounded-lg px-2 py-1 text-[11px] text-neutral-500 transition hover:bg-neutral-100 hover:text-neutral-900" aria-label={copiedMessageId === message.id ? "Message copié" : "Copier le message"} title="Copier le message">
                            {copiedMessageId === message.id ? <Check size={12} /> : <Copy size={12} />}
                            {copiedMessageId === message.id ? "Copié" : "Copier"}
                          </button>
                        </div>
                      </div>
                    </div>
                  ))}
                  {pendingRequest && (
                    <div className="mx-auto w-full max-w-[760px] rounded-2xl border border-neutral-300 bg-white p-4 shadow-sm sm:p-5">
                      <p className="text-xs font-bold uppercase tracking-[0.14em] text-neutral-500">Demande de recontact à confirmer</p>
                      <h3 className="mt-2 text-sm font-semibold text-neutral-900">{pendingRequest.request_type}</h3>
                      <p className="mt-2 whitespace-pre-wrap text-sm leading-6 text-neutral-700">{pendingRequest.summary}</p>
                      <div className="mt-3 grid gap-2 rounded-xl bg-neutral-50 p-3 text-xs text-neutral-700 sm:grid-cols-2">
                        <p><strong>Nom :</strong> {pendingRequest.customer_name}</p>
                        <p><strong>Téléphone :</strong> {pendingRequest.customer_phone}</p>
                        {pendingRequest.customer_email && <p className="sm:col-span-2"><strong>E-mail :</strong> {pendingRequest.customer_email}</p>}
                        {Object.entries(pendingRequest.details || {}).map(([key, value]) => <p key={key}><strong>{key} :</strong> {value}</p>)}
                      </div>
                      <p className="mt-3 text-xs leading-5 text-neutral-600">En cliquant sur le bouton ci-dessous, vous autorisez la communication de ces informations à l&apos;entreprise afin qu&apos;elle puisse vous recontacter. ORIA ne réalise pas l&apos;opération demandée.</p>
                      <p className="mt-3 rounded-xl border border-amber-200 bg-amber-50 p-3 text-xs leading-5 text-amber-950"><strong>Important :</strong> {assistant.ticketing_enabled ? "Cette demande de recontact ne constitue pas une commande de billet et ne réserve aucune place. Pour acheter vos billets, utilisez la billetterie de cette page. Le paiement d'une commande de billets doit être vérifié par le marchand avant l'émission des QR codes." : "Votre ticket ou votre reçu ne sera pas généré ni livré automatiquement. Le marchand doit d'abord vérifier et valider votre demande ou votre paiement. Vous serez informé dans cette boutique dès que le document sera publié et prêt à être consulté ou téléchargé."}</p>
                      <div className="mt-4 flex flex-wrap gap-2">
                        <button type="button" onClick={() => void confirmPendingRequest()} disabled={confirmingRequest} className="rounded-xl bg-neutral-900 px-4 py-2.5 text-xs font-semibold text-white disabled:opacity-50">{confirmingRequest ? "Traitement…" : "Transmettre"}</button>
                        <button type="button" onClick={() => void cancelPendingRequest()} disabled={confirmingRequest} className="rounded-xl border border-neutral-300 px-4 py-2.5 text-xs font-semibold text-neutral-700 disabled:opacity-50">Ne pas transmettre</button>
                      </div>
                    </div>
                  )}
                  {sending && (
                    <div className="oria-message-row" aria-label="Réponse en cours">
                      <div className="oria-mini-avatar" aria-hidden="true">{initials}</div>
                      <div className="oria-message-content">
                        <div className="oria-message-meta">{assistant.name} · rédaction en cours</div>
                        <div className="oria-bubble oria-typing"><span /><span /><span /></div>
                      </div>
                    </div>
                  )}
                  <div ref={bottomRef} />
                </div>}
              </>
            ) : null}
          </section>

          {assistant && view === "chat" && (
            <>
              {error && <div className="oria-error" role="alert">{error}</div>}
              <div className="oria-composer-wrap">
                {humanTakeoverActive && (
                  <div className="mb-2 rounded-xl border border-border bg-surface-secondary px-3 py-2 text-xs leading-5 text-muted">
                    Un membre de l&apos;équipe a pris la main. Vous pouvez continuer à écrire ici ; vos messages lui seront transmis directement.
                  </div>
                )}
                <form className="oria-composer" onSubmit={submit}>
                  <textarea
                    ref={inputRef}
                    value={draft}
                    onChange={(event) => {
                      setDraft(event.target.value);
                      event.currentTarget.style.height = "auto";
                      event.currentTarget.style.height = `${Math.min(event.currentTarget.scrollHeight, 130)}px`;
                    }}
                    onKeyDown={(event) => {
                      if (event.key === "Enter" && (event.ctrlKey || event.metaKey)) {
                        event.preventDefault();
                        event.currentTarget.form?.requestSubmit();
                      }
                    }}
                    rows={1}
                    maxLength={8000}
                    aria-label="Votre message"
                    placeholder={pendingRequest ? "Confirmez ou annulez la demande avant de poursuivre…" : "Écrivez votre message..."}
                    disabled={!visitor || sending || !!pendingRequest}
                  />
                  <button className="oria-send-button" type="submit" aria-label="Envoyer le message" disabled={!draft.trim() || !visitor || sending || !!pendingRequest}>
                    {sending ? <LoaderCircle size={17} className="animate-spin" /> : <ArrowUp size={17} />}
                  </button>
                </form>
                <div className="oria-composer-hint">
                  <span>{pendingRequest ? "Confirmez ou annulez la demande ci-dessus." : "Entrée pour revenir à la ligne · Ctrl + Entrée pour envoyer"}</span>
                  <span className="oria-privacy"><LockKeyhole size={11} /> Historique privé de cette boutique</span>
                </div>
              </div>
              <footer className="oria-footer">
                Une assistance automatisée, fournie par <strong>ORIA</strong> · <strong>Une IA née au Gabon pour l&apos;Afrique</strong>
                <br />
                <a href="https://www.myoriaai.com" target="_blank" rel="noopener noreferrer">Découvrir ORIA ↗</a>
              </footer>
            </>
          )}
        </main>
      </div>
    </main>
  );
}

export default function PublicAssistantHomePage() {
  return <PublicAssistantPage view="chat" />;
}
