// SPDX-License-Identifier: AGPL-3.0-only

import { Link } from "@tanstack/react-router";

import { Button } from "@/components/ui/button";

export function NotFoundPage() {
  return (
    <section className="space-y-4">
      <h1 className="text-2xl font-semibold">Page not found</h1>
      <Button asChild variant="outline">
        <Link to="/">Go to projects</Link>
      </Button>
    </section>
  );
}
