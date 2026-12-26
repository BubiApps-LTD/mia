// SPDX-License-Identifier: AGPL-3.0-only
import { Pressable, Text } from 'react-native';
import type { PurchasesPackage } from 'react-native-purchases';

import { theme } from '../theme';

type Props = { pkg: PurchasesPackage; selected: boolean; onPress: () => void };

export function PlanCard({ pkg, selected, onPress }: Props) {
  const perMonth = pkg.packageType === 'ANNUAL' ? pkg.product.pricePerMonthString : null;
  return (
    <Pressable
      onPress={onPress}
      style={{
        padding: theme.space * 2,
        marginBottom: theme.space,
        borderWidth: selected ? 2 : 1,
        borderColor: selected ? theme.accent : theme.border,
      }}
    >
      <Text>{pkg.product.title}</Text>
      <Text>{pkg.product.priceString}</Text>
      {perMonth ? <Text>{perMonth} / month</Text> : null}
    </Pressable>
  );
}
