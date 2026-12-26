// SPDX-License-Identifier: AGPL-3.0-only
import { createNativeStackNavigator } from '@react-navigation/native-stack';

import { PaywallScreen } from '../paywall/PaywallScreen';
import { RecipeList } from '../recipes/RecipeList';
import { ShoppingList } from '../shopping/ShoppingList';

const Stack = createNativeStackNavigator();

export function RootNavigator() {
  return (
    <Stack.Navigator>
      <Stack.Screen name="Recipes" component={RecipeList} />
      <Stack.Screen name="Shopping" component={ShoppingList} />
      <Stack.Screen name="Paywall">{() => <PaywallScreen placement="onboarding" />}</Stack.Screen>
    </Stack.Navigator>
  );
}
