// SPDX-License-Identifier: AGPL-3.0-only
import { Appearance } from 'react-native';

const dark = Appearance.getColorScheme() === 'dark';

export const theme = {
  space: 8,
  minTap: 48,
  accent: '#c2410c',
  border: dark ? '#3f3f46' : '#e4e4e7',
  background: dark ? '#18181b' : '#ffffff',
  cardShadow: { shadowOpacity: 0.12, shadowRadius: 6, elevation: 2 },
};
