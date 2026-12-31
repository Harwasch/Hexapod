import { SignedXml } from "xml-crypto";
import { inflateRawSync } from "node:zlib";
import { randomUUID, createHash, generateKeyPairSync } from "node:crypto";
import { execFileSync } from "node:child_process";

import { SignJWT, exportJWK } from "jose";
const privateKey = execFileSync("openssl", ["genrsa", "2048"]);
export const cert = execFileSync(
  "sh",
  ["-c", "cat | openssl req -x509 -new -key /dev/stdin -subj /CN=idp.example.com -days 1"],
  { input: privateKey, encoding: "utf8" },
);
const keys = generateKeyPairSync("rsa", { modulusLength: 2048 }),
  jwk = await exportJWK(keys.publicKey);
let codes = new Map();
export function mock(mail) {
  return async (req, res) => {
    let u = new URL(req.url, "http://" + req.headers.host),
      p = u.searchParams,
      raw = "";
    for await (let chunk of req) raw += chunk;
    res.setHeader("Content-Type", "application/json");
    let send = (x) => res.end(JSON.stringify(x));
    if (u.pathname === "/mail") {
      let { email, otp } = JSON.parse(raw);
      mail.set(email, otp);
      if (mail.hold) await mail.hold;
      return send({ ok: true });
    }
    if (u.pathname === "/authorize") {
      let code = randomUUID(),
        redirect = new URL(p.get("redirect_uri"));
      codes.set(code, p.get("code_challenge"));
      redirect.searchParams.set("code", code);
      redirect.searchParams.set("state", p.get("state"));
      res.writeHead(302, { location: redirect.href });
      return res.end();
    }
    if (u.pathname === "/token") {
      let f = new URLSearchParams(raw),
        code = f.get("code");
      if (
        codes.get(code) !==
        createHash("sha256")
          .update(f.get("code_verifier") || "")
          .digest("base64url")
      ) {
        res.statusCode = 400;
        return send({ error: "invalid_grant" });
      }
      codes.delete(code);
      let id_token = await new SignJWT({
        email: "oidc@example.com",
        email_verified: true,
        name: "Oidc",
      })
        .setProtectedHeader({ alg: "RS256", kid: "test" })
        .setIssuedAt()
        .setAudience("proof")
        .setSubject("mock")
        .setExpirationTime("5m")
        .setIssuer(u.origin)
        .sign(keys.privateKey);
      return send({ id_token, access_token: randomUUID(), token_type: "Bearer", expires_in: 300 });
    }
    if (u.pathname.startsWith("/social/")) {
      const provider = u.pathname.split("/").pop(),
        issuer =
          provider === "google" ? "https://accounts.google.com" : "https://appleid.apple.com";
      const id_token = await new SignJWT({
        email: mail.social ?? mail.unverified ?? provider + "@example.com",
        email_verified: !mail.unverified,
        name: "Test",
      })
        .setProtectedHeader({ alg: "RS256", kid: "test" })
        .setIssuedAt()
        .setAudience("proof")
        .setSubject(mail.social ?? (mail.unverified ? "unverified" : provider))
        .setExpirationTime("5m")
        .setIssuer(issuer)
        .sign(keys.privateKey);
      return send({ id_token, access_token: randomUUID(), token_type: "Bearer", expires_in: 300 });
    }
    if (u.pathname === "/keys")
      return send({ keys: [{ ...jwk, kid: "test", alg: "RS256", use: "sig" }] });
    if (u.pathname === "/userinfo")
      return send({ sub: "mock", email: "oidc@example.com", email_verified: true, name: "Oidc" });
    if (u.pathname === "/.well-known/openid-configuration")
      return send({
        issuer: u.origin,
        authorization_endpoint: u.origin + "/authorize",
        token_endpoint: u.origin + "/token",
        jwks_uri: u.origin + "/keys",
        userinfo_endpoint: u.origin + "/userinfo",
      });
    res.statusCode = 404;
    res.end();
  };
}
export function samlResponse(url, kind, acs) {
  const p = url.searchParams,
    req = inflateRawSync(Buffer.from(p.get("SAMLRequest"), "base64")).toString();
  const request = req.match(/\sID="([^"]+)"/)[1],
    date = (s) => new Date(Date.now() + s * 1000).toISOString(),
    now = date(0),
    exp = date(kind === "expired" ? -900 : 300),
    start = date(kind === "expired" ? -1500 : -60),
    id = "_" + randomUUID(),
    issuer = "<saml:Issuer>" + url.origin + "</saml:Issuer>";
  const assertion = `<saml:Assertion xmlns:saml="urn:oasis:names:tc:SAML:2.0:assertion" ID="${id}" IssueInstant="${now}" Version="2.0">${issuer}<saml:Subject><saml:NameID>saml@example.com</saml:NameID><saml:SubjectConfirmation Method="urn:oasis:names:tc:SAML:2.0:cm:bearer"><saml:SubjectConfirmationData Recipient="${acs}" NotOnOrAfter="${exp}" InResponseTo="${request}"/></saml:SubjectConfirmation></saml:Subject><saml:Conditions NotBefore="${start}" NotOnOrAfter="${exp}"><saml:AudienceRestriction><saml:Audience>${kind === "audience" ? "urn:other" : "urn:proof"}</saml:Audience></saml:AudienceRestriction></saml:Conditions><saml:AuthnStatement AuthnInstant="${now}" SessionIndex="_${randomUUID()}"><saml:AuthnContext><saml:AuthnContextClassRef>urn:oasis:names:tc:SAML:2.0:ac:classes:PasswordProtectedTransport</saml:AuthnContextClassRef></saml:AuthnContext></saml:AuthnStatement><saml:AttributeStatement><saml:Attribute Name="email"><saml:AttributeValue>saml@example.com</saml:AttributeValue></saml:Attribute><saml:Attribute Name="verified"><saml:AttributeValue>true</saml:AttributeValue></saml:Attribute><saml:Attribute Name="name"><saml:AttributeValue>Sam</saml:AttributeValue></saml:Attribute></saml:AttributeStatement></saml:Assertion>`;
  let xml = `<samlp:Response xmlns:samlp="urn:oasis:names:tc:SAML:2.0:protocol" xmlns:saml="urn:oasis:names:tc:SAML:2.0:assertion" Version="2.0" ID="_${randomUUID()}" IssueInstant="${now}" Destination="${acs}" InResponseTo="${request}">${issuer}<samlp:Status><samlp:StatusCode Value="urn:oasis:names:tc:SAML:2.0:status:Success"/></samlp:Status>${assertion}</samlp:Response>`;
  if (kind === "independent") xml = xml.replaceAll("saml@example.com", "independent@example.com");
  if (kind === "first") xml = xml.replaceAll("saml@example.com", "first@example.com");
  if (kind === "domain") xml = xml.replaceAll("saml@example.com", "other@outside.example.com");
  if (kind.startsWith("as:")) xml = xml.replaceAll("saml@example.com", kind.slice(3));
  const canonicalizationAlgorithm = "http://www.w3.org/2001/10/xml-exc-c14n#",
    sig = new SignedXml({
      privateKey,
      publicCert: cert,
      signatureAlgorithm: "http://www.w3.org/2001/04/xmldsig-more#rsa-sha256",
      canonicalizationAlgorithm,
    });
  const response = kind === "response-only" || kind === "XSW1" || kind === "XSW2";
  const xpath = response ? "/*[local-name()='Response']" : "//*[local-name()='Assertion']";
  sig.addReference({
    xpath,
    digestAlgorithm: "http://www.w3.org/2001/04/xmlenc#sha256",
    transforms: [
      "http://www.w3.org/2000/09/xmldsig#enveloped-signature",
      canonicalizationAlgorithm,
    ],
  });
  sig.computeSignature(xml, {
    location: { reference: xpath + "/*[local-name()='Issuer']", action: "after" },
  });
  xml = sig.getSignedXml();
  if (kind === "tamper") xml = xml.replaceAll("saml@example.com", "changed@example.com");
  // Inert structural negative fixtures. Each retains the same synthetic identity.
  const signed = xml.slice(
    xml.indexOf("<saml:Assertion"),
    xml.lastIndexOf("</saml:Assertion>") + 17,
  );
  const empty = "<saml:Assertion/>";
  const structures = {
    XSW1:
      '<samlp:Response xmlns:samlp="urn:oasis:names:tc:SAML:2.0:protocol">' +
      xml +
      "</samlp:Response>",
    XSW2:
      '<samlp:Response xmlns:samlp="urn:oasis:names:tc:SAML:2.0:protocol"><Wrapper>' +
      xml +
      "</Wrapper></samlp:Response>",
    XSW3: xml.replace(signed, empty + signed),
    XSW4: xml.replace(signed, "<saml:Assertion>" + signed + "</saml:Assertion>"),
    XSW5: xml.replace(signed, assertion + signed),
    XSW6: xml.replace(signed, signed + assertion),
    XSW7: xml.replace(signed, "<samlp:Extensions>" + signed + "</samlp:Extensions>" + empty),
    XSW8: xml.replace(
      signed,
      empty + '<ds:Object xmlns:ds="http://www.w3.org/2000/09/xmldsig#">' + signed + "</ds:Object>",
    ),
    comment: xml.replace("<saml:NameID>", "<saml:NameID><!-- fixture -->"),
  };
  xml = structures[kind] ?? xml;
  return new URLSearchParams({
    SAMLResponse: Buffer.from(xml).toString("base64"),
    RelayState: p.get("RelayState"),
  });
}
