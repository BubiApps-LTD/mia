// SPDX-License-Identifier: AGPL-3.0-only
import { track } from '../analytics/events';
import type { Recipe } from './types';

const INSTAGRAM = /^https:\/\/(www\.)?instagram\.com\/(p|reel)\//;

export async function importFromLink(url: string): Promise<Recipe | null> {
  const source = INSTAGRAM.test(url) ? 'instagram' : 'web';
  const response = await fetch(url, { headers: { Accept: 'text/html' } });
  if (!response.ok) return null;
  const html = await response.text();
  const title = html.match(/<title>([^<]*)<\/title>/)?.[1]?.trim();
  if (!title) return null;
  track('recipe_import', { source });
  return { id: url, title, servings: 2, ingredients: [], steps: [], tags: [] };
}

export function importFromText(text: string): Recipe | null {
  const [title, ...lines] = text.split('\n').map((l) => l.trim()).filter(Boolean);
  if (!title) return null;
  return { id: `text:${title}`, title, servings: 2, ingredients: lines, steps: [], tags: [] };
}
