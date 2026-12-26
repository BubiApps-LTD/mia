// SPDX-License-Identifier: AGPL-3.0-only

import type { UseQueryResult } from "@tanstack/react-query";
import { Link } from "@tanstack/react-router";
import type { LucideIcon } from "lucide-react";
import { RotateCwIcon, TriangleAlertIcon } from "lucide-react";
import type { ReactNode } from "react";

import { Alert, AlertDescription, AlertTitle } from "@/components/ui/alert";
import { Button } from "@/components/ui/button";
import {
  Empty,
  EmptyContent,
  EmptyDescription,
  EmptyHeader,
  EmptyMedia,
  EmptyTitle,
} from "@/components/ui/empty";
import { Skeleton } from "@/components/ui/skeleton";
import { UtcTime } from "@/components/utc-time";
import { useDelayedFlag } from "@/hooks/use-delayed-flag";
import { queryErrorText } from "@/lib/query-error";
import { cn } from "@/lib/utils";

// The shared empty, loading and error states of every page (P13.13, design-mobbin §2.11):
// - Loading: a skeleton shaped like the content, shown only after 300 ms so a fast answer never
//   flashes; never a full-page spinner.
// - Error: what happened, when (P24.48) + Retry and the server logs, in a danger callout. Errors are
//   never toasts.
// - Empty: an icon tile, a title, one or two sentences and two to four next steps, the agent line first
//   (P24.08).

export type SkeletonShape = "rows" | "cards" | "detail";

function Shape({ shape, count }: { shape: SkeletonShape; count: number }) {
  const items = Array.from({ length: count }, (_, i) => i);
  if (shape === "cards") {
    return (
      <div className="grid gap-4 sm:grid-cols-2 lg:grid-cols-3">
        {items.map((i) => (
          <Skeleton key={i} className="h-32 rounded-lg" />
        ))}
      </div>
    );
  }
  if (shape === "detail") {
    return (
      <div className="space-y-4">
        <Skeleton className="h-8 w-1/3" />
        <Skeleton className="h-4 w-2/3" />
        {items.map((i) => (
          <Skeleton key={i} className="h-20 rounded-lg" />
        ))}
      </div>
    );
  }
  return (
    <div className="space-y-2">
      {items.map((i) => (
        <Skeleton key={i} className="h-10" />
      ))}
    </div>
  );
}

/**
 * The loading state: nothing for the first 300 ms, then a skeleton of the content's shape. The
 * region is a polite status, so a screen reader hears "Loading <what>…" once.
 */
export function LoadingState({
  label,
  shape = "rows",
  count = 3,
  className,
}: {
  label: string;
  shape?: SkeletonShape;
  count?: number;
  className?: string;
}) {
  const shown = useDelayedFlag(true);
  if (!shown) return null;
  return (
    <div role="status" aria-busy="true" data-state="loading" className={cn("w-full", className)}>
      <span className="sr-only">Loading {label}…</span>
      <div aria-hidden="true">
        <Shape shape={shape} count={count} />
      </div>
    </div>
  );
}

/**
 * An inline error: what happened, when, then Retry when the request can be repeated. `retryLabel`
 * names the action when it is not a plain retry (a page chunk that failed to load offers Reload,
 * P24.17). A failed read (P24.48) passes its `error`, whose sentence comes from `queryErrorText` (the
 * browser's 'Failed to fetch' reads as the server not answering), and its `failedAt`
 * (`query.errorUpdatedAt`): the block then shows 'Failed at <UTC time>' and a link to the server's
 * error lines beside Retry. A composed `message` replaces the error's sentence.
 */
export function ErrorState({
  title,
  message,
  error,
  failedAt,
  onRetry,
  retryLabel = "Retry",
  className,
}: {
  title: string;
  message?: string;
  error?: Error | null;
  failedAt?: number;
  onRetry?: () => void;
  retryLabel?: string;
  className?: string;
}) {
  const logs = error !== undefined;
  return (
    <Alert variant="destructive" data-state="error" className={className}>
      <TriangleAlertIcon aria-hidden="true" />
      <AlertTitle>{title}</AlertTitle>
      <AlertDescription className="space-y-2">
        <p>{message ?? queryErrorText(error)}</p>
        {failedAt === undefined || failedAt <= 0 ? null : (
          <p>
            Failed at <UtcTime value={new Date(failedAt).toISOString()} />
          </p>
        )}
        {onRetry === undefined && !logs ? null : (
          <div className="flex flex-wrap items-center gap-3">
            {onRetry === undefined ? null : (
              <Button type="button" variant="outline" size="sm" onClick={onRetry}>
                <RotateCwIcon aria-hidden="true" />
                {retryLabel}
              </Button>
            )}
            {logs ? (
              <Link to="/settings/logs" search={{ level: "ERROR" }} className="text-sm underline">
                Server logs (errors)
              </Link>
            ) : null}
          </div>
        )}
      </AlertDescription>
    </Alert>
  );
}

/** The next steps of an empty state besides the agent line: one to three (P24.08, 2–4 in all). */
export type NextSteps =
  | readonly [ReactNode]
  | readonly [ReactNode, ReactNode]
  | readonly [ReactNode, ReactNode, ReactNode];

/**
 * The one empty state of a list or region (P24.08, ux-audit X-42): an icon tile, a title, a sentence or
 * two, then the next steps, the agent path first: `ask` is the "Ask your agent to …" line, `steps` the
 * one to three things the person can do here. `compact` drops the icon tile and the large padding, for
 * a list inside a card or a form.
 */
export function EmptyState({
  icon: Icon,
  title,
  children,
  ask,
  steps,
  compact = false,
  className,
}: {
  icon?: LucideIcon;
  title: string;
  children?: ReactNode;
  ask: `Ask your agent ${string}`;
  steps: NextSteps;
  compact?: boolean;
  className?: string;
}) {
  return (
    <Empty
      data-state="empty"
      className={cn("border border-dashed border-border", compact && "gap-3 p-4 md:p-6", className)}
    >
      <EmptyHeader>
        {Icon === undefined || compact ? null : (
          <EmptyMedia variant="icon">
            <Icon aria-hidden="true" />
          </EmptyMedia>
        )}
        <EmptyTitle>{title}</EmptyTitle>
        {children === undefined ? null : <EmptyDescription>{children}</EmptyDescription>}
      </EmptyHeader>
      <EmptyContent>
        <ul aria-label="Next steps" className="flex w-full flex-col items-center gap-3">
          <li data-step="agent" className="text-muted-foreground">
            {ask}
          </li>
          {steps.map((step, n) => (
            <li key={n} data-step="person">
              {step}
            </li>
          ))}
        </ul>
      </EmptyContent>
    </Empty>
  );
}

/** A query's state; `refetch` only needs to start a reload, so a paged query fits too (P24.21). */
type QueryLike<T> = Pick<UseQueryResult<T>, "data" | "error" | "isError" | "fetchStatus"> & {
  refetch: () => Promise<unknown>;
  /** When the last failure ended, ms since the epoch (0 before any); shown as 'Failed at …' (P24.48). */
  errorUpdatedAt?: number;
};

/**
 * What a region shows while its query has no data: the delayed skeleton while it loads, the error
 * with Retry when it failed, nothing once data is there or while the query is switched off. A refetch
 * error with older data keeps the data.
 */
export function QueryFallback<T>({
  query,
  label,
  shape,
  count,
}: {
  query: QueryLike<T>;
  label: string;
  shape?: SkeletonShape;
  count?: number;
}) {
  if (query.data !== undefined) return null;
  if (query.isError) {
    return (
      <ErrorState
        title={`Couldn't load ${label}`}
        error={query.error}
        {...(query.errorUpdatedAt === undefined ? {} : { failedAt: query.errorUpdatedAt })}
        onRetry={() => {
          void query.refetch();
        }}
      />
    );
  }
  if (query.fetchStatus === "idle") return null;
  return (
    <LoadingState
      label={label}
      {...(shape === undefined ? {} : { shape })}
      {...(count === undefined ? {} : { count })}
    />
  );
}

/** A query's three states in one place: the fallback above until data arrives, then `children(data)`. */
export function QueryState<T>({
  query,
  label,
  shape,
  count,
  children,
}: {
  query: QueryLike<T>;
  label: string;
  shape?: SkeletonShape;
  count?: number;
  children: (data: T) => ReactNode;
}) {
  if (query.data !== undefined) return <>{children(query.data)}</>;
  return (
    <QueryFallback
      query={query}
      label={label}
      {...(shape === undefined ? {} : { shape })}
      {...(count === undefined ? {} : { count })}
    />
  );
}
