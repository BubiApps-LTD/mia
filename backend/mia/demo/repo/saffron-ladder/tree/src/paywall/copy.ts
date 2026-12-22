// SPDX-License-Identifier: AGPL-3.0-only
import { getLocales } from 'expo-localization';

const COPY = {
  en: { headline: 'Cook anything, free for 7 days', cta: 'Start free trial' },
  de: { headline: 'Alles kochen, 7 Tage kostenlos', cta: 'Kostenlos testen' },
  ja: { headline: '7日間無料でレシピを全部', cta: '無料で試す' },
} as const;

export function paywallCopy() {
  const lang = getLocales()[0]?.languageCode ?? 'en';
  return COPY[lang as keyof typeof COPY] ?? COPY.en;
}
