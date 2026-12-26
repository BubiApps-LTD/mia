// SPDX-License-Identifier: AGPL-3.0-only
export type Recipe = {
  id: string;
  title: string;
  servings: number;
  ingredients: string[];
  steps: string[];
  tags: string[];
  lastOpenedAt?: string;
};
