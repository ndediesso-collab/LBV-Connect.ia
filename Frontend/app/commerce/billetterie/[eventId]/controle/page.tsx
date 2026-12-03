"use client";

import Link from "next/link";
import { useCallback, useEffect, useMemo, useRef, useState } from "react";
import { useParams } from "next/navigation";
import { ArrowLeft, Camera, CameraOff, CheckCircle2, LoaderCircle, ScanLine, XCircle } from "lucide-react";
import jsQR from "jsqr";
import { createClient } from "@/lib/supabase/client";

const API_URL = (process.env.NEXT_PUBLIC_API_URL || "https://lbv-connect-api.onrender.com").replace(/\/$/, "");

type ScanResult = {
  result: "accepted" | "already_used" | "invalid" | "invalidated";
  ticket_code?: string;
  holder_name?: string;
  checked_in_at?: string;
  status?: string;
};

export default function TicketCheckinPage() {
  const params = useParams<{ eventId: string }>();
  const eventId = params.eventId;
  const supabase = useMemo(() => createClient(), []);
  const videoRef = useRef<HTMLVideoElement | null>(null);
  const canvasRef = useRef<HTMLCanvasElement | null>(null);
  const streamRef = useRef<MediaStream | null>(null);
  const animationRef = useRef<number | null>(null);
  const processingRef = useRef(false);
  const lastFrameAtRef = useRef(0);
  const lastScannedValueRef = useRef("");
  const lastScannedAtRef = useRef(0);
  const feedbackUntilRef = useRef(0);
  const [cameraSupported, setCameraSupported] = useState(false);
  const [cameraActive, setCameraActive] = useState(false);
  const [cameraError, setCameraError] = useState("");
  const [manualToken, setManualToken] = useState("");
  const [scanning, setScanning] = useState(false);
  const [result, setResult] = useState<ScanResult | null>(null);
  const [error, setError] = useState("");

  const api = useCallback(async <T,>(path: string, init: RequestInit = {}): Promise<T> => {
    const { data: { session } } = await supabase.auth.getSession();
    if (!session?.access_token) throw new Error("Session ORIA expirée. Reconnecte-toi.");
    const headers = new Headers(init.headers);
    headers.set("Content-Type", "application/json");
    headers.set("Authorization", `Bearer ${session.access_token}`);
    const response = await fetch(`${API_URL}${path}`, { ...init, headers, cache: "no-store" });
    const payload = await response.json().catch(() => ({}));
    if (!response.ok) throw new Error(typeof payload.detail === "string" ? payload.detail : "Vérification impossible.");
    return payload as T;
  }, [supabase]);

  const verify = useCallback(async (rawToken: string) => {
    const token = rawToken.trim();
    if (!token) return;
    if (processingRef.current) return;
    processingRef.current = true;
    setScanning(true);
    setError("");
    setResult(null);
    try {
      const payload = await api<ScanResult>(`/commerce/events/${eventId}/check-in`, {
        method: "POST",
        body: JSON.stringify({ qr_token: token }),
      });
      feedbackUntilRef.current = Date.now() + 1500;
      setResult(payload);
      setManualToken("");
    } catch (err) {
      feedbackUntilRef.current = Date.now() + 2200;
      setError(err instanceof Error ? err.message : "Vérification impossible.");
    } finally {
      processingRef.current = false;
      setScanning(false);
    }
  }, [api, eventId]);

  const stopCamera = useCallback(() => {
    if (animationRef.current !== null) cancelAnimationFrame(animationRef.current);
    animationRef.current = null;
    streamRef.current?.getTracks().forEach(track => track.stop());
    streamRef.current = null;
    if (videoRef.current) videoRef.current.srcObject = null;
    lastFrameAtRef.current = 0;
    lastScannedValueRef.current = "";
    lastScannedAtRef.current = 0;
    setCameraActive(false);
  }, []);

  const startCamera = useCallback(async () => {
    setCameraError("");
    if (!window.isSecureContext) {
      setCameraError("L'accès caméra exige une connexion HTTPS sécurisée.");
      return;
    }
    if (!navigator.mediaDevices?.getUserMedia) {
      setCameraSupported(false);
      setCameraError("Ce navigateur ne donne pas accès à la caméra. Ouvre cette page dans la dernière version de Microsoft Edge ou Chrome.");
      return;
    }

    try {
      // Do not gate camera access on BarcodeDetector: it is not implemented
      // on several Windows browsers. jsQR decodes frames locally as a fallback.
      const stream = await navigator.mediaDevices.getUserMedia({
        video: {
          facingMode: { ideal: "environment" },
          width: { ideal: 1280 },
          height: { ideal: 720 },
        },
        audio: false,
      });
      streamRef.current = stream;
      const video = videoRef.current;
      if (!video) {
        stream.getTracks().forEach(track => track.stop());
        streamRef.current = null;
        return;
      }

      video.muted = true;
      video.playsInline = true;
      video.srcObject = stream;
      await video.play();
      const canvas = canvasRef.current || document.createElement("canvas");
      canvasRef.current = canvas;
      const context = canvas.getContext("2d", { willReadFrequently: true });
      if (!context) throw new Error("Impossible d'initialiser le lecteur QR.");

      setCameraSupported(true);
      setCameraActive(true);
      const scanFrame = async () => {
        const activeVideo = videoRef.current;
        if (!activeVideo || !streamRef.current) return;

        const now = Date.now();
        if (
          !processingRef.current
          && now >= feedbackUntilRef.current
          && activeVideo.readyState >= HTMLMediaElement.HAVE_CURRENT_DATA
          && now - lastFrameAtRef.current >= 120
        ) {
          lastFrameAtRef.current = now;
          try {
            const sourceWidth = activeVideo.videoWidth;
            const sourceHeight = activeVideo.videoHeight;
            if (sourceWidth > 0 && sourceHeight > 0) {
              // Limit the decoded frame size to keep older phones responsive.
              const scale = Math.min(1, 960 / Math.max(sourceWidth, sourceHeight));
              const width = Math.max(1, Math.round(sourceWidth * scale));
              const height = Math.max(1, Math.round(sourceHeight * scale));
              if (canvas.width !== width || canvas.height !== height) {
                canvas.width = width;
                canvas.height = height;
              }
              context.drawImage(activeVideo, 0, 0, width, height);
              const frame = context.getImageData(0, 0, width, height);
              const decoded = jsQR(frame.data, frame.width, frame.height, {
                inversionAttempts: "attemptBoth",
              });
              const value = decoded?.data?.trim() || "";
              if (value) {
                if (value !== lastScannedValueRef.current) {
                  lastScannedValueRef.current = value;
                  lastScannedAtRef.current = now;
                  await verify(value);
                } else {
                  // Keep the same QR suppressed while it remains in the frame.
                  lastScannedAtRef.current = now;
                }
              } else if (lastScannedValueRef.current && now - lastScannedAtRef.current > 900) {
                // Allow another scan once the previous QR has left the camera view.
                lastScannedValueRef.current = "";
                lastScannedAtRef.current = 0;
              }
            }
          } catch {
            // Ignore a frame that is temporarily too dark, blurred or unreadable.
          }
        }

        if (streamRef.current) {
          animationRef.current = requestAnimationFrame(() => { void scanFrame(); });
        }
      };
      animationRef.current = requestAnimationFrame(() => { void scanFrame(); });
    } catch (err) {
      const name = err instanceof DOMException ? err.name : "";
      const message = name === "NotAllowedError" || name === "PermissionDeniedError"
        ? "L'accès à la caméra a été refusé. Dans Edge, clique sur le cadenas à gauche de l'adresse, autorise la Caméra pour myoriaai.com, puis recharge la page. Vérifie aussi l'autorisation Caméra de Windows."
        : name === "NotFoundError" || name === "DevicesNotFoundError"
          ? "Aucune caméra n'a été détectée sur cet appareil."
          : name === "NotReadableError" || name === "TrackStartError"
            ? "La caméra est déjà utilisée par une autre application. Ferme Teams, Zoom ou l'application Caméra puis réessaie."
            : err instanceof Error
              ? err.message
              : "Impossible d'ouvrir la caméra. Vérifie les autorisations du navigateur et de Windows.";
      setCameraError(message);
      stopCamera();
    }
  }, [stopCamera, verify]);

  useEffect(() => {
    setCameraSupported(Boolean(window.isSecureContext && navigator.mediaDevices?.getUserMedia));
    return () => {
      if (animationRef.current !== null) cancelAnimationFrame(animationRef.current);
      streamRef.current?.getTracks().forEach(track => track.stop());
    };
  }, []);

  // Keep the feedback visible briefly, then let the still-running scanner continue.
  // Scanning is paused during this interval so a second QR cannot replace the result.
  useEffect(() => {
    if (!result && !error) return;
    const feedback = result ? 1500 : 2200;
    feedbackUntilRef.current = Date.now() + feedback;
    const timeout = window.setTimeout(() => {
      if (result) setResult(current => current === result ? null : current);
      if (error) setError(current => current === error ? "" : current);
    }, feedback);
    return () => window.clearTimeout(timeout);
  }, [result, error]);

  return (
    <main className="min-h-screen bg-background px-4 py-6 text-foreground sm:px-6">
      <div className="mx-auto max-w-2xl">
        <Link href={`/commerce/billetterie/${eventId}`} className="inline-flex items-center gap-2 text-sm text-muted hover:text-foreground"><ArrowLeft size={16} /> Retour à l'événement</Link>
        <header className="mt-6">
          <p className="text-xs font-semibold uppercase tracking-[0.16em] text-muted">ORIA Commerce</p>
          <h1 className="mt-2 text-3xl font-semibold">Contrôle des entrées</h1>
          <p className="mt-2 text-sm leading-6 text-muted">Scanne le QR code du billet ou saisis son code. Chaque billet ne peut être accepté qu'une seule fois.</p>
        </header>

        <section className="mt-6 overflow-hidden rounded-2xl border border-border bg-surface">
          <div className="relative aspect-[4/3] bg-black">
            <video ref={videoRef} playsInline muted className={`h-full w-full object-cover ${cameraActive ? "block" : "hidden"}`} />
            {!cameraActive && <div className="absolute inset-0 grid place-items-center text-white"><div className="text-center"><ScanLine className="mx-auto" size={42} /><p className="mt-3 text-sm">Caméra inactive</p></div></div>}
            {cameraActive && !result && <div className="pointer-events-none absolute inset-0 grid place-items-center"><div className="h-48 w-48 rounded-3xl border-2 border-white/90 shadow-[0_0_0_999px_rgba(0,0,0,0.25)]" /></div>}
            {scanning && <div className="absolute left-3 top-3 inline-flex items-center gap-2 rounded-full bg-black/70 px-3 py-1.5 text-xs text-white"><LoaderCircle size={13} className="animate-spin" /> Vérification…</div>}

          </div>
          <div className="flex flex-wrap gap-2 p-4">
            {!cameraActive ? (
              <button disabled={!cameraSupported} onClick={() => void startCamera()} className="inline-flex flex-1 items-center justify-center gap-2 rounded-xl bg-foreground px-4 py-3 text-sm font-semibold text-background disabled:opacity-40"><Camera size={16} /> Activer le scan</button>
            ) : (
              <button onClick={stopCamera} className="inline-flex flex-1 items-center justify-center gap-2 rounded-xl border border-border px-4 py-3 text-sm font-semibold"><CameraOff size={16} /> Arrêter la caméra</button>
            )}
          </div>
          {cameraError && <p role="alert" className="px-4 pb-4 text-xs leading-5 text-amber-700">{cameraError}</p>}
          {cameraActive && <p className="px-4 pb-4 text-xs text-muted">Lecteur QR actif. Place le code dans le cadre ; la lecture est effectuée sur cet appareil, sans envoyer l'image de la caméra.</p>}
        </section>

        <form
          onSubmit={event => { event.preventDefault(); void verify(manualToken); }}
          className="mt-4 rounded-2xl border border-border bg-surface p-4"
        >
          <label className="grid gap-2 text-xs font-semibold">Saisie manuelle du code QR
            <input value={manualToken} onChange={event => setManualToken(event.target.value)} placeholder="UUID du QR code" className="rounded-xl border border-border bg-background px-3 py-3 text-sm font-normal" />
          </label>
          <button disabled={scanning || !manualToken.trim()} className="mt-3 inline-flex w-full items-center justify-center gap-2 rounded-xl bg-foreground px-4 py-3 text-sm font-semibold text-background disabled:opacity-40">
            {scanning ? <LoaderCircle size={16} className="animate-spin" /> : <ScanLine size={16} />} Vérifier le billet
          </button>
        </form>

        {error && <div role="alert" className="mt-4 rounded-xl border border-red-300 bg-red-50 p-4 text-sm text-red-800">{error}</div>}

        {result && (
          <div
            role="status"
            aria-live="assertive"
            className="fixed inset-0 z-[100] flex items-center justify-center bg-black/80 px-5 py-8 backdrop-blur-sm"
          >
            <div className="flex w-full max-w-sm flex-col items-center rounded-[2rem] border border-white/20 bg-white px-7 py-9 text-center text-neutral-950 shadow-2xl">
              <div className={result.result === "accepted"
                ? "grid h-32 w-32 place-items-center rounded-full bg-emerald-500 text-white shadow-lg"
                : "grid h-32 w-32 place-items-center rounded-full bg-red-500 text-white shadow-lg"}>
                {result.result === "accepted"
                  ? <CheckCircle2 size={78} strokeWidth={2.5} />
                  : <XCircle size={78} strokeWidth={2.5} />}
              </div>
              <p className={result.result === "accepted"
                ? "mt-7 text-xl font-black tracking-tight text-emerald-700"
                : "mt-7 text-xl font-black tracking-tight text-red-700"}>
                {result.result === "accepted" ? "BILLET VALIDÉ" :
                  result.result === "already_used" ? "BILLET DÉJÀ UTILISÉ" :
                  result.result === "invalidated" ? "BILLET ANNULÉ" : "BILLET INTROUVABLE"}
              </p>
              <p className="mt-2 text-sm font-semibold text-neutral-700">
                {result.result === "accepted" ? "ENTRÉE AUTORISÉE" :
                  result.result === "already_used" ? "Ce billet a déjà été présenté." :
                  result.result === "invalidated" ? "Ce billet ne peut pas être accepté." :
                  "Aucun billet correspondant n'a été trouvé."}
              </p>
              {result.holder_name && <p className="mt-4 max-w-full truncate text-base font-bold">{result.holder_name}</p>}
              {result.ticket_code && <p className="mt-1 text-xs text-neutral-500">{result.ticket_code}</p>}
              <p className="mt-7 text-[11px] font-medium text-neutral-500">Le scanner reprend automatiquement…</p>
            </div>
          </div>
        )}

        {error && (
          <div
            role="alert"
            aria-live="assertive"
            className="fixed inset-0 z-[100] flex items-center justify-center bg-black/80 px-5 py-8 backdrop-blur-sm"
          >
            <div className="flex w-full max-w-sm flex-col items-center rounded-[2rem] border border-white/20 bg-white px-7 py-9 text-center text-neutral-950 shadow-2xl">
              <div className="grid h-28 w-28 place-items-center rounded-full bg-amber-100 text-amber-600">
                <XCircle size={68} strokeWidth={2.5} />
              </div>
              <p className="mt-7 text-xl font-black tracking-tight text-amber-700">VÉRIFICATION IMPOSSIBLE</p>
              <p className="mt-3 text-sm leading-6 text-neutral-700">{error}</p>
              <p className="mt-7 text-[11px] font-medium text-neutral-500">Nouvelle tentative automatique après ce message.</p>
            </div>
          </div>
        )}

        <p className="mt-5 text-center text-[11px] text-muted">Une connexion Internet est nécessaire pour confirmer chaque entrée en temps réel.</p>
      </div>
    </main>
  );
}
