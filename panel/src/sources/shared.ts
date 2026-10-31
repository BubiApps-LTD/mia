// SPDX-License-Identifier: AGPL-3.0-only

import type { SourceCard } from "@/api/client";

/** The wizard's category order (docs/panel/panel.md#source-cards). */
export const CARD_CATEGORIES: readonly { id: SourceCard["category"]; label: string }[] = [
  { id: "revenue", label: "Revenue" },
  { id: "store", label: "Store" },
  { id: "ads", label: "Ads" },
  { id: "analytics", label: "Analytics" },
  { id: "ad_revenue", label: "Ad revenue" },
  { id: "mmp", label: "MMP" },
];
