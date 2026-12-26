// SPDX-License-Identifier: AGPL-3.0-only
import { NavigationContainer } from '@react-navigation/native';

import { RootNavigator } from './src/navigation/RootNavigator';
import { configurePurchases } from './src/purchases/configure';

configurePurchases();

export default function App() {
  return (
    <NavigationContainer>
      <RootNavigator />
    </NavigationContainer>
  );
}
