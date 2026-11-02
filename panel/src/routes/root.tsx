// SPDX-License-Identifier: AGPL-3.0-only

import { Outlet } from "@tanstack/react-router";

import { SignOutButton } from "@/components/sign-out-button";
import { ThemeSelect } from "@/theme/theme-select";

export function RootLayout() {
  return (
    <div className="min-h-screen">
      {/* First stop for keyboard users: jump past the header to the page content. */}
      <a
        href="#main"
        className="sr-only rounded-md bg-primary px-3 py-2 text-primary-foreground focus:not-sr-only focus:fixed focus:top-2 focus:left-2 focus:z-50 focus-visible:ring-2 focus-visible:ring-ring focus-visible:outline-none"
      >
        Skip to main content
      </a>
      <header className="mx-auto flex max-w-5xl items-center justify-end gap-4 px-6 pt-4">
        <ThemeSelect />
        <SignOutButton />
      </header>
      <main id="main" tabIndex={-1} className="mx-auto max-w-5xl p-6 focus:outline-none">
        <Outlet />
      </main>
    </div>
  );
}
