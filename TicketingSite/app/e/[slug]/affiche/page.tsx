"use client";

import Link from "next/link";
import { useEffect, useRef, useState, type ChangeEvent, type PointerEvent } from "react";
import { useParams } from "next/navigation";
import QRCode from "qrcode";
import { ArrowLeft, Download, FileImage, LoaderCircle, Printer, QrCode, RotateCcw, Ticket, Upload } from "lucide-react";
import { PublicEvent, publicApi } from "@/lib/api";

type PosterPreset = "story" | "social" | "a4" | "a3";
type QrPosition = { x: number; y: number };

const PRESETS: Record<PosterPreset, { label: string; width: number; height: number }> = {
  story: { label: "Story · 1080 × 1920", width: 1080, height: 1920 },
  social: { label: "Réseaux sociaux · 1080 × 1350", width: 1080, height: 1350 },
  a4: { label: "Impression A4 · 2480 × 3508", width: 2480, height: 3508 },
  a3: { label: "Impression A3 · 3508 × 4961", width: 3508, height: 4961 }
};

const MAX_POSTER_BYTES = 20 * 1024 * 1024;
const ALLOWED_POSTER_TYPES = new Set(["image/jpeg", "image/png", "image/webp"]);

function loadImage(source: string, useCors: boolean) {
  return new Promise<HTMLImageElement>((resolve, reject) => {
    const image = new Image();
    if (useCors) image.crossOrigin = "anonymous";
    image.onload = () => resolve(image);
    image.onerror = () => reject(new Error("Impossible de lire cette image. Essayez un fichier JPG, PNG ou WebP."));
    image.src = source;
  });
}

function drawCover(ctx: CanvasRenderingContext2D, image: HTMLImageElement, width: number, height: number) {
  const scale = Math.max(width / image.width, height / image.height);
  const cropWidth = width / scale;
  const cropHeight = height / scale;
  ctx.drawImage(image, (image.width - cropWidth) / 2, (image.height - cropHeight) / 2, cropWidth, cropHeight, 0, 0, width, height);
}

function clamp(value: number, min: number, max: number) {
  return Math.min(max, Math.max(min, value));
}

export default function EventPosterPage() {
  const params = useParams<{ slug: string }>();
  const slug = params.slug;
  const canvasRef = useRef<HTMLCanvasElement>(null);
  const fileInputRef = useRef<HTMLInputElement>(null);
  const draggingQr = useRef(false);
  const [event, setEvent] = useState<PublicEvent | null>(null);
  const [loading, setLoading] = useState(true);
  const [rendering, setRendering] = useState(false);
  const [error, setError] = useState("");
  const [siteOrigin, setSiteOrigin] = useState("");
  const [preset, setPreset] = useState<PosterPreset>("story");
  const [qrDataUrl, setQrDataUrl] = useState("");
  const [qrSvg, setQrSvg] = useState("");
  const [customPosterUrl, setCustomPosterUrl] = useState("");
  const [customPosterName, setCustomPosterName] = useState("");
  const [qrSize, setQrSize] = useState(23);
  const [qrPosition, setQrPosition] = useState<QrPosition>({ x: 0.79, y: 0.79 });
  const [qrPreviewPosition, setQrPreviewPosition] = useState<QrPosition>({ x: 0.79, y: 0.79 });
  const publicUrl = siteOrigin ? siteOrigin + "/e/" + slug : "";
  const dimensions = PRESETS[preset];
  const posterSource = customPosterUrl || event?.banner_url || "";
  const halfQrX = qrSize / 200;
  const halfQrY = halfQrX * dimensions.width / dimensions.height;

  useEffect(() => { setSiteOrigin(window.location.origin); }, []);

  useEffect(() => {
    let active = true;
    publicApi<{ event: PublicEvent }>("/public/commerce/events/" + encodeURIComponent(slug))
      .then((payload) => { if (active) setEvent(payload.event); })
      .catch((err) => { if (active) setError(err instanceof Error ? err.message : "Événement introuvable."); })
      .finally(() => { if (active) setLoading(false); });
    return () => { active = false; };
  }, [slug]);

  useEffect(() => {
    if (!customPosterUrl.startsWith("blob:")) return;
    return () => URL.revokeObjectURL(customPosterUrl);
  }, [customPosterUrl]);

  useEffect(() => {
    if (!publicUrl) return;
    let active = true;
    Promise.all([
      QRCode.toDataURL(publicUrl, { errorCorrectionLevel: "H", margin: 2, width: 1200, color: { dark: "#241b22", light: "#ffffff" } }),
      QRCode.toString(publicUrl, { type: "svg", errorCorrectionLevel: "H", margin: 2, color: { dark: "#241b22", light: "#ffffff" } })
    ]).then(([dataUrl, svg]) => {
      if (!active) return;
      setQrDataUrl(dataUrl);
      setQrSvg(svg);
    }).catch((err) => {
      if (active) setError(err instanceof Error ? err.message : "Impossible de générer le QR code.");
    });
    return () => { active = false; };
  }, [publicUrl]);

  useEffect(() => {
    const canvasElement = canvasRef.current;
    if (!event || !canvasElement) return;
    let active = true;
    const canvasContext = canvasElement.getContext("2d");
    if (!canvasContext) return;
    const targetCanvas = canvasElement as HTMLCanvasElement;
    const targetContext = canvasContext as CanvasRenderingContext2D;

    async function render() {
      setRendering(true);
      setError("");
      try {
        const width = dimensions.width;
        const height = dimensions.height;
        targetCanvas.width = width;
        targetCanvas.height = height;
        targetContext.fillStyle = "#f3ece2";
        targetContext.fillRect(0, 0, width, height);

        if (posterSource) {
          const image = await loadImage(posterSource, !posterSource.startsWith("blob:"));
          if (!active) return;
          drawCover(targetContext, image, width, height);
        }

        if (qrDataUrl) {
          const qrImage = await loadImage(qrDataUrl, false);
          if (!active) return;
          const cardSize = width * (qrSize / 100);
          const padding = cardSize * 0.065;
          const codeSize = cardSize - padding * 2;
          const cardX = clamp(qrPosition.x * width - cardSize / 2, 0, width - cardSize);
          const cardY = clamp(qrPosition.y * height - cardSize / 2, 0, height - cardSize);
          targetContext.fillStyle = "#ffffff";
          targetContext.fillRect(cardX, cardY, cardSize, cardSize);
          targetContext.drawImage(qrImage, cardX + padding, cardY + padding, codeSize, codeSize);
        }
      } catch (err) {
        if (active) setError(err instanceof Error ? err.message : "Impossible de préparer l'affiche.");
      } finally {
        if (active) setRendering(false);
      }
    }

    void render();
    return () => { active = false; };
  }, [event, posterSource, dimensions.width, dimensions.height, qrDataUrl, qrPosition, qrSize]);

  function handlePosterUpload(event: ChangeEvent<HTMLInputElement>) {
    const file = event.target.files?.[0];
    if (!file) return;
    if (!ALLOWED_POSTER_TYPES.has(file.type)) {
      setError("Choisissez une image JPG, PNG ou WebP.");
      event.target.value = "";
      return;
    }
    if (file.size > MAX_POSTER_BYTES) {
      setError("L'image ne doit pas dépasser 20 Mo.");
      event.target.value = "";
      return;
    }
    setCustomPosterUrl(URL.createObjectURL(file));
    setCustomPosterName(file.name);
    setError("");
    resetQrPosition();
  }

  function restoreEventPoster() {
    setCustomPosterUrl("");
    setCustomPosterName("");
    if (fileInputRef.current) fileInputRef.current.value = "";
    setError("");
  }

  function moveQr(event: PointerEvent<HTMLDivElement>) {
    if (!draggingQr.current) return;
    const stage = event.currentTarget.parentElement;
    if (!stage) return;
    const bounds = stage.getBoundingClientRect();
    if (!bounds.width || !bounds.height) return;
    setQrPreviewPosition({
      x: clamp((event.clientX - bounds.left) / bounds.width, halfQrX, 1 - halfQrX),
      y: clamp((event.clientY - bounds.top) / bounds.height, halfQrY, 1 - halfQrY)
    });
  }

  function startQrMove(event: PointerEvent<HTMLDivElement>) {
    event.preventDefault();
    draggingQr.current = true;
    event.currentTarget.setPointerCapture(event.pointerId);
  }

  function stopQrMove(event: PointerEvent<HTMLDivElement>) {
    draggingQr.current = false;
    setQrPosition(qrPreviewPosition);
    if (event.currentTarget.hasPointerCapture(event.pointerId)) event.currentTarget.releasePointerCapture(event.pointerId);
  }

  function resetQrPosition() {
    const nextPosition = { x: 0.79, y: 0.79 };
    setQrPosition(nextPosition);
    setQrPreviewPosition(nextPosition);
  }

  function downloadPoster() {
    const canvas = canvasRef.current;
    if (!canvas || !posterSource || rendering) return;
    try {
      const anchor = document.createElement("a");
      anchor.download = (event?.slug || "evenement") + "-affiche-qr-" + preset + ".png";
      anchor.href = canvas.toDataURL("image/png");
      anchor.click();
    } catch {
      setError("Cette image ne permet pas l'export direct. Téléversez votre fichier original au format JPG, PNG ou WebP.");
    }
  }

  function downloadQr() {
    if (!qrDataUrl) return;
    const anchor = document.createElement("a");
    anchor.download = (event?.slug || "evenement") + "-qr-code.png";
    anchor.href = qrDataUrl;
    anchor.click();
  }

  function downloadQrSvg() {
    if (!qrSvg) return;
    const blob = new Blob([qrSvg], { type: "image/svg+xml;charset=utf-8" });
    const url = URL.createObjectURL(blob);
    const anchor = document.createElement("a");
    anchor.download = (event?.slug || "evenement") + "-qr-code.svg";
    anchor.href = url;
    anchor.click();
    URL.revokeObjectURL(url);
  }

  function printPoster() {
    if (!posterSource || rendering) return;
    window.print();
  }

  if (loading) return <main className="portal-loading"><LoaderCircle className="spin" size={24} /> Préparation de votre affiche…</main>;
  if (!event) return <main className="portal-loading"><p>{error || "Événement introuvable."}</p><Link href="/" className="text-link"><ArrowLeft size={16} /> Retour</Link></main>;

  return (
    <main className="portal-shell poster-shell">
      <header className="portal-header poster-controls">
        <Link href={"/organiser/evenement/" + event.id} className="back-link"><ArrowLeft size={16} /> Retour à l'événement</Link>
        <span className="brand"><span className="brand-mark"><Ticket size={18} /></span>ORIA TICKET</span>
      </header>
      <section className="portal-content">
        <div className="portal-heading poster-controls">
          <div>
            <p className="eyebrow">Promotion de votre événement</p>
            <h1>Votre affiche, votre création.</h1>
            <p>Importez votre propre visuel. Le QR code sera ajouté par-dessus, sans modifier votre affiche.</p>
          </div>
        </div>

        <div className="portal-panel poster-panel">
          <div className="poster-upload-row poster-controls">
            <div className="poster-upload-copy">
              <span className="poster-upload-icon"><FileImage size={18} /></span>
              <div>
                <strong>{customPosterName || (event.banner_url ? "Visuel de l'événement" : "Aucune affiche importée")}</strong>
                <small>JPG, PNG ou WebP · 20 Mo maximum</small>
              </div>
            </div>
            <div className="poster-upload-actions">
              <label className="button button-dark poster-upload-button">
                <Upload size={16} /> Ajouter mon affiche
                <input ref={fileInputRef} type="file" accept="image/jpeg,image/png,image/webp" onChange={handlePosterUpload} />
              </label>
              {customPosterUrl && event.banner_url && <button type="button" className="button button-light" onClick={restoreEventPoster}><RotateCcw size={15} /> Visuel initial</button>}
            </div>
          </div>

          <div className="poster-toolbar poster-controls">
            <label>Format d'export
              <select value={preset} onChange={(event) => setPreset(event.target.value as PosterPreset)}>
                {Object.entries(PRESETS).map(([key, value]) => <option value={key} key={key}>{value.label}</option>)}
              </select>
            </label>
            <span>{dimensions.width} × {dimensions.height} px</span>
          </div>

          <div className="poster-preview">
            <div className="poster-canvas-stage" style={{ aspectRatio: dimensions.width + " / " + dimensions.height }}>
              <canvas ref={canvasRef} className="poster-canvas" aria-label={"Affiche personnalisée de " + event.title} />
              {qrDataUrl && (
                <div
                  className="poster-qr-drag"
                  style={{ left: (qrPreviewPosition.x * 100) + "%", top: (qrPreviewPosition.y * 100) + "%", width: qrSize + "%" }}
                  role="group"
                  aria-label="QR code à déplacer. Utilisez les flèches du clavier pour le positionner."
                  tabIndex={0}
                  onPointerDown={startQrMove}
                  onPointerMove={moveQr}
                  onPointerUp={stopQrMove}
                  onPointerCancel={stopQrMove}
                  onKeyDown={(event) => {
                    const step = event.shiftKey ? 0.04 : 0.01;
                    let next = qrPreviewPosition;
                    if (event.key === "ArrowLeft") next = { ...next, x: clamp(next.x - step, halfQrX, 1 - halfQrX) };
                    else if (event.key === "ArrowRight") next = { ...next, x: clamp(next.x + step, halfQrX, 1 - halfQrX) };
                    else if (event.key === "ArrowUp") next = { ...next, y: clamp(next.y - step, halfQrY, 1 - halfQrY) };
                    else if (event.key === "ArrowDown") next = { ...next, y: clamp(next.y + step, halfQrY, 1 - halfQrY) };
                    else return;
                    event.preventDefault();
                    setQrPreviewPosition(next);
                    setQrPosition(next);
                  }}
                >
                  <img src={qrDataUrl} alt="QR code de réservation à déplacer" draggable={false} />
                </div>
              )}
            </div>
          </div>

          {!posterSource && <p className="poster-empty-note poster-controls"><FileImage size={17} /> Importez votre affiche pour préparer le fichier final.</p>}

          <div className="poster-qr-settings poster-controls">
            <div className="poster-qr-heading">
              <div><strong>Position du QR code</strong><small>Faites glisser le QR sur l'aperçu pour le placer où vous voulez.</small></div>
              <button type="button" className="button button-light" onClick={resetQrPosition}><RotateCcw size={14} /> Recentrer</button>
            </div>
            <label className="poster-size-control">Taille du QR code <strong>{qrSize}%</strong>
              <input type="range" min="12" max="36" step="1" value={qrSize} onChange={(event) => setQrSize(Number(event.target.value))} />
            </label>
          </div>

          {rendering && <p className="muted-copy poster-controls"><LoaderCircle className="spin" size={16} /> Préparation de l'aperçu…</p>}
          {error && <p className="feedback error poster-controls" role="alert">{error}</p>}

          <div className="share-actions poster-controls">
            <button type="button" className="button button-dark" onClick={downloadPoster} disabled={!posterSource || rendering || !qrDataUrl}><Download size={16} /> Télécharger l'affiche PNG</button>
            <button type="button" className="button button-light" onClick={downloadQr} disabled={!qrDataUrl}><QrCode size={16} /> Télécharger le QR seul</button>
            <button type="button" className="button button-light" onClick={downloadQrSvg} disabled={!qrSvg}><QrCode size={16} /> QR vectoriel SVG</button>
            <button type="button" className="button button-light" onClick={printPoster} disabled={!posterSource || rendering}><Printer size={16} /> Imprimer</button>
          </div>
          <p className="muted-copy poster-controls">Votre fichier original n'est pas modifié. Seul le QR code est superposé dans l'export PNG. Le déplacement et la taille sont ajustables avant téléchargement.</p>
        </div>
      </section>
    </main>
  );
}
