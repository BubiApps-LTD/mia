// SPDX-License-Identifier: AGPL-3.0-only

import { createContext } from "react";

/** Where the wizard's Back goes from the shown step; `null` on step 1, where Back is hidden (V-24). */
export const BackContext = createContext<(() => void) | null>(null);
