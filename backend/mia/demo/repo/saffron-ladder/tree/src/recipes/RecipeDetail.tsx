// SPDX-License-Identifier: AGPL-3.0-only
import { useState } from 'react';
import { Button, ScrollView, Text } from 'react-native';

import { lastServings, rememberServings } from './storage';
import type { Recipe } from './types';

export function RecipeDetail({ recipe }: { recipe: Recipe }) {
  const [servings, setServings] = useState(lastServings(recipe.id) ?? recipe.servings);
  const change = (next: number) => {
    const count = Math.max(1, next);
    setServings(count);
    rememberServings(recipe.id, count);
  };
  const factor = servings / recipe.servings;
  return (
    <ScrollView keyboardShouldPersistTaps="handled">
      <Text>{recipe.title}</Text>
      <Button title="-" onPress={() => change(servings - 1)} />
      <Text>{servings} servings</Text>
      <Button title="+" onPress={() => change(servings + 1)} />
      {recipe.ingredients.map((line) => (
        <Text key={line}>{factor === 1 ? line : `${line} (x${factor.toFixed(2)})`}</Text>
      ))}
      {recipe.steps.map((step, n) => (
        <Text key={step}>
          {n + 1}. {step} {/\d+ min/.test(step) ? '[timer]' : ''}
        </Text>
      ))}
    </ScrollView>
  );
}
