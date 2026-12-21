"use client";

import Link from "next/link";
import { usePathname } from "next/navigation";
import {
  Activity, BarChart3, Bot, CalendarDays, ContactRound, MessagesSquare, Package,
} from "lucide-react";
import styles from "../../app/mobile-responsive.module.css";

const NAV_ITEMS = [
  { href: "/commerce", label: "Clients", description: "Fiches clients et historique", icon: ContactRound, exact: true },
  { href: "/commerce/catalogue", label: "Catalogue", description: "Produits et prestations", icon: Package },
  { href: "/commerce/operations", label: "Opérations", description: "Ventes, paiements et reçus", icon: Activity },
  { href: "/commerce/billetterie", label: "Billetterie", description: "Événements, commandes et billets", icon: CalendarDays },
  { href: "/commerce/bilan-commercial", label: "Bilan commercial", description: "Indicateurs et analyse IA", icon: BarChart3 },
  { href: "/commerce/demandes", label: "Demandes Assistant", description: "Demandes automatisées reçues", icon: Bot },
];

export default function CommerceNavigation() {
  const pathname = usePathname();
  const ticketingEventPath = pathname.startsWith("/commerce/billetterie/")
    && pathname.slice("/commerce/billetterie/".length).length > 0
    && !pathname.slice("/commerce/billetterie/".length).includes("/");
  const responsiveTarget = pathname === "/commerce/operations" || ticketingEventPath;

  return (
    <div className={`border-b border-border bg-surface ${responsiveTarget ? styles.commerceNavigationResponsive : ""}`}>
      <div className="mx-auto max-w-7xl px-4 pt-4 sm:px-6 lg:px-8">
        <div className="flex flex-wrap items-end justify-between gap-3">
          <div>
            <p className="text-[10px] font-semibold uppercase tracking-[0.18em] text-muted">Espace professionnel</p>
            <p className="mt-1 text-lg font-semibold tracking-tight">ORIA Activité</p>
            <p className="mt-1 text-xs text-muted">Gestion commerciale, opérations et résultats. ORIA Assistant reste un module complémentaire.</p>
          </div>
          <Link href="/assistant" className="inline-flex items-center gap-2 rounded-xl border border-border px-3 py-2 text-[11px] font-semibold hover:bg-surface-secondary">
            <MessagesSquare size={14} /> ORIA Assistant
          </Link>
        </div>
        <nav aria-label="Navigation ORIA Activité" className="mt-4 -mb-px flex gap-1 overflow-x-auto">
          {NAV_ITEMS.map(item => {
            const active = item.exact ? pathname === item.href : pathname === item.href || pathname.startsWith(item.href + "/");
            const Icon = item.icon;
            return (
              <Link
                key={item.href}
                href={item.href}
                title={item.description}
                aria-current={active ? "page" : undefined}
                className={`flex shrink-0 items-center gap-2 border-b-2 px-3 py-3 text-xs font-semibold transition ${active ? "border-foreground text-foreground" : "border-transparent text-muted hover:text-foreground"}`}
              >
                <Icon size={15} />
                {item.label}
              </Link>
            );
          })}
        </nav>
      </div>
    </div>
  );
}
