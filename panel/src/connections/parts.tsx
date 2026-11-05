// SPDX-License-Identifier: AGPL-3.0-only

import {
  CircleCheckIcon,
  CircleDashedIcon,
  CircleHelpIcon,
  ClockIcon,
  Lock,
  Share2,
  TriangleAlertIcon,
} from "lucide-react";

import { STATUS_SWAP_MOTION } from "@/lib/motion";
import type { CardError, ConnectionSummary, ConnectionTestResult } from "@/api/client";
import { Badge } from "@/components/ui/badge";
import { connectionHealth, type HealthKind, kindText } from "@/connections/state";

const HEALTH: Record<
  HealthKind,
  { icon: typeof CircleCheckIcon; variant: "success" | "warning" | "destructive" | "muted" }
> = {
  connected: { icon: CircleCheckIcon, variant: "success" },
  expiring: { icon: ClockIcon, variant: "warning" },
  attention: { icon: TriangleAlertIcon, variant: "destructive" },
  untested: { icon: CircleHelpIcon, variant: "muted" },
  no_credential: { icon: CircleDashedIcon, variant: "muted" },
};

/** A connection's status as a badge with an icon and words (never colour alone). */
export function HealthBadge({
  connection,
}: {
  connection: Pick<ConnectionSummary, "status" | "expires_at" | "credential_set">;
}) {
  const health = connectionHealth(connection);
  const { icon: Icon, variant } = HEALTH[health.kind];
  return (
    // keyed by the state, so a change (Testing → Connected) cross-fades in (P13.13)
    <Badge
      key={health.kind}
      variant={variant}
      data-health={health.kind}
      className={STATUS_SWAP_MOTION}
    >
      <Icon aria-hidden="true" />
      {health.text}
    </Badge>
  );
}

/** Shared or Project-only, with the catalog legend's icon. */
export function KindBadge({ level }: { level: ConnectionSummary["level"] }) {
  const Icon = level === "account" ? Share2 : Lock;
  return (
    <Badge variant="outline">
      <Icon aria-hidden="true" />
      {kindText(level)}
    </Badge>
  );
}

/** A source's refusal (test or discovery) with its fix link. */
export function FailureText({ error }: { error: CardError }) {
  return (
    <div role="alert" className="space-y-1 text-sm">
      <p className="font-medium text-destructive">{error.reason}</p>
      {error.fix_url === null ? null : (
        <a href={error.fix_url} target="_blank" rel="noreferrer noopener" className="underline">
          How to fix this
        </a>
      )}
    </div>
  );
}

/** What a connection test answered. */
export function TestOutcome({ test }: { test: ConnectionTestResult | null }) {
  if (test === null) return null;
  if (test.ok) {
    return (
      <p role="status" className="text-sm">
        Connection works. {test.message}
      </p>
    );
  }
  return test.error === null ? null : <FailureText error={test.error} />;
}
