// SPDX-License-Identifier: AGPL-3.0-only

import { useQueryClient } from "@tanstack/react-query";
import { useState } from "react";

import type {
  CardError,
  ConnectionSummary,
  ConnectionTestResult,
  DiscoveredPartInfo,
  ProjectInfo,
} from "@/api/client";
import { errorMessage, useApi } from "@/api/context";
import { CONNECTIONS_QUERY_KEY, connectionQueryKey, SOURCES_QUERY_KEY } from "@/api/queries";
import { formatAccountId } from "@/lib/ad-account";
import { SELECTOR_LABELS, useProjectUpdate } from "@/projects/shared";

/** A part's kind in the panel's words ("Ad account"), the raw selector type when it has none. */
export function partLabel(selectorType: string): string {
  return selectorType in SELECTOR_LABELS
    ? SELECTOR_LABELS[selectorType as keyof typeof SELECTOR_LABELS]
    : selectorType;
}

/**
 * A part in the panel's words with its ID in the network's format (P13.31, R-27, V-05): the reported name
 * when there is one ("Snap Notes Ads (123-456-7890)"), else its kind and ID ("Ad account 123-456-7890",
 * "Store app com.example.notes"). Never the word "Part".
 */
export function partText(
  source: string,
  part: { selector_type: string; selector_value: string; name?: string | null | undefined },
): string {
  const id =
    part.selector_type === "ad_account"
      ? formatAccountId(source, part.selector_value)
      : part.selector_value;
  const name = part.name?.trim();
  if (name !== undefined && name !== "") return `${name} (${id})`;
  return `${partLabel(part.selector_type)} ${id}`;
}

/**
 * A discovered part's name: the reported name, else its label unless the label only repeats the ID (a
 * Google Ads label is "Snap Notes Ads (1234567890, USD)", so it is never shown next to the formatted ID).
 */
export function discoveredText(source: string, part: DiscoveredPartInfo): string {
  const label = part.label.trim();
  const name = part.name ?? (label === "" || label.includes(part.selector_value) ? null : label);
  return partText(source, { ...part, name });
}

/** What the search of a found part matches: name, label, ID and detail, and the text the row shows (P11.28). */
export function discoveredSearchTexts(
  source: string,
  part: DiscoveredPartInfo,
): (string | null | undefined)[] {
  return [part.name, part.label, part.selector_value, part.detail, discoveredText(source, part)];
}

export function partKey(
  part: Pick<DiscoveredPartInfo, "selector_type" | "selector_value">,
): string {
  return `${part.selector_type}/${part.selector_value}`;
}

function useConnectionRefresh(connectionId: string) {
  const queryClient = useQueryClient();
  return () => {
    void queryClient.invalidateQueries({ queryKey: connectionQueryKey(connectionId) });
    void queryClient.invalidateQueries({ queryKey: CONNECTIONS_QUERY_KEY, exact: true });
    void queryClient.invalidateQueries({ queryKey: SOURCES_QUERY_KEY });
  };
}

/** The detail header's Test: runs the source's connection test and refreshes the status. */
export function useConnectionTest(connectionId: string) {
  const client = useApi();
  const refresh = useConnectionRefresh(connectionId);
  const [result, setResult] = useState<ConnectionTestResult | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);
  async function run() {
    setError(null);
    setResult(null);
    setBusy(true);
    const { data, error: failure } = await client.POST("/api/connections/{connection_id}/test", {
      params: { path: { connection_id: connectionId } },
    });
    setBusy(false);
    if (data === undefined) {
      setError(errorMessage(failure, "The connection could not be tested."));
      return;
    }
    setResult(data);
    refresh();
  }
  return { result, error, busy, run };
}

export type Discovery = ReturnType<typeof useDiscovery>;

/**
 * Discovery of what the saved credential sees (accounts, apps, properties…) and assigning a found
 * part to a project. Shared by the header's Discover, the Assignments section and the Assign dialog.
 */
export function useDiscovery(connectionId: string) {
  const client = useApi();
  const refresh = useConnectionRefresh(connectionId);
  const updateProject = useProjectUpdate();
  const [parts, setParts] = useState<DiscoveredPartInfo[] | null>(null);
  const [failure, setFailure] = useState<CardError | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);
  /** Counts finished discovery runs, so a searched list goes back to page 1 on a rerun (P11.28). */
  const [runs, setRuns] = useState(0);

  async function run() {
    setError(null);
    setFailure(null);
    setBusy(true);
    const { data, error: refused } = await client.POST(
      "/api/connections/{connection_id}/discover",
      { params: { path: { connection_id: connectionId } } },
    );
    setBusy(false);
    if (data === undefined) {
      setError(errorMessage(refused, "Discovery could not run."));
      return;
    }
    setParts(data.ok ? data.parts : []);
    setFailure(data.error);
    setRuns((n) => n + 1);
  }

  /** Binds the part to the project; `null` on success, else the reason. */
  async function assign(part: DiscoveredPartInfo, projectId: string): Promise<string | null> {
    const { data, error: refused } = await client.POST("/api/projects/{project_id}/bindings", {
      params: { path: { project_id: projectId } },
      body: {
        connection_id: connectionId,
        selector_type: part.selector_type as keyof typeof SELECTOR_LABELS,
        selector_value: part.selector_value,
      },
    });
    if (data === undefined) return errorMessage(refused, "The part could not be assigned.");
    updateProject(data);
    setParts((current) =>
      (current ?? []).map((p) =>
        partKey(p) === partKey(part)
          ? { ...p, project_id: projectId, project_name: data.project.name }
          : p,
      ),
    );
    refresh();
    return null;
  }

  return { parts, failure, error, busy, runs, run, assign };
}

/** The projects a part of this connection may go to: any for a shared one, its owner for a project-only one. */
export function assignableProjects(
  connection: Pick<ConnectionSummary, "level" | "owner_project_id">,
  projects: readonly ProjectInfo[],
): ProjectInfo[] {
  return connection.level === "project"
    ? projects.filter((p) => p.project_id === connection.owner_project_id)
    : [...projects];
}
