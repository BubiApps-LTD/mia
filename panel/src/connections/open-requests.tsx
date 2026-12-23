// SPDX-License-Identifier: AGPL-3.0-only

import { Link } from "@tanstack/react-router";
import { KeyRoundIcon } from "lucide-react";

import type { OpenRequest } from "@/api/client";
import { useOpenRequests } from "@/api/queries";
import { EmptyState, QueryState } from "@/components/states";
import { formatUtc } from "@/connections/shared";

/** What the open page asks the human to do, in the panel's words (P24.10). */
function requestPurposeText(request: OpenRequest): string {
  if (request.purpose === "review") return "Review an ad change";
  if (request.purpose === "oauth") return "Sign in to a source";
  return request.write_key ? "Enter a write key" : "Enter a key";
}

function RequestTarget({ request }: { request: OpenRequest }) {
  if (request.purpose === "review") {
    return (
      <Link to="/actions" className="underline-offset-4 hover:underline">
        Approvals
      </Link>
    );
  }
  if (request.connection_id === null) return <span className="text-muted-foreground">—</span>;
  return (
    <Link
      to="/connections/$connectionId"
      params={{ connectionId: request.connection_id }}
      className="underline-offset-4 hover:underline"
    >
      {request.connection_name ?? "A removed connection"}
    </Link>
  );
}

/**
 * The Connections page's open requests (P24.10): every single-use key entry, sign-in and review page an
 * agent asked for that is still unused and unexpired, with who asked, the project and when it stops
 * opening, in UTC. The page link itself is never shown (U-08): the agent makes a new one when needed.
 * Names were typed by people and render as plain text (S-08).
 */
export function OpenRequests() {
  const requests = useOpenRequests();
  return (
    <section aria-labelledby="open-requests-title" className="space-y-3">
      <h2 id="open-requests-title" className="text-lg font-semibold">
        Open requests
      </h2>
      <p className="text-sm text-muted-foreground">
        Pages your agent asked you to open. Each works once and stops at the time shown.
      </p>
      <QueryState query={requests} label="open requests">
        {({ requests: list }) =>
          list.length === 0 ? (
            <EmptyState icon={KeyRoundIcon} title="No open requests">
              When your agent needs a key, a sign-in or your review, its page waits here until you
              use it or it expires.
            </EmptyState>
          ) : (
            <table className="w-full text-left text-sm">
              <caption className="sr-only">Open key, sign-in and review requests</caption>
              <thead>
                <tr className="border-b-2 border-border">
                  <th scope="col" className="py-2">
                    Request
                  </th>
                  <th scope="col">For</th>
                  <th scope="col">Asked by</th>
                  <th scope="col">Project</th>
                  <th scope="col">Expires</th>
                </tr>
              </thead>
              <tbody>
                {list.map((r) => (
                  <tr
                    key={`${r.purpose}:${r.connection_id ?? r.action_id ?? ""}:${r.created_at}:${r.expires_at}`}
                    className="border-b border-border"
                  >
                    <td className="py-2 pr-3 font-medium">{requestPurposeText(r)}</td>
                    <td className="pr-3 break-words">
                      <RequestTarget request={r} />
                    </td>
                    <td className="pr-3 break-words">{r.requester}</td>
                    <td className="pr-3 break-words">
                      {r.project_name ?? <span className="text-muted-foreground">No project</span>}
                    </td>
                    <td>
                      <time dateTime={r.expires_at}>{formatUtc(r.expires_at)}</time>
                    </td>
                  </tr>
                ))}
              </tbody>
            </table>
          )
        }
      </QueryState>
    </section>
  );
}
