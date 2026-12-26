// SPDX-License-Identifier: AGPL-3.0-only

/**
 * The sentence an error state shows for a failed read (P24.35): a network rejection (the browser's
 * `TypeError: Failed to fetch`, passed through by openapi-fetch) reads as the server not answering;
 * any other error keeps its message.
 */
export function queryErrorText(error: Error | null | undefined): string {
  if (error instanceof TypeError || error == null) return "The MIA server did not answer.";
  return error.message;
}
