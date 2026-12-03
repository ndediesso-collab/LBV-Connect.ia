"use client";

import Link from "next/link";
import { useCallback, useEffect, useMemo, useRef, useState } from "react";
import { useParams } from "next/navigation";
import { ArrowLeft, Camera, CameraOff, CheckCircle2, LoaderCircle, ScanLine, XCircle } from "lucide-react";
import { createClient } from "@/lib/supabase/client";

const API_URL = (process.env.NEXT_PUBLIC_API_URL || "https://lbv-connect-api.onrender.com").replace(/\/$/, "");

type ScanResult = {
  result: "accepted" | "already_used" | "invalid" | "invalidated";
  ticket_code?: string;
  holder_name?: string;
  checked_in_at?: string;
  status?: string;
};

type BarcodeDetectorLike = {
  detect: (source: HTMLVideoElement) => Promise<Array<{ rawValue?: string }>>;
};
type BarcodeDetectorConstructor = new (options?: { formats?: string[] }) => BarcodeDetectorLike;

export default function TicketCheckinPage() {
  const params = useParams<{ eventId: string }>();
  const eventId = params.eventId;
  const supabase = useMemo(() => createClient(), []);
  const videoRef = useRef<HTMLVideoElement | null>(null);
  const streamRef = useRef<MediaStream | null>(null);
  const animationRef = useRef<number | null>(null);
  const processingRef = useRef(false);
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
      setResult(payload);
      setManualToken("");
    } catch (err) {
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
    setCameraActive(false);
  }, []);

  const startCamera = useCallback(async () => {
    setCameraError("");
    const Detector = (window as typeof window & { BarcodeDetector?: BarcodeDetectorConstructor }).BarcodeDetector;
    if (!Detector) {
      setCameraError("Le scan caméra n'est pas disponible sur ce navigateur. Saisis le code QR manuellement.");
      return;
    }
    try {
      const stream = await navigator.mediaDevices.getUserMedia({
        video: { facingMode: { ideal: "environment" } },
        audio: false,
      });
      streamRef.current = stream;
      const video = videoRef.current;
      if (!video) {
        stream.getTracks().forEach(track => track.stop());
        streamRef.current = null;
        return;
      }
      video.srcObject = stream;
      await video.play();
      const detector = new Detector({ formats: ["qr_code"] });
      setCameraSupported(true);
      setCameraActive(true);

      const scanFrame = async () => {
        if (!videoRef.current || !streamRef.current) return;
        if (!processingRef.current && video.readyState >= HTMLMediaElement.HAVE_CURRENT_DATA) {
          try {
            const codes = await detector.detect(video);
            const value = codes.find(code => code.rawValue)?.rawValue;
            if (value) await verify(value);
          } catch {
            // A camera frame may be temporarily unreadable; continue scanning.
          }
        }
        if (streamRef.current) animationRef.current = requestAnimationFrame(() => { void scanFrame(); });
      };
      animationRef.current = requestAnimationFrame(() => { void scanFrame(); });
    } catch {
      setCameraError("Impossible d'accéder à la caméra. Vérifie l'autorisation du navigateur ou utilise la saisie manuelle.");
      stopCamera();
    }
  }, [stopCamera, verify]);

  useEffect(() => {
    const Detector = (window as typeof window & { BarcodeDetector?: BarcodeDetectorConstructor }).BarcodeDetector;
    setCameraSupported(Boolean(Detector && navigator.mediaDevices?.getUserMedia));
    return () => {
      if (animationRef.current !== null) cancelAnimationFrame(animationRef.current);
      streamRef.current?.getTracks().forEach(track => track.stop());
    };
  }, []);

  const resultColor = result?.result === "accepted"
    ? "border-emerald-300 bg-emerald-50 text-emerald-900"
    : "border-amber-300 bg-amber-50 text-amber-900";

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
            {cameraActive && <div className="pointer-events-none absolute inset-0 grid place-items-center"><div className="h-48 w-48 rounded-3xl border-2 border-white/90 shadow-[0_0_0_999px_rgba(0,0,0,0.25)]" /></div>}
            {scanning && <div className="absolute left-3 top-3 inline-flex items-center gap-2 rounded-full bg-black/70 px-3 py-1.5 text-xs text-white"><LoaderCircle size={13} className="animate-spin" /> Vérification…</div>}
          </div>
          <div className="flex flex-wrap gap-2 p-4">
            {!cameraActive ? (
              <button disabled={!cameraSupported} onClick={() => void startCamera()} className="inline-flex flex-1 items-center justify-center gap-2 rounded-xl bg-foreground px-4 py-3 text-sm font-semibold text-background disabled:opacity-40"><Camera size={16} /> Activer le scan</button>
            ) : (
              <button onClick={stopCamera} className="inline-flex flex-1 items-center justify-center gap-2 rounded-xl border border-border px-4 py-3 text-sm font-semibold"><CameraOff size={16} /> Arrêter la caméra</button>
            )}
          </div>
          {cameraError && <p className="px-4 pb-4 text-xs text-amber-700">{cameraError}</p>}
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
          <div className={`mt-4 rounded-2xl border p-5 ${resultColor}`}>
            <div className="flex items-center gap-2">
              {result.result === "accepted" ? <CheckCircle2 size={21} /> : <XCircle size={21} />}
              <h2 className="text-lg font-semibold">
                {result.result === "accepted" ? "Entrée autorisée" :
                  result.result === "already_used" ? "Billet déjà utilisé" :
                  result.result === "invalidated" ? "Billet annulé ou remboursé" : "Billet introuvable"}
              </h2>
            </div>
            {result.holder_name && <p className="mt-3 text-sm font-medium">{result.holder_name}</p>}
            {result.ticket_code && <p className="mt-1 text-xs">Code : {result.ticket_code}</p>}
            {result.checked_in_at && <p className="mt-1 text-xs">Premier passage : {new Date(result.checked_in_at).toLocaleString("fr-GA")}</p>}
          </div>
        )}
        <p className="mt-5 text-center text-[11px] text-muted">Une connexion Internet est nécessaire pour confirmer chaque entrée en temps réel.</p>
      </div>
    </main>
  );
}
