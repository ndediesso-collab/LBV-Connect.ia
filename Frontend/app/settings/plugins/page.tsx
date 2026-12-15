"use client";

import Link from "next/link";
import { useEffect, useState } from "react";
import { ArrowLeft, ChevronRight, PlugZap, ShieldCheck } from "lucide-react";

function getLanguage(): "fr" | "en" {
  if (typeof window === "undefined") return "fr";
  return window.localStorage.getItem("oria_language") === "en" ? "en" : "fr";
}

export default function OriaPluginsSettingsPage() {
  const [language, setLanguage] = useState<"fr" | "en">("fr");

  useEffect(() => {
    setLanguage(getLanguage());
  }, []);

  const fr = language === "fr";

  return (
    <main className="min-h-dvh bg-background text-foreground oria-page-enter">
      <header className="border-b border-border/65 bg-background/95 backdrop-blur-md">
        <div className="mx-auto flex h-16 w-full max-w-5xl items-center px-5 sm:px-8">
          <Link
            href="/settings"
            className="inline-flex items-center gap-2 rounded-xl px-2.5 py-2 text-sm text-muted-strong transition hover:bg-surface-secondary"
          >
            <ArrowLeft size={17} />
            {fr ? "Paramètres" : "Settings"}
          </Link>
        </div>
      </header>

      <section className="mx-auto w-full max-w-3xl px-5 py-10 sm:px-8 sm:py-16">
        <p className="text-[11px] font-semibold tracking-[0.16em] text-muted">
          {fr ? "CONNEXIONS EXTERNES" : "EXTERNAL CONNECTIONS"}
        </p>
        <h1 className="mt-2 text-3xl font-semibold tracking-[-0.035em] sm:text-4xl">
          Plugins ORIA
        </h1>
        <p className="mt-2 max-w-2xl text-sm leading-7 text-muted">
          {fr
            ? "Un seul espace pour connecter vos services, choisir ce qu'ORIA peut consulter et gérer vos autorisations."
            : "One place to connect services, choose what ORIA can access, and manage permissions."}
        </p>

        <div className="mt-7 flex items-start gap-3 rounded-2xl border border-border/75 bg-surface-secondary/50 p-4">
          <ShieldCheck size={19} className="mt-0.5 shrink-0 text-muted-strong" />
          <p className="text-xs leading-6 text-muted-strong">
            {fr
              ? "Vos identifiants restent chiffrés sur nos serveurs. Les outils connectés ne deviennent utilisables qu'après les vérifications et autorisations nécessaires."
              : "Your credentials stay encrypted on our servers. Connected tools become available only after the required checks and approvals."}
          </p>
        </div>

        <Link
          href="/settings/plugins/mcp"
          className="mt-5 flex items-center gap-4 rounded-2xl border border-border/80 bg-surface/75 p-5 shadow-sm transition hover:border-border-strong hover:bg-surface-secondary"
        >
          <span className="flex h-11 w-11 shrink-0 items-center justify-center rounded-xl border border-border/70 bg-surface-secondary">
            <PlugZap size={20} />
          </span>
          <span className="min-w-0 flex-1">
            <span className="block text-sm font-semibold">
              {fr ? "Gérer les serveurs MCP" : "Manage MCP servers"}
            </span>
            <span className="mt-1 block text-xs leading-5 text-muted">
              {fr
                ? "Connectez un service, testez-le, puis choisissez les outils qu'ORIA est autorisée à utiliser."
                : "Connect a service, test it, then choose which tools ORIA is allowed to use."}
            </span>
          </span>
          <ChevronRight size={18} className="shrink-0 text-muted" />
        </Link>
      </section>
    </main>
  );
}
