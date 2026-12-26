// SPDX-License-Identifier: AGPL-3.0-only
import { useEffect, useState } from 'react';
import { Pressable, Text, View } from 'react-native';
import Purchases, { type PurchasesOffering } from 'react-native-purchases';

import { track } from '../analytics/events';
import { paywallCopy } from './copy';
import { PlanCard } from './PlanCard';
import { usePaywallPackages } from './usePaywallPackages';

export function PaywallScreen({ placement }: { placement: string }) {
  const [offering, setOffering] = useState<PurchasesOffering | null>(null);
  const { packages, selected, setSelected } = usePaywallPackages(offering);

  useEffect(() => {
    track('paywall_view', { placement });
    Purchases.getOfferings().then((o) => setOffering(o.current));
  }, [placement]);

  const onStartTrial = async () => {
    track('paywall_cta_tap', { placement });
    if (!selected) return; // plans are still loading
    track('purchase_start', { product: selected.product.identifier });
    await Purchases.purchasePackage(selected);
  };

  return (
    <View>
      <Text>{paywallCopy().headline}</Text>
      {packages.map((p) => (
        <PlanCard
          key={p.identifier}
          pkg={p}
          selected={selected?.identifier === p.identifier}
          onPress={() => setSelected(p)}
        />
      ))}
      <Pressable onPress={onStartTrial}>
        <Text>{paywallCopy().cta}</Text>
      </Pressable>
    </View>
  );
}
