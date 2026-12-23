// SPDX-License-Identifier: AGPL-3.0-only

import { ErrorComponent, type ErrorComponentProps } from "@tanstack/react-router";

import { ErrorState, LoadingState } from "@/components/states";
import { PageChunkError, pageReload } from "@/shell/lazy-page";

// The page area's states while a lazy page's chunk loads or after it failed to load (P24.17, ADR-0063).

/** The page area while its chunk loads: the shared loading state (nothing for 300 ms, then a skeleton). */
export function PagePending() {
  return <LoadingState label="the page" shape="detail" />;
}

/** A page whose chunk failed to load: the error state with Reload. Any other error keeps the router's. */
export function PageError({ error }: ErrorComponentProps) {
  if (!(error instanceof PageChunkError)) return <ErrorComponent error={error} />;
  return (
    <ErrorState
      title="This page couldn't load"
      message="MIA may have been updated since this tab was opened. Reload to get the current version."
      onRetry={() => {
        pageReload.reload();
      }}
      retryLabel="Reload"
    />
  );
}
