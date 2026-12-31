import { customerToken, restore } from "../scene/account";
import { client, Refused } from "./api";
import type { Privacy } from "./services";

function bound(org: string) {
  if (!org) throw new Refused(404);
  return client(customerToken(), org);
}

export const privacy: Privacy = {
  ownershipChoices: true,
  async pending() {
    const { terms, deletionAt } = await client(customerToken()).pending();
    if (!Array.isArray(terms) || (deletionAt && !Number.isFinite(Date.parse(deletionAt))))
      throw new Refused(502);
    return { terms, ...(deletionAt && { deletionAt }) };
  },
  async cancel() {
    await client(customerToken()).cancelPersonalDeletion();
    await restore();
  },
  async agree(terms) {
    await client(customerToken()).agree(
      terms.map(({ document, version }) => ({ document, version })),
    );
    await restore();
  },
  async read(org) {
    const {
      versions,
      recording,
      retention,
      provider,
      openai,
      drawProvider,
      support,
      deletion,
      export: job,
    } = await bound(org).privacy();
    return {
      versions,
      recording,
      retention,
      ...(provider && { provider }),
      ...(openai && { openai }),
      ...(drawProvider && { drawProvider }),
      ...(support && { support }),
      ...(deletion && { deletion }),
      ...(job && { export: { ...job, expiresAt: job.expiresAt ?? undefined } }),
    };
  },
  change(org, action) {
    return bound(org).choice(action);
  },
  async download(part) {
    const blob = await client(customerToken()).archive(part);
    if (blob.type !== "application/zip") throw new Refused(502);
    const link = document.createElement("a");
    link.download = "teloverse-" + part + ".zip";
    link.href = URL.createObjectURL(blob);
    link.click();
    setTimeout(() => URL.revokeObjectURL(link.href), 60000);
  },
};
