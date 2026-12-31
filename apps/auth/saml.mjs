import { DOMParser } from "@xmldom/xmldom";
// Accept a single directly signed plaintext assertion. Better Auth and samlify
// perform signature, issuer, audience, time, request and replay validation.
export function singleAssertion(body, requestId) {
  const fields = new URLSearchParams(body);
  if (fields.getAll("SAMLResponse").length !== 1 || fields.getAll("RelayState").length !== 1)
    return false;
  try {
    const xml = Buffer.from(fields.get("SAMLResponse"), "base64").toString("utf8");
    if (/<!|<\?(?!xml )/i.test(xml)) return false;
    const doc = new DOMParser({
      onError() {
        throw Error("Invalid XML");
      },
    }).parseFromString(xml, "text/xml");
    const all = Array.from(doc.getElementsByTagName("*"));
    const nodes = (name) => all.filter((n) => n.localName === name);
    const root = doc.documentElement;
    const assertions = nodes("Assertion"),
      a = assertions[0];
    if (
      root.localName !== "Response" ||
      root.namespaceURI !== "urn:oasis:names:tc:SAML:2.0:protocol" ||
      nodes("Response").length !== 1 ||
      assertions.length !== 1 ||
      a.parentNode !== root ||
      a.namespaceURI !== "urn:oasis:names:tc:SAML:2.0:assertion" ||
      nodes("EncryptedAssertion").length ||
      nodes("Object").length ||
      nodes("NameID").length !== 1
    )
      return false;
    const ids = all.flatMap((n) =>
      Array.from(n.attributes)
        .filter((attr) => attr.localName.toLowerCase() === "id")
        .map((attr) => attr.value),
    );
    if (!a.getAttribute("ID") || !root.getAttribute("ID") || new Set(ids).size !== ids.length)
      return false;
    if (requestId) {
      const subjects = nodes("SubjectConfirmationData");
      if (
        subjects.length !== 1 ||
        subjects[0].getAttribute("InResponseTo") !== requestId ||
        root.getAttribute("InResponseTo") !== requestId ||
        !a.contains(subjects[0])
      )
        return false;
    }
    const signatures = nodes("Signature");
    return (
      signatures.filter((n) => n.parentNode === a).length === 1 &&
      signatures.every((n) => {
        const refs = Array.from(
          n.getElementsByTagNameNS("http://www.w3.org/2000/09/xmldsig#", "Reference"),
        );
        return (
          [a, root].includes(n.parentNode) &&
          n.namespaceURI === "http://www.w3.org/2000/09/xmldsig#" &&
          refs.length === 1 &&
          refs[0].getAttribute("URI") === "#" + n.parentNode.getAttribute("ID")
        );
      })
    );
  } catch {
    return false;
  }
}
