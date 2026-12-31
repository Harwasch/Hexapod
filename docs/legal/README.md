# Approving the Teloverse documents

These are drafts for counsel. [Sources](SOURCES.md) maps each paragraph to code,
a setting or an open decision. [Questions](QUESTIONS_FOR_THE_LAWYER.md) lists the
decisions in priority order. No real contact details belong in this repository.

## Review

1. Check the combined release against the source map. Confirm which features and
   providers will run, the recording and AI choices, staff permissions, both
   sign-in erasure paths, backup clocks and the actual Stripe portal settings.
   Change any wording that does not match the intended deployment. Confirm the
   licence build is included.
2. Review the seven HTML bodies and the security contact file together. The
   renderer in `apps/web/scripts/legal.mjs` adds the shared layout. Calling
   `render()` with no arguments returns the marked drafts in memory.
3. Use the `fields` object in [release.json](release.json) as the single checklist.
   Fill a **private** copy with final public text. Set `LEGAL_APPROVAL` to that
   object as JSON in the build environment. Use a monitored mailbox without
   `mailto:` and real YYYY-MM-DD dates. Expiry is midnight UTC. Schedule renewal
   before expiry, preferably within a year. Each field accepts single-line text.
4. Set `LEGAL_VERSION` to a new release identifier of 1–64 letters, digits,
   underscores, dots or hyphens. Both Terms and Privacy use this version.
   Keep the web and API switches off while reviewing. From the repository root,
   inspect the candidate in a private review environment.

   ```sh
   node --input-type=module <<'JS'
   import { candidate } from "./apps/web/scripts/legal.mjs";
   const { files, review } = candidate(process.env);
   for (const [path, html] of Object.entries(files)) console.log(path, html);
   console.log("Review checksum", review);
   JS
   ```

5. Obtain counsel’s approval for the exact text and keep the evidence privately.
   Set `LEGAL_REVIEW` to the approved checksum. It detects changed output,
   including changed dates or version. It cannot verify who gave approval.
   Do not generate it automatically during deployment.

## Activation and rollback

Use a clean app build with `WEB_SITE=app` and `LEGAL_LIVE=true`. These are build
environment variables. Keep approval data out of client variables. The home,
globe and embedded builds are separate. Check existing Privacy and Terms link
overrides on both clients. Verify the seven clean URLs, the licence link and
`/.well-known/security.txt` over HTTPS as UTF-8 plain text on the app host.

Only after the pages are available, use the same version for `TERMS_VERSION`
and `PRIVACY_VERSION` in the data-rights API. With `ORGANIZATIONS`, `DATA_EXPORT`
and API `LEGAL_LIVE` enabled, signed-in people must agree to each current
document for which they lack an active decision. Updating both versions asks for
both again. Agreeing once clears that version until withdrawal or replacement.
Recording, Anthropic, optional OpenAI finishing and World Labs decisions have separate versions
and remain separate choices. Publishing static files alone collects no consent.

To withdraw the release, disable the API prompt first. Rebuild from clean
output without `LEGAL_LIVE` to restore the original Privacy and Terms placeholders.
Do not reuse a version for different wording.

## Checks

Run `node --test apps/web/scripts/legal.test.mjs docs/legal/sources.test.mjs`
from the repository root with dependencies installed. The source check needs
the named local Git refs until those features are integrated. It checks sentence
counts and file and symbol presence. Review meaning and provider terms manually.
The build test uses an isolated Vite entry and fictional approval data.
