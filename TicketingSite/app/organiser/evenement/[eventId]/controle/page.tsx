"use client";

import Link from "next/link";
import { useCallback, useEffect, useMemo, useRef, useState } from "react";
import type { FormEvent } from "react";
import { useParams, useRouter } from "next/navigation";
import { ArrowLeft, Camera, CameraOff, CheckCircle2, LoaderCircle, ScanLine, XCircle } from "lucide-react";
import jsQR from "jsqr";
import { organiserApi } from "@/lib/organiser-api";
import { createClient } from "@/lib/supabase";

type ScanResult = {
  result: "accepted" | "already_used" | "invalid" | "invalidated";
  ticket_code?: string;
  holder_name?: string;
  checked_in_at?: string;
  status?: string;
};

const resultText: Record<ScanResult["result"], string> = {
  accepted: "Entrée validée",
  already_used: "Ce billet a déjà été utilisé",
  invalid: "Billet invalide ou introuvable",
  invalidated: "Ce billet a été invalidé"
};

export default function TicketCheckinPage() {
  const params = useParams<{ eventId: string }>();
  const eventId = params.eventId;
  const router = useRouter();
  const supabase = useMemo(() => createClient(), []);
  const videoRef = useRef<HTMLVideoElement | null>(null);
  const canvasRef = useRef<HTMLCanvasElement | null>(null);
  const streamRef = useRef<MediaStream | null>(null);
  const frameRef = useRef<number | null>(null);
  const busyRef = useRef(false);
  const lastFrameRef = useRef(0);
  const lastCodeRef = useRef("");
  const lastSeenRef = useRef(0);
  const [cameraActive, setCameraActive] = useState(false);
  const [cameraError, setCameraError] = useState("");
  const [manualCode, setManualCode] = useState("");
  const [scanning, setScanning] = useState(false);
  const [result, setResult] = useState<ScanResult | null>(null);
  const [error, setError] = useState("");

  const stopCamera = useCallback(() => {
    if (frameRef.current !== null) cancelAnimationFrame(frameRef.current);
    frameRef.current = null;
    streamRef.current?.getTracks().forEach((track) => track.stop());
    streamRef.current = null;
    if (videoRef.current) videoRef.current.srcObject = null;
    setCameraActive(false);
  }, []);

  const verify = useCallback(async (rawCode: string) => {
    const code = rawCode.trim();
    if (!code || busyRef.current) return;
    busyRef.current = true;
    setScanning(true);
    setError("");
    setResult(null);
    try {
      const payload = await organiserApi<ScanResult>("/commerce/events/" + eventId + "/check-in", {
        method: "POST",
        body: JSON.stringify({ qr_token: code })
      });
      setResult(payload);
      setManualCode("");
    } catch (err) {
      setError(err instanceof Error ? err.message : "Impossible de vérifier ce billet.");
    } finally {
      busyRef.current = false;
      setScanning(false);
    }
  }, [eventId]);

  const startCamera = useCallback(async () => {
    setCameraError("");
    setError("");
    if (!window.isSecureContext) {
      setCameraError("La caméra nécessite une adresse HTTPS sécurisée.");
      return;
    }
    if (!navigator.mediaDevices?.getUserMedia) {
      setCameraError("La caméra n'est pas disponible dans ce navigateur. Utilisez la saisie manuelle du code.");
      return;
    }
    try {
      const stream = await navigator.mediaDevices.getUserMedia({
        video: { facingMode: { ideal: "environment" }, width: { ideal: 1280 }, height: { ideal: 720 } },
        audio: false
      });
      streamRef.current = stream;
      const video = videoRef.current;
      if (!video) {
        stream.getTracks().forEach((track) => track.stop());
        streamRef.current = null;
        return;
      }
      video.srcObject = stream;
      video.muted = true;
      video.playsInline = true;
      await video.play();
      const canvas = canvasRef.current || document.createElement("canvas");
      canvasRef.current = canvas;
      const context = canvas.getContext("2d", { willReadFrequently: true });
      if (!context) throw new Error("Lecteur QR indisponible.");

      setCameraActive(true);
      const scanFrame = () => {
        const activeVideo = videoRef.current;
        if (!activeVideo || !streamRef.current) return;
        const now = Date.now();
        if (!busyRef.current && activeVideo.readyState >= HTMLMediaElement.HAVE_CURRENT_DATA && now - lastFrameRef.current > 130) {
          lastFrameRef.current = now;
          const sourceWidth = activeVideo.videoWidth;
          const sourceHeight = activeVideo.videoHeight;
          if (sourceWidth > 0 && sourceHeight > 0) {
            const scale = Math.min(1, 960 / Math.max(sourceWidth, sourceHeight));
            const width = Math.max(1, Math.round(sourceWidth * scale));
            const height = Math.max(1, Math.round(sourceHeight * scale));
            if (canvas.width !== width || canvas.height !== height) {
              canvas.width = width;
              canvas.height = height;
            }
            context.drawImage(activeVideo, 0, 0, width, height);
            const frame = context.getImageData(0, 0, width, height);
            const decoded = jsQR(frame.data, frame.width, frame.height, { inversionAttempts: "attemptBoth" });
            const value = decoded?.data?.trim() || "";
            if (value && value !== lastCodeRef.current) {
              lastCodeRef.current = value;
              lastSeenRef.current = now;
              void verify(value);
            } else if (value) {
              lastSeenRef.current = now;
            } else if (lastCodeRef.current && now - lastSeenRef.current > 1000) {
              lastCodeRef.current = "";
              lastSeenRef.current = 0;
            }
          }
        }
        frameRef.current = requestAnimationFrame(scanFrame);
      };
      frameRef.current = requestAnimationFrame(scanFrame);
    } catch (err) {
      stopCamera();
      setCameraError(err instanceof Error ? err.message : "Impossible d'accéder à la caméra.");
    }
  }, [stopCamera, verify]);

  useEffect(() => {
    let active = true;
    void supabase.auth.getSession().then(({ data: { session } }) => {
      if (active && !session) router.replace("/organiser/connexion");
    });
    return () => {
      active = false;
      stopCamera();
    };
  }, [router, stopCamera, supabase]);

  function submitManual(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    void verify(manualCode);
  }

  return (
    <main className="portal-shell">
      <header className="portal-header">
        <Link href={"/organiser/evenement/" + eventId} className="back-link"><ArrowLeft size={15} /> Retour à l'événement</Link>
        <span className="brand"><span className="brand-mark"><ScanLine size={18} /></span><span>CONTRÔLE<span className="brand-dot">.</span></span></span>
      </header>
      <div className="scanner-content">
        <div className="portal-heading"><div><p className="eyebrow"><span className="eyebrow-line" /> Contrôle des entrées</p><h1>Scanner les billets.</h1><p>Chaque QR code est vérifié auprès du serveur. Un billet déjà contrôlé ne peut pas être réutilisé.</p></div></div>

        <section className="scanner-panel">
          <div className="scanner-viewport">
            <video ref={videoRef} autoPlay muted playsInline />
            {!cameraActive && <div className="scanner-placeholder"><ScanLine size={54} /><strong>Caméra inactive</strong><span>Activez la caméra pour lire le QR code du billet.</span></div>}
            {cameraActive && <div className="scanner-frame"><span /><span /><span /><span /></div>}
          </div>
          <div className="scanner-controls">
            {!cameraActive ? (
              <button type="button" className="button button-dark full-button" onClick={startCamera}><Camera size={17} /> Activer la caméra</button>
            ) : (
              <button type="button" className="button button-light full-button" onClick={stopCamera}><CameraOff size={17} /> Désactiver la caméra</button>
            )}
            {cameraError && <div className="feedback error">{cameraError}</div>}
            {error && <div className="feedback error" role="alert">{error}</div>}
            {scanning && <div className="scanner-wait"><LoaderCircle className="spin" size={17} /> Vérification du billet…</div>}
            {result && (
              <div className={"scan-result " + (result.result === "accepted" ? "accepted" : "denied")}>
                <span>{result.result === "accepted" ? <CheckCircle2 size={25} /> : <XCircle size={25} />}</span>
                <div><strong>{resultText[result.result]}</strong><small>{result.holder_name || "Aucun participant associé"}{result.ticket_code ? " · " + result.ticket_code : ""}</small></div>
              </div>
            )}
            <div className="manual-divider"><span>OU SAISIR LE CODE DU BILLET</span></div>
            <form className="manual-code-form" onSubmit={submitManual}>
              <input value={manualCode} onChange={(event) => setManualCode(event.target.value)} placeholder="Code QR ou jeton du billet" autoComplete="off" />
              <button className="button button-dark" type="submit" disabled={scanning || !manualCode.trim()}>{scanning ? <LoaderCircle className="spin" size={16} /> : <ScanLine size={16} />} Vérifier</button>
            </form>
          </div>
        </section>
      </div>
    </main>
  );
}