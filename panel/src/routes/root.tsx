// SPDX-License-Identifier: AGPL-3.0-only

import { Outlet } from "@tanstack/react-router";

/** The document root: the skip link, then the shell (signed in) or the outer frame (login, setup). */
export function RootLayout() {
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
    </>
  );
}
