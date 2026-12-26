// SPDX-License-Identifier: AGPL-3.0-only
import { useEffect, useState } from 'react';
import type { PurchasesOffering, PurchasesPackage } from 'react-native-purchases';

// The annual plan carries the 7-day free trial; preselect it so "Start free trial" is one tap.
const TRIAL_PRODUCT_ID = 'saffron_premium_annual';

export function usePaywallPackages(offering: PurchasesOffering | null) {
  const [selected, setSelected] = useState<PurchasesPackage | undefined>();
  useEffect(() => {
    if (!offering) return;
    setSelected(
      offering.availablePackages.find((p) => p.product.identifier === TRIAL_PRODUCT_ID),
    );
  }, [offering]);

  const packages = offering?.availablePackages ?? [];
  return { packages, selected, setSelected };
}
