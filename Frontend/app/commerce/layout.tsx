import type { ReactNode } from "react";
import CommerceNavigation from "@/components/commerce/CommerceNavigation";

export default function CommerceLayout({ children }: { children: ReactNode }) {
  return (
    <div className="min-h-screen bg-background text-foreground">
      <CommerceNavigation />
      {children}
    </div>
  );
}
