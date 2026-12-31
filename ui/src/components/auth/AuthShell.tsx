// Shared auth shell, used by BOTH the Stack Auth handler
// (/handler/[...stack], cloud) and the local/OSS auth pages (/auth/login,
// /auth/signup). A single centred column: the AfriVoiceAgents logo above a
// card that wraps the auth form (`children`). The column scrolls and stays
// centred so tall (sign-up) forms never clip on short viewports. Palette is
// the app's blacks/greys with one brand CTA accent.

import type { ReactNode } from "react";

import { BrandLogo } from "@/components/BrandLogo";

export function AuthShell({ children }: { children: ReactNode }) {
  return (
    <div className="bg-background">
      <main className="flex min-h-screen flex-col overflow-y-auto">
        <div className="flex min-h-full flex-col items-center justify-center gap-8 p-6 sm:p-10">
          <BrandLogo className="h-10" />
          <div className="w-full max-w-md rounded-2xl border border-border/60 bg-card p-6 shadow-lg sm:p-8">
            {children}
          </div>
        </div>
      </main>
    </div>
  );
}
