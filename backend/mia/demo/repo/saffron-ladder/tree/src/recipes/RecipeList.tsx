// SPDX-License-Identifier: AGPL-3.0-only
import { useMemo, useState } from 'react';
import { FlatList, Text, TextInput } from 'react-native';

import { loadRecipes } from './storage';

export function RecipeList() {
  const [query, setQuery] = useState('');
  const recipes = useMemo(() => {
    const all = loadRecipes().sort((a, b) =>
      (b.lastOpenedAt ?? '').localeCompare(a.lastOpenedAt ?? ''),
    );
    const q = query.trim().toLowerCase();
    return q ? all.filter((r) => r.title.toLowerCase().includes(q)) : all;
  }, [query]);

  if (recipes.length === 0 && !query) {
    return <Text>Save your first recipe from a link or a shared text.</Text>;
  }
  return (
    <>
      <TextInput value={query} onChangeText={setQuery} placeholder="Search recipes" />
      <FlatList
        data={recipes}
        keyExtractor={(r) => r.id}
        renderItem={({ item }) => (
          <Text>
            {item.title} {item.tags.map((t) => `#${t}`).join(' ')}
          </Text>
        )}
      />
    </>
  );
}
