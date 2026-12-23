// SPDX-License-Identifier: AGPL-3.0-only

import { Link } from "@tanstack/react-router";
import { KeyRoundIcon } from "lucide-react";

import type { OpenRequest } from "@/api/client";
import { useOpenRequests } from "@/api/queries";
import { EmptyState, QueryState } from "@/components/states";
import { formatUtc } from "@/connections/shared";
import {
  Table,
  TableHeader,
  TableBody,
  TableRow,
  TableHead,
  TableCell,
  TableCaption,
} from "@/components/ui/table";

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
            <EmptyState
              icon={KeyRoundIcon}
              title="No open requests"
              ask="Ask your agent to check which of your sources still need a key."
              steps={[
                <Link key="activity" to="/activity" className="font-medium text-primary underline">
                  See what your agent did
                </Link>,
              ]}
            >
              When your agent needs a key, a sign-in or your review, its page waits here until you
              use it or it expires.
            </EmptyState>
          ) : (
            <Table className="w-full text-left text-sm">
              <TableCaption className="sr-only">Open key, sign-in and review requests</TableCaption>
              <TableHeader>
                <TableRow className="border-b-2 border-border">
                  <TableHead scope="col" className="py-2 whitespace-normal">
                    Request
                  </TableHead>
                  <TableHead className="whitespace-normal" scope="col">
                    For
                  </TableHead>
                  <TableHead className="whitespace-normal" scope="col">
                    Asked by
                  </TableHead>
                  <TableHead className="whitespace-normal" scope="col">
                    Project
                  </TableHead>
                  <TableHead className="whitespace-normal" scope="col">
                    Expires
                  </TableHead>
                </TableRow>
              </TableHeader>
              <TableBody>
                {list.map((r) => (
                  <TableRow
                    key={`${r.purpose}:${r.connection_id ?? r.action_id ?? ""}:${r.created_at}:${r.expires_at}`}
                    className="border-b border-border"
                  >
                    <TableCell className="py-2 pr-3 font-medium whitespace-normal">
                      {requestPurposeText(r)}
                    </TableCell>
                    <TableCell className="pr-3 break-words whitespace-normal">
                      <RequestTarget request={r} />
                    </TableCell>
                    <TableCell className="pr-3 break-words whitespace-normal">
                      {r.requester}
                    </TableCell>
                    <TableCell className="pr-3 break-words whitespace-normal">
                      {r.project_name ?? <span className="text-muted-foreground">No project</span>}
                    </TableCell>
                    <TableCell className="whitespace-normal">
                      <time dateTime={r.expires_at}>{formatUtc(r.expires_at)}</time>
                    </TableCell>
                  </TableRow>
                ))}
              </TableBody>
            </Table>
          )
        }
      </QueryState>
    </section>
  );
}
