// SPDX-License-Identifier: AGPL-3.0-only
import { useState } from 'react';
import { Pressable, SectionList, Share, Text } from 'react-native';

import { track } from '../analytics/events';

type Item = { name: string; aisle: string; done: boolean };

export function ShoppingList({ items: initial = [] }: { items?: Item[] }) {
  const [items, setItems] = useState(initial);
  const toggle = (name: string) =>
    setItems((all) => all.map((i) => (i.name === name ? { ...i, done: !i.done } : i)));
  const aisles = [...new Set(items.map((i) => i.aisle))].sort();
  const sections = aisles.map((aisle) => ({ title: aisle, data: items.filter((i) => i.aisle === aisle) }));
  const share = () => {
    track('shopping_list_share');
    Share.share({ message: items.filter((i) => !i.done).map((i) => `- ${i.name}`).join('\n') });
  };
  return (
    <>
      <SectionList
        sections={sections}
        keyExtractor={(i) => i.name}
        renderSectionHeader={({ section }) => <Text>{section.title}</Text>}
        renderItem={({ item }) => (
          <Pressable onPress={() => toggle(item.name)}>
            <Text>{item.done ? '[x]' : '[ ]'} {item.name}</Text>
          </Pressable>
        )}
      />
      <Pressable onPress={share}>
        <Text>Share</Text>
      </Pressable>
    </>
  );
}
