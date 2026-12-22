// SPDX-License-Identifier: AGPL-3.0-only
// Event names as GA4 receives them (Firebase Analytics through the Expo plugin).
export type EventName =
  | 'recipe_open'
  | 'recipe_import'
  | 'paywall_view'
  | 'paywall_cta_tap'
  | 'purchase_start'
  | 'shopping_list_share';

type Params = Record<string, string | number>;

const queue: Array<{ name: EventName; params: Params }> = [];

export function track(name: EventName, params: Params = {}) {
  queue.push({ name, params });
}

export function drain() {
  return queue.splice(0, queue.length);
}
