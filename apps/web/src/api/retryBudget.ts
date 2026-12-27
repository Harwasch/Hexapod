/** How long a cold API is retried. Tune against the production measurements in
 * docs/DEPLOYMENT.md. Its own file: the browser tests import it without the app. */
export const API_RETRY_BUDGET_MS = 45_000;
