// SPDX-License-Identifier: AGPL-3.0-only

import js from "@eslint/js";
import prettier from "eslint-config-prettier";
import reactHooks from "eslint-plugin-react-hooks";
import reactRefresh from "eslint-plugin-react-refresh";
import globals from "globals";
import tseslint from "typescript-eslint";

export default tseslint.config(
  {
    ignores: [
      "dist",
      "node_modules",
      "playwright-report",
      "test-results",
      "captures",
      "src/api/schema.d.ts",
      // the ad-hoc markup the X-42 rule must refuse (src/test/kit-markup.test.ts lints it on purpose)
      "src/test/fixtures/**",
    ],
  },
  {
    files: ["**/*.{ts,tsx}"],
    extends: [js.configs.recommended, ...tseslint.configs.strictTypeChecked],
    languageOptions: {
      ecmaVersion: 2023,
      globals: globals.browser,
      parserOptions: { projectService: true, tsconfigRootDir: import.meta.dirname },
    },
    plugins: { "react-hooks": reactHooks, "react-refresh": reactRefresh },
    rules: {
      ...reactHooks.configs.recommended.rules,
      "react-refresh/only-export-components": ["error", { allowConstantExport: true }],
    },
  },
  {
    files: ["src/components/ui/**/*.tsx", "**/*.test.tsx"],
    rules: { "react-refresh/only-export-components": "off" },
  },
  // P24.08 (ux-audit X-42): one empty state and one table kit. Pages use `EmptyState`
  // (src/components/states.tsx, the agent line first) and the `Table` kit (src/components/ui/table.tsx);
  // raw table markup, the bare `Empty` parts, a dashed box or a "No … yet." paragraph are refused.
  {
    files: ["src/**/*.tsx"],
    ignores: ["src/components/ui/**", "src/components/states.tsx", "**/*.test.tsx"],
    rules: {
      "no-restricted-syntax": [
        "error",
        {
          selector: "JSXOpeningElement[name.name=/^(table|thead|tbody|tfoot|tr|th|td|caption)$/]",
          message: "Use the Table kit from @/components/ui/table (X-42).",
        },
        {
          selector:
            "JSXOpeningElement[name.name=/^Empty(Header|Title|Description|Content|Media)?$/]",
          message:
            "Use EmptyState from @/components/states: the agent line first, then 1-3 next steps (X-42).",
        },
        {
          selector:
            "JSXOpeningElement[name.name!='figure'] > JSXAttribute[name.name='className'] Literal[value=/\\bborder-dashed\\b/]",
          message:
            "A dashed box is the empty state: use EmptyState from @/components/states (X-42).",
        },
        {
          selector: "JSXText[value=/^\\s*No\\s[^]*\\byet\\.\\s*$/]",
          message:
            "An empty list says what to do next: use EmptyState from @/components/states (X-42).",
        },
      ],
    },
  },
  prettier,
);
