// SPDX-License-Identifier: AGPL-3.0-only

// P19.10 (docs/panel/panel.md#memory-tab): a memory revision's `repo:<owner/name>:<path>` source names a
// repository and a file in it. The history drawer links it to the project's Repos tab with both kept in the
// URL (`?repo=owner/name&path=lib/x.dart`), and the tab marks that repository and links the file on GitHub.

/** A GitHub repository as `owner/name`. */
export const REPO_NAME = /^[A-Za-z0-9_.-]{1,100}\/[A-Za-z0-9_.-]{1,100}$/;

/** The repository and file a memory source cites; `path` is absent when the source names none. */
export interface CitedRepoFile {
  repo: string;
  path?: string | undefined;
}

/**
 * A repo-relative POSIX file path: not empty, not absolute, no `.`/`..` or empty segment, no backslash or
 * control character (the same refusals as a monorepo path, S-04), at most 1,024 characters.
 */
export function isRepoFilePath(path: string): boolean {
  if (path === "" || path.length > 1024) return false;
  // eslint-disable-next-line no-control-regex -- control characters are exactly what is refused
  if (/[\u0000-\u001f\u007f\\]/.test(path)) return false;
  return path.split("/").every((segment) => segment !== "" && segment !== "." && segment !== "..");
}

/** The Repos tab's search: a valid `repo`, and its `path` when that is a valid file path. */
export function repoCitation(search: Record<string, unknown>): { repo?: string; path?: string } {
  const { repo, path } = search;
  if (typeof repo !== "string" || !REPO_NAME.test(repo)) return {};
  const out: { repo: string; path?: string } = { repo };
  if (typeof path === "string" && isRepoFilePath(path)) out.path = path;
  return out;
}

/** `repo:acme/app:lib/paywall.dart` → the repository and the file (a later `:` belongs to the path). */
export function parseRepoSource(source: string): CitedRepoFile | null {
  if (!source.startsWith("repo:")) return null;
  const rest = source.slice(5).trim();
  const colon = rest.indexOf(":");
  const repo = colon === -1 ? rest : rest.slice(0, colon);
  if (!REPO_NAME.test(repo)) return null;
  const path = colon === -1 ? "" : rest.slice(colon + 1).trim();
  return isRepoFilePath(path) ? { repo, path } : { repo };
}

/** The file on GitHub at the branch given, each path segment encoded. */
export function githubFileUrl(repo: string, branch: string, path: string): string {
  const encode = (value: string) => value.split("/").map(encodeURIComponent).join("/");
  return `https://github.com/${encode(repo)}/blob/${encode(branch)}/${encode(path)}`;
}
