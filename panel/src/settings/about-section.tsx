// SPDX-License-Identifier: AGPL-3.0-only

import { TriangleAlert } from "lucide-react";
import type { SettingsState } from "@/api/client";
import { Alert, AlertDescription, AlertTitle } from "@/components/ui/alert";
import { LocalTime } from "@/components/local-time";
import { publishedText } from "@/connections/shared";
import { Section } from "./shared";

export function AboutSection({ state }: { state: SettingsState }) {
  const about = state.about;
  return (
    <Section title="About">
      {/* P11.29: a low open-file limit makes a lake of many pull files fail to open */}
      {about.open_file_warning ? (
        <Alert variant="warning" role="note">
          <TriangleAlert aria-hidden="true" />
          <AlertTitle>The open-file limit of this server is low.</AlertTitle>
          <AlertDescription>
            <p>{about.open_file_warning}</p>
          </AlertDescription>
        </Alert>
      ) : null}
      <dl className="grid grid-cols-[max-content_1fr] gap-x-4 gap-y-1 text-sm">
        <dt className="text-muted-foreground">Version</dt>
        <dd>
          {about.name} {about.version}
        </dd>
        <dt className="text-muted-foreground">License</dt>
        <dd>{about.license}</dd>
        <dt className="text-muted-foreground">Data folder</dt>
        <dd className="font-mono break-all">{about.data_dir}</dd>
        <dt className="text-muted-foreground">Data</dt>
        <dd>
          {about.published_at === null ? (
            "None synced yet"
          ) : (
            <>
              Last updated <LocalTime value={about.published_at} />
            </>
          )}
        </dd>
      </dl>
      {/* V-34: the internals stay available for support, out of the way */}
      <details className="text-sm">
        <summary className="cursor-pointer font-medium">Technical details</summary>
        <dl className="mt-2 grid grid-cols-[max-content_1fr] gap-x-4 gap-y-1">
          <dt className="text-muted-foreground">State schema</dt>
          <dd className="font-mono">{about.state_revision ?? "not created"}</dd>
          <dt className="text-muted-foreground">Storage format</dt>
          <dd className="font-mono">{String(about.lake_format_version)}</dd>
          <dt className="text-muted-foreground">Last upgrade</dt>
          <dd>{about.last_upgrade ?? "none"}</dd>
          <dt className="text-muted-foreground">Open-file limit</dt>
          <dd className="font-mono">
            {about.open_file_limit == null ? "unlimited" : String(about.open_file_limit)}
          </dd>
          <dt className="text-muted-foreground">Data agents read</dt>
          <dd className="font-mono">{publishedText(about.published_at)}</dd>
        </dl>
      </details>
      <p className="text-sm text-muted-foreground">
        MIA serves your data to your agents; it computes no metric of its own.
      </p>
    </Section>
  );
}
