// SPDX-License-Identifier: AGPL-3.0-only

/** The source MIA writes when an agent names none (backend/mia/mcp/memory_write_tools.py DEFAULT_SOURCES). */
export const CONVERSATION_SOURCE = "conversation";

/**
 * A memory source in words for the owner (P24.69): the default `conversation` reads as the
 * conversation with the agent; any other source is the agent's own text and stays verbatim (S-08).
 */
export function sourceWords(source: string): string {
  return source === CONVERSATION_SOURCE ? "the conversation with the agent" : source;
}
