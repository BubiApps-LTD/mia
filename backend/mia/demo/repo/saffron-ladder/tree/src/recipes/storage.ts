// SPDX-License-Identifier: AGPL-3.0-only
import type { Recipe } from './types';

const recipes = new Map<string, Recipe>();
const servings = new Map<string, number>();

export function saveRecipe(recipe: Recipe) {
  recipes.set(recipe.id, { ...recipe, ingredients: [...recipe.ingredients] });
}

export function loadRecipes(): Recipe[] {
  return [...recipes.values()];
}

export function rememberServings(id: string, count: number) {
  servings.set(id, count);
}

export function lastServings(id: string): number | undefined {
  return servings.get(id);
}
