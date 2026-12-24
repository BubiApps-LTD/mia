// SPDX-License-Identifier: AGPL-3.0-only

import type { ReactNode } from "react";
import type { SettingsState } from "@/api/client";
import { useSettings } from "@/api/queries";
import { QueryState } from "@/components/states";
import { ErrorText } from "@/components/form";

export function Section({
  title,
  id,
  children,
}: {
  title: string;
  id?: string;
  children: ReactNode;
}) {
  return (
    <section
      id={id}
      aria-label={title}
      className="space-y-3 rounded-lg border border-border bg-card p-4 [&_form]:max-w-[30rem]"
    >
      <h2 className="text-lg font-semibold">{title}</h2>
      {children}
    </section>
  );
}

/** A saved/failed line under a form; the status is announced politely, the error as an alert. */
export function Outcome({ saved, error }: { saved: string | null; error: string | null }) {
  if (error !== null) return <ErrorText>{error}</ErrorText>;
  if (saved !== null) return <p role="status">{saved}</p>;
  return null;
}

/** Renders its children once the settings are loaded, or the error. */
export function WithSettings({ children }: { children: (state: SettingsState) => ReactNode }) {
  const settings = useSettings();
  return (
    <QueryState query={settings} label="the settings" shape="detail">
      {(state) => <div className="space-y-6">{children(state)}</div>}
    </QueryState>
  );
}
