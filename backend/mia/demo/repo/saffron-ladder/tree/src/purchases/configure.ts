// SPDX-License-Identifier: AGPL-3.0-only
import { Platform } from 'react-native';
import Purchases from 'react-native-purchases';

// The public SDK keys come from the environment at build time; no key is kept in the repository.
export function configurePurchases() {
  const apiKey =
    Platform.OS === 'ios'
      ? process.env.EXPO_PUBLIC_RC_IOS_KEY
      : process.env.EXPO_PUBLIC_RC_ANDROID_KEY;
  if (!apiKey) return;
  Purchases.configure({ apiKey });
}
