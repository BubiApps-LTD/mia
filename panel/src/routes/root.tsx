// SPDX-License-Identifier: AGPL-3.0-only

import { Outlet, useRouterState } from "@tanstack/react-router";
import { useEffect } from "react";

import { dismissStaleConfirmations, TOAST_DURATION_MS } from "@/api/confirmations";
import { Toaster } from "@/components/ui/sonner";

/**
 * The document root: the skip link, then the shell (signed in) or the outer frame (login, setup), and
 * the one toast region (bottom-right, 4 s, paused on hover; P13.13). One toast at a time, and a route
 * or wizard-step change (the step is in the URL) dismisses the toasts of the screen left (V-21).
 */
export function RootLayout() {
  const href = useRouterState({ select: (state) => state.location.href });
  useEffect(() => {
    dismissStaleConfirmations();
  }, [href]);
  return (
    <>
      {/* First stop for keyboard users: jump past the navigation to the page content. */}
      <a
        href="#main"
        className="sr-only rounded-md bg-primary px-3 py-2 text-primary-foreground focus:not-sr-only focus:fixed focus:top-2 focus:left-2 focus:z-50 focus-visible:ring-2 focus-visible:ring-ring focus-visible:outline-none"
      >
        Skip to main content
      </a>
      <Outlet />
      <Toaster position="bottom-right" duration={TOAST_DURATION_MS} visibleToasts={1} />
    </>
  );
}
