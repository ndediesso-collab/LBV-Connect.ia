"use client";

import Link from "next/link";
import { useEffect, useMemo, useRef, useState } from "react";
import { useParams } from "next/navigation";
import QRCode from "qrcode";
import { ArrowLeft, Download, LoaderCircle, Printer, Ticket } from "lucide-react";
import { PublicEvent, formatDate, publicApi } from "@/lib/api";

export default function EventPosterPage() {
  const params = useParams<{ slug: string }>();
  const slug = params.slug;
  const canvasRef = useRef<HTMLCanvasElement>(null);
  const [event, setEvent] = useState<PublicEvent | null>(null);
  const [loading, setLoading] = useState(true);
  const [rendering, setRendering] = useState(false);
  const [error, setError] = useState("");
  const [siteOrigin, setSiteOrigin] = useState("");
  const publicUrl = siteOrigin ? siteOrigin + "/e/" + slug : "";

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
      const width = 2400;
      const height = 3000;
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
          ctx.fillStyle = "rgba(0,0,0,.58)";
          ctx.fillRect(0, 0, width, height);
        } catch { drawBackground(); }
      }
      if (!active) return;
      ctx.fillStyle = "#ffffff";
      ctx.textAlign = "center";
      ctx.font = "800 66px Arial";
      ctx.fillText("BILLETS.", width / 2, 180);
      ctx.font = "900 142px Arial";
      ctx.fillText(event.title.length > 25 ? event.title.slice(0, 25) + "…" : event.title, width / 2, 650, width - 220);
      ctx.font = "600 58px Arial";
      ctx.fillText(formatDate(event.starts_at, false), width / 2, 790);
      ctx.font = "500 52px Arial";
      ctx.fillText(event.venue, width / 2, 880, width - 180);
      const qr = await QRCode.toDataURL(publicUrl, { errorCorrectionLevel: "H", margin: 2, width: 850, color: { dark: "#111111", light: "#ffffff" } });
      if (!active) return;
      const qrImage = new Image();
      qrImage.src = qr;
      await new Promise<void>((resolve) => { qrImage.onload = () => resolve(); qrImage.onerror = () => resolve(); });
      if (!active) return;
      ctx.fillStyle = "#ffffff";
      ctx.fillRect(width / 2 - 520, 1450, 1040, 1200);
      ctx.drawImage(qrImage, width / 2 - 425, 1510, 850, 850);
      ctx.fillStyle = "#171717";
      ctx.font = "900 62px Arial";
      ctx.fillText("SCANNEZ POUR ACHETER", width / 2, 2470);
      ctx.font = "500 36px Arial";
      ctx.fillText(publicUrl.replace(/^https?:\/\//, ""), width / 2, 2560, 900);
      ctx.fillStyle = "#ffffff";
      ctx.font = "700 42px Arial";
      ctx.fillText("VOTRE ÉVÉNEMENT. VOTRE BILLET.", width / 2, 2850);
      setRendering(false);
    };
    void render();
    return () => { active = false; };
  }, [event, publicUrl]);

  function downloadPoster() {
    const canvas = canvasRef.current;
    if (!canvas) return;
    const anchor = document.createElement("a");
    anchor.download = (event?.slug || "evenement") + "-affiche-qr.png";
    anchor.href = canvas.toDataURL("image/png");
    anchor.click();
  }

  if (loading) return <main className="portal-loading"><LoaderCircle className="spin" size={24} /> Préparation de votre affiche…</main>;
  if (!event) return <main className="portal-loading"><p>{error || "Événement introuvable."}</p><Link href="/" className="text-link"><ArrowLeft size={16} /> Retour</Link></main>;

  return (
    <main className="portal-shell">
      <header className="portal-header">
        <Link href={"/e/" + slug} className="back-link"><ArrowLeft size={16} /> Retour à l'événement</Link>
        <span className="brand"><span className="brand-mark"><Ticket size={18} /></span>BILLETS.</span>
      </header>
      <section className="portal-content">
        <div className="portal-heading">
          <div><p className="eyebrow">Promotion de votre événement</p><h1>Votre affiche avec QR code.</h1><p>Un visuel prêt à partager ou à imprimer. Le QR code ouvre directement la page d'achat.</p></div>
        </div>
        <div className="portal-panel" style={{ display: "grid", gap: 18 }}>
          <div style={{ maxWidth: 520, margin: "0 auto", width: "100%" }}>
            <canvas ref={canvasRef} style={{ display: "block", width: "100%", height: "auto", borderRadius: 12 }} aria-label={"Affiche QR de " + event.title} />
          </div>
          {rendering && <p className="muted-copy"><LoaderCircle className="spin" size={16} /> Génération de l'affiche…</p>}
          {error && <p className="feedback error">{error}</p>}
          <div className="share-actions" style={{ justifyContent: "center" }}>
            <button type="button" className="button button-dark" onClick={downloadPoster} disabled={rendering}><Download size={16} /> Télécharger l'affiche PNG</button>
            <button type="button" className="button button-light" onClick={() => window.print()} disabled={rendering}><Printer size={16} /> Imprimer</button>
          </div>
          <p className="muted-copy" style={{ textAlign: "center" }}>Format haute résolution 2400 × 3000 px. Vérifiez que le QR code reste lisible après impression.</p>
        </div>
      </section>
    </main>
  );
}
