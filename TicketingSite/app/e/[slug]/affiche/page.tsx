"use client";

import Link from "next/link";
import { useEffect, useRef, useState } from "react";
import { useParams } from "next/navigation";
import QRCode from "qrcode";
import { ArrowLeft, Download, LoaderCircle, Printer, QrCode, Ticket } from "lucide-react";
import { PublicEvent, formatDate, publicApi } from "@/lib/api";

type PosterPreset = "story" | "social" | "a4" | "a3";

const PRESETS: Record<PosterPreset, { label: string; width: number; height: number }> = {
  story: { label: "Story · 1080 × 1920", width: 1080, height: 1920 },
  social: { label: "Réseaux sociaux · 1080 × 1350", width: 1080, height: 1350 },
  a4: { label: "Impression A4 · 2480 × 3508", width: 2480, height: 3508 },
  a3: { label: "Impression A3 · 3508 × 4961", width: 3508, height: 4961 }
};

export default function EventPosterPage() {
  const params = useParams<{ slug: string }>();
  const slug = params.slug;
  const canvasRef = useRef<HTMLCanvasElement>(null);
  const [event, setEvent] = useState<PublicEvent | null>(null);
  const [loading, setLoading] = useState(true);
  const [rendering, setRendering] = useState(false);
  const [error, setError] = useState("");
  const [siteOrigin, setSiteOrigin] = useState("");
  const [preset, setPreset] = useState<PosterPreset>("story");
  const [qrDataUrl, setQrDataUrl] = useState("");
  const [qrSvg, setQrSvg] = useState("");
  const publicUrl = siteOrigin ? siteOrigin + "/e/" + slug : "";
  const dimensions = PRESETS[preset];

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
    if (!event || !canvasRef.current || !publicUrl) return;
    let active = true;
    const canvas = canvasRef.current;
    const ctx = canvas.getContext("2d");
    if (!ctx) return;
    setRendering(true);

    const render = async () => {
      try {
        const width = dimensions.width;
        const height = dimensions.height;
        canvas.width = width;
        canvas.height = height;

        const drawBackground = () => {
          const gradient = ctx.createLinearGradient(0, 0, width, height);
          gradient.addColorStop(0, "#171717");
          gradient.addColorStop(1, "#39332f");
          ctx.fillStyle = gradient;
          ctx.fillRect(0, 0, width, height);
        };
        drawBackground();

        if (event.banner_url) {
          try {
            const image = new Image();
            image.crossOrigin = "anonymous";
            image.src = event.banner_url;
            await new Promise<void>((resolve, reject) => {
              image.onload = () => resolve();
              image.onerror = () => reject(new Error("Image indisponible"));
            });
            if (!active) return;
            const scale = Math.max(width / image.width, height / image.height);
            const cropW = width / scale;
            const cropH = height / scale;
            ctx.drawImage(image, (image.width - cropW) / 2, (image.height - cropH) / 2, cropW, cropH, 0, 0, width, height);
            ctx.fillStyle = "rgba(0,0,0,.62)";
            ctx.fillRect(0, 0, width, height);
          } catch {
            drawBackground();
          }
        }
        if (!active) return;

        const center = width / 2;
        const titleSize = Math.min(width * 0.062, 142);
        const bodySize = Math.min(width * 0.027, 62);
        ctx.fillStyle = "#ffffff";
        ctx.textAlign = "center";
        ctx.textBaseline = "middle";

        ctx.font = "800 " + Math.min(width * 0.031, 72) + "px Arial";
        ctx.fillText("ORIA TICKET", center, height * 0.085);

        ctx.font = "900 " + titleSize + "px Arial";
        const maxTitleWidth = width * 0.86;
        const titleWords = event.title.split(/\s+/);
        const titleLines: string[] = [];
        let currentLine = "";
        for (const word of titleWords) {
          const candidate = currentLine ? currentLine + " " + word : word;
          if (currentLine && ctx.measureText(candidate).width > maxTitleWidth) {
            titleLines.push(currentLine);
            currentLine = word;
          } else {
            currentLine = candidate;
          }
        }
        if (currentLine) titleLines.push(currentLine);
        const visibleTitleLines = titleLines.slice(0, 2);
        if (titleLines.length > 2) {
          const last = visibleTitleLines[1] || "";
          visibleTitleLines[1] = last.length > 3 ? last.slice(0, -1) + "…" : last + "…";
        }
        const titleLineHeight = titleSize * 1.16;
        const titleStartY = height * 0.225 - ((visibleTitleLines.length - 1) * titleLineHeight) / 2;
        visibleTitleLines.forEach((line, index) => {
          ctx.fillText(line, center, titleStartY + index * titleLineHeight, maxTitleWidth);
        });

        ctx.font = "600 " + bodySize + "px Arial";
        ctx.fillText(formatDate(event.starts_at, false), center, height * 0.325, width * 0.88);
        ctx.font = "500 " + Math.min(width * 0.024, 54) + "px Arial";
        ctx.fillText(event.venue, center, height * 0.385, width * 0.88);

        const qr = await QRCode.toDataURL(publicUrl, {
          errorCorrectionLevel: "H",
          margin: 2,
          width: 1200,
          color: { dark: "#111111", light: "#ffffff" }
        });
        if (!active) return;
        setQrDataUrl(qr);

        const qrImage = new Image();
        qrImage.src = qr;
        await new Promise<void>((resolve) => {
          qrImage.onload = () => resolve();
          qrImage.onerror = () => resolve();
        });
        if (!active) return;

        const qrSvgContent = await QRCode.toString(publicUrl, { type: "svg", errorCorrectionLevel: "H", margin: 2, color: { dark: "#111111", light: "#ffffff" } });
        if (!active) return;
        setQrSvg(qrSvgContent);

        const qrSize = Math.min(width * 0.42, height * 0.29);
        const padding = qrSize * 0.105;
        const cardWidth = qrSize + padding * 2;
        const cardHeight = qrSize + padding * 2 + bodySize * 2.25;
        const cardX = center - cardWidth / 2;
        const cardY = height * 0.475;
        ctx.fillStyle = "#ffffff";
        ctx.fillRect(cardX, cardY, cardWidth, cardHeight);
        ctx.drawImage(qrImage, center - qrSize / 2, cardY + padding, qrSize, qrSize);

        ctx.fillStyle = "#171717";
        ctx.font = "900 " + Math.min(width * 0.027, 62) + "px Arial";
        ctx.fillText("SCANNEZ POUR ACHETER", center, cardY + padding + qrSize + bodySize * 0.7, cardWidth - padding);
        ctx.font = "500 " + Math.min(width * 0.016, 36) + "px Arial";
        ctx.fillText(publicUrl.replace(/^https?:\/\//, ""), center, cardY + padding + qrSize + bodySize * 1.6, cardWidth - padding * 0.8);

        ctx.fillStyle = "#ffffff";
        ctx.font = "700 " + Math.min(width * 0.019, 44) + "px Arial";
        ctx.fillText("VOTRE ÉVÉNEMENT. VOTRE BILLET.", center, height * 0.965, width * 0.9);
      } catch (err) {
        if (active) setError(err instanceof Error ? err.message : "Impossible de générer cette affiche.");
      } finally {
        if (active) setRendering(false);
      }
    };

    void render();
    return () => { active = false; };
  }, [event, publicUrl, dimensions.width, dimensions.height]);

  function downloadPoster() {
    const canvas = canvasRef.current;
    if (!canvas) return;
    const anchor = document.createElement("a");
    anchor.download = (event?.slug || "evenement") + "-affiche-" + preset + ".png";
    anchor.href = canvas.toDataURL("image/png");
    anchor.click();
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

  if (loading) return <main className="portal-loading"><LoaderCircle className="spin" size={24} /> Préparation de votre affiche…</main>;
  if (!event) return <main className="portal-loading"><p>{error || "Événement introuvable."}</p><Link href="/" className="text-link"><ArrowLeft size={16} /> Retour</Link></main>;

  return (
    <main className="portal-shell poster-shell">
      <header className="portal-header poster-controls">
        <Link href={"/e/" + slug} className="back-link"><ArrowLeft size={16} /> Retour à l'événement</Link>
        <span className="brand"><span className="brand-mark"><Ticket size={18} /></span>ORIA TICKET</span>
      </header>
      <section className="portal-content">
        <div className="portal-heading poster-controls">
          <div><p className="eyebrow">Promotion de votre événement</p><h1>Votre affiche avec QR code.</h1><p>Choisissez un format pour les réseaux sociaux ou pour imprimer. Le QR code ouvre directement la page d'achat.</p></div>
        </div>
        <div className="portal-panel poster-panel">
          <div className="poster-toolbar poster-controls">
            <label>Format de l'affiche
              <select value={preset} onChange={(event) => setPreset(event.target.value as PosterPreset)}>
                {Object.entries(PRESETS).map(([key, value]) => <option value={key} key={key}>{value.label}</option>)}
              </select>
            </label>
            <span>{dimensions.width} × {dimensions.height} px</span>
          </div>
          <div className="poster-preview">
            <canvas ref={canvasRef} className="poster-canvas" aria-label={"Affiche QR de " + event.title} />
          </div>
          {rendering && <p className="muted-copy poster-controls"><LoaderCircle className="spin" size={16} /> Génération de l'affiche…</p>}
          {error && <p className="feedback error poster-controls">{error}</p>}
          <div className="share-actions poster-controls">
            <button type="button" className="button button-dark" onClick={downloadPoster} disabled={rendering}><Download size={16} /> Télécharger l'affiche PNG</button>
            <button type="button" className="button button-light" onClick={downloadQr} disabled={rendering || !qrDataUrl}><QrCode size={16} /> Télécharger le QR seul</button>
            <button type="button" className="button button-light" onClick={downloadQrSvg} disabled={rendering || !qrSvg}><QrCode size={16} /> QR vectoriel SVG</button>
            <button type="button" className="button button-light" onClick={() => window.print()} disabled={rendering}><Printer size={16} /> Imprimer</button>
          </div>
          <p className="muted-copy poster-controls">Affiche haute résolution avec QR code à contraste élevé. Pour une impression A4/A3, choisissez le format correspondant avant de lancer l'impression.</p>
        </div>
      </section>
    </main>
  );
}
