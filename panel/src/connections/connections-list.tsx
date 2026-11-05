// SPDX-License-Identifier: AGPL-3.0-only

import { Link } from "@tanstack/react-router";

import type { ConnectionSummary } from "@/api/client";
import { useConnections } from "@/api/queries";
import { ErrorText } from "@/components/form";
import { expiryText } from "@/connections/shared";
import { SourceCatalogDialog } from "@/sources/source-catalog";

function projectsText(connection: ConnectionSummary): string {
  if (connection.projects.length === 0) return "Not bound to a project";
  return connection.projects.map((p) => p.name).join(", ");
}

/**
 * The Connections page: every saved connection with the projects it is bound to, whether a credential is
 * saved (never the credential itself, U-08), its token expiry and how many of its streams are on.
 */
export function ConnectionsList() {
  const connections = useConnections();
  return (
    <section className="space-y-6">
      <div className="flex flex-wrap items-center justify-between gap-3">
        <h1 className="text-2xl font-semibold">Connections</h1>
        <SourceCatalogDialog projectId={null} />
      </div>
      <p className="text-muted-foreground">
        A connection is one saved credential of a source. An account-level connection is set up once
        and shared: each project marks the part of it that belongs to it on its Sources tab.
      </p>
      {connections.isError ? <ErrorText>{connections.error.message}</ErrorText> : null}
      {connections.data === undefined ? null : connections.data.length === 0 ? (
        <p className="text-muted-foreground">
          No connections yet. Connect a source to start pulling data.
        </p>
      ) : (
        <table className="w-full text-left text-sm">
          <caption className="sr-only">Saved connections</caption>
          <thead>
            <tr className="border-b border-border">
              <th scope="col" className="py-2">
                Connection
              </th>
              <th scope="col">Level</th>
              <th scope="col">Projects</th>
              <th scope="col">Credential</th>
              <th scope="col">Token expiry</th>
              <th scope="col">Streams on</th>
            </tr>
          </thead>
          <tbody>
            {connections.data.map((c) => (
              <tr key={c.connection_id} className="border-b border-border">
                <td className="py-2">
                  <Link
                    to="/connections/$connectionId"
                    params={{ connectionId: c.connection_id }}
                    className="underline"
                  >
                    {c.display_name}
                  </Link>{" "}
                  <span className="text-muted-foreground">({c.source})</span>
                </td>
                <td>{c.level === "account" ? "Account" : "Project"}</td>
                <td>{projectsText(c)}</td>
                <td>{c.credential_set ? "Saved" : "Not saved"}</td>
                <td>{expiryText(c.expires_at)}</td>
                <td>
                  {c.streams_total === 0
                    ? "None declared"
                    : `${String(c.streams_on)} of ${String(c.streams_total)}`}
                </td>
              </tr>
            ))}
          </tbody>
        </table>
      )}
    </section>
  );
}
