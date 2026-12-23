// SPDX-License-Identifier: AGPL-3.0-only

import type { UseQueryResult } from "@tanstack/react-query";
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
import { useDelayedFlag } from "@/hooks/use-delayed-flag";
import { cn } from "@/lib/utils";

// The shared empty, loading and error states of every page (P13.13, design-mobbin §2.11):
// - Loading: a skeleton shaped like the content, shown only after 300 ms so a fast answer never
//   flashes; never a full-page spinner.
// - Error: what happened + Retry, in a danger callout. Errors are never toasts.
// - Empty: an icon tile, a title, one or two sentences and one action.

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
 * An inline error: what happened, then Retry when the request can be repeated. `retryLabel` names the
 * action when it is not a plain retry (a page chunk that failed to load offers Reload, P24.17).
 */
export function ErrorState({
  title,
  message,
  onRetry,
  retryLabel = "Retry",
  className,
}: {
  title: string;
  message: string;
  onRetry?: () => void;
  retryLabel?: string;
  className?: string;
}) {
  return (
    <Alert variant="destructive" data-state="error" className={className}>
      <TriangleAlertIcon aria-hidden="true" />
      <AlertTitle>{title}</AlertTitle>
      <AlertDescription className="space-y-2">
        <p>{message}</p>
        {onRetry === undefined ? null : (
          <Button type="button" variant="outline" size="sm" onClick={onRetry}>
            <RotateCwIcon aria-hidden="true" />
            {retryLabel}
          </Button>
        )}
      </AlertDescription>
    </Alert>
  );
}

/** The one empty state of a region: icon tile, title, a sentence or two and one action. */
export function EmptyState({
  icon: Icon,
  title,
  children,
  action,
  className,
}: {
  icon: LucideIcon;
  title: string;
  children?: ReactNode;
  action?: ReactNode;
  className?: string;
}) {
  return (
    <Empty data-state="empty" className={cn("border border-dashed border-border", className)}>
      <EmptyHeader>
        <EmptyMedia variant="icon">
          <Icon aria-hidden="true" />
        </EmptyMedia>
        <EmptyTitle>{title}</EmptyTitle>
        {children === undefined ? null : <EmptyDescription>{children}</EmptyDescription>}
      </EmptyHeader>
      {action === undefined ? null : <EmptyContent>{action}</EmptyContent>}
    </Empty>
  );
}

type QueryLike<T> = Pick<
  UseQueryResult<T>,
  "data" | "error" | "isError" | "fetchStatus" | "refetch"
>;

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
        message={query.error?.message ?? "The server did not answer."}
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
