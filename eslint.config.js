// Root ESLint flat config shared by every workspace package.
import js from "@eslint/js";
import prettier from "eslint-config-prettier";
import jsxA11y from "eslint-plugin-jsx-a11y";
import reactHooks from "eslint-plugin-react-hooks";
import reactRefresh from "eslint-plugin-react-refresh";
import globals from "globals";
import tseslint from "typescript-eslint";

export default tseslint.config(
  {
    ignores: [
      "**/node_modules/**",
      "**/dist/**",
      "apps/web/dist-globe/**",
      "apps/ios/Modules/Globe/Sources/Globe/Resources/GlobeWeb/**",
      ".tmp-test/**",
      ".swift-scratch/**",
      "**/coverage/**",
      "**/playwright-report/**",
      "**/test-results/**",
      "apps/api/**",
      // Imported go2rtc resources are byte-checked by the Windows launcher.
      "apps/tapo-relay/player/**",
      "apps/worldops-bridge/player/**",
      "packages/contracts/src/generated/**",
      ".agents/**",
      // Local scratch scripts (screenshots, probes) that are never committed.
      "**/*.tmp.*",
    ],
  },
  js.configs.recommended,
  ...tseslint.configs.strictTypeChecked,
  ...tseslint.configs.stylisticTypeChecked,
  {
    languageOptions: {
      parserOptions: {
        projectService: {
          allowDefaultProject: ["*.config.ts", "packages/*/*.config.ts"],
        },
        tsconfigRootDir: import.meta.dirname,
      },
      globals: { ...globals.browser, ...globals.node },
    },
    rules: {
      "@typescript-eslint/no-explicit-any": "error",
      "@typescript-eslint/consistent-type-imports": ["error", { fixStyle: "inline-type-imports" }],
      "@typescript-eslint/no-unused-vars": [
        "error",
        { argsIgnorePattern: "^_", varsIgnorePattern: "^_", caughtErrorsIgnorePattern: "^_" },
      ],
      "@typescript-eslint/restrict-template-expressions": ["error", { allowNumber: true }],
      "@typescript-eslint/no-unnecessary-condition": "off",
      "@typescript-eslint/no-confusing-void-expression": "off",
      "@typescript-eslint/no-non-null-assertion": "error",
      "no-empty": ["error", { allowEmptyCatch: false }],
      "no-console": ["error", { allow: ["warn", "error", "info"] }],
    },
  },
  {
    files: ["**/*.{jsx,tsx}"],
    plugins: { "react-hooks": reactHooks, "react-refresh": reactRefresh, "jsx-a11y": jsxA11y },
    rules: {
      ...reactHooks.configs.recommended.rules,
      ...jsxA11y.flatConfigs.recommended.rules,
      "react-refresh/only-export-components": ["warn", { allowConstantExport: true }],
    },
  },
  {
    files: [
      "apps/web/e2e/**/*.ts",
      "apps/web/playwright.config.ts",
      "apps/web/vite.config.ts",
      "apps/web/vitest.config.ts",
    ],
    languageOptions: {
      parserOptions: {
        projectService: false,
        project: ["./apps/web/tsconfig.node.json"],
        tsconfigRootDir: import.meta.dirname,
      },
    },
  },
  {
    files: ["**/*.{js,mjs,cjs}"],
    ...tseslint.configs.disableTypeChecked,
  },
  {
    // The web app's tests are excluded from its browser tsconfig (Node types must not reach the
    // bundle), so they are linted against the tsconfig that does include them.
    files: [
      "apps/web/src/**/*.test.{ts,tsx}",
      "apps/web/src/__tests__/**/*.ts",
      "apps/web/vitest.setup.ts",
    ],
    languageOptions: {
      parserOptions: {
        projectService: false,
        project: ["./apps/web/tsconfig.test.json"],
        tsconfigRootDir: import.meta.dirname,
      },
    },
  },
  {
    files: ["**/*.test.{ts,tsx}", "**/e2e/**", "**/vitest.setup.ts"],
    rules: { "@typescript-eslint/no-non-null-assertion": "off" },
  },
  {
    files: ["apps/tapo-relay/tests/*.cjs"],
    rules: { "@typescript-eslint/no-require-imports": "off", "no-console": "off" },
  },
  {
    // The home page's scenes came from the approved design as written. Tidying their long
    // choreography by rule could move a robot's arm; `apps/home/e2e` looks at the result instead.
    files: ["apps/home/src/{drone,site,twin}.js", "apps/home/src/places/*.js"],
    rules: {
      "@typescript-eslint/no-unused-vars": "off",
      "@typescript-eslint/no-dynamic-delete": "off",
      "@typescript-eslint/no-empty-function": "off",
      "@typescript-eslint/no-unused-expressions": "off",
      "@typescript-eslint/prefer-for-of": "off",
      "no-useless-assignment": "off",
    },
  },
  prettier,
);
