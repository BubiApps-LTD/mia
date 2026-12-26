// SPDX-License-Identifier: AGPL-3.0-only

import { Link } from "@tanstack/react-router";

import { Button } from "@/components/ui/button";

/** The 404 page (V-36): what happened and the one way back. */
export function NotFoundPage() {
  return (
    <section className="space-y-4">
      <h1 className="text-2xl font-semibold">Page not found</h1>
      <p className="text-muted-foreground">This page doesn&apos;t exist or was moved.</p>
      <Button asChild>
        <Link to="/projects">Go to projects</Link>
      </Button>
    </section>
  );
}
