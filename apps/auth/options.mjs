import { directoryIdentity } from "./directory.mjs";
import { emailOTP, twoFactor, jwt, haveIBeenPwned } from "better-auth/plugins";
import { passkey } from "@better-auth/passkey";
import { sso } from "@better-auth/sso";
import { scim } from "@better-auth/scim";

export function options(env, database, send, providers, path, previous) {
  const origin = env.AUTH_ORIGIN;
  const mail =
    (type) =>
    async ({ user, url }) =>
      send({ email: user.email, type, url });
  const socialProviders = JSON.parse(env.AUTH_SOCIAL ?? "{}");
  if (socialProviders.google)
    socialProviders.google.mapProfileToUser = (profile) =>
      profile.email_verified === true ? {} : { email: null };
  // The pinned plugin's password-login challenge is also the second step
  // for an email code or provider callback. Keep verification and consumption
  // in the plugin, including its database-backed one-time challenge.
  const factor = twoFactor({
    allowPasswordless: true,
    issuer: "Teloverse",
    twoFactorCookieMaxAge: 300,
  });
  const challenge = factor.hooks.after[0];
  const matches = challenge.matcher;
  challenge.matcher = (ctx) =>
    matches(ctx) ||
    path === "/sign-in/email-otp" ||
    path.startsWith("/callback/") ||
    path.startsWith("/sso/");
  const plugins = [
    haveIBeenPwned(),
    emailOTP({
      storeOTP: "hashed",
      // The budgets limit guessing. Three wrong tries by a stranger must not
      // spend the code its owner is about to type.
      otpLength: 8,
      allowedAttempts: 1000,
      async sendVerificationOTP({ email, otp, type }) {
        await send({ email, otp, type });
      },
    }),
    factor,
    passkey({
      rpID: new URL(origin).hostname,
      origin,
      rpName: "Teloverse",
      authenticatorSelection: { userVerification: "required", residentKey: "required" },
    }),
    jwt({
      jwks: { jwksPath: "/.well-known/jwks.json" },
      jwt: {
        issuer: origin,
        audience: origin,
        expirationTime: "15m",
        definePayload: ({ user, session }) => ({
          email: user.email,
          emailVerified: user.emailVerified === true,
          sid: session.id,
        }),
      },
    }),
  ];
  const trustedOrigins = [origin];
  if (socialProviders.apple) trustedOrigins.push("https://appleid.apple.com");
  if (env.SSO === "true") {
    for (const p of providers) {
      if (p.samlConfig) p.samlConfig.wantAssertionsSigned = true;
      if (p.oidcConfig) {
        p.oidcConfig.pkce = true;
        if (new URL(origin).hostname === "localhost") trustedOrigins.push(p.oidcConfig.issuer);
      }
    }
    plugins.push(
      sso({
        providersLimit: 0,
        trustEmailVerified: true,
        resolveUser({ providerId, providerUser }) {
          const p = providers.find((x) => x.providerId === providerId);
          const parts = providerUser.email.toLowerCase().split("@");
          if (
            !p ||
            providerUser.emailVerified !== true ||
            parts.length !== 2 ||
            !parts[0] ||
            parts[1] !== p.domain.toLowerCase()
          )
            return { action: "reject", code: "UNVERIFIED_DOMAIN" };
          if (previous.resolve)
            return previous.resolve(providerId, providerUser.email.toLowerCase());
          return { action: "continue" };
        },
        saml: {
          clockSkew: 10000,
          allowIdpInitiated: false,
          requireTimestamps: true,
          enableInResponseToValidation: true,
        },
        defaultSSO: providers,
      }),
    );
  }
  if (env.SCIM === "true") {
    const directories = JSON.parse(env.AUTH_DIRECTORY ?? "[]");
    plugins.push(
      scim({
        identity: { resolveUser: (input) => directoryIdentity(database, input) },
        connections: directories.map(({ id, token }) => ({
          id,
          credentials: [
            {
              type: "bearer",
              id: "primary",
              token,
              scopes: ["scim.users.read", "scim.users.write"],
            },
          ],
        })),
      }),
    );
  }
  return {
    appName: "Teloverse",
    secret: env.AUTH_SECRET,
    database,
    baseURL: origin,
    basePath: "/auth",
    trustedOrigins,
    advanced: {
      cookiePrefix: "teloverse",
      useSecureCookies: origin.startsWith("https:"),
      // "uuid" also keeps the library's single-use ids. A function would drop them.
      database: { generateId: "uuid" },
    },
    telemetry: { enabled: false },
    logger: { disabled: true },
    rateLimit: { enabled: false },
    session: {
      freshAge: 300,
      additionalFields: {
        loginAt: { type: "date", required: true, input: false },
        method: { type: "string", required: true, input: false },
      },
    },
    databaseHooks: {
      user: {
        update: {
          before: async (data) => {
            if (previous.confirming && data.email) {
              await database.query(
                `DELETE FROM "session" other USING "session" current_session_row,"user" u
            WHERE current_session_row.id=$1 AND current_session_row."userId"=u.id
              AND other."userId"=u.id AND other.id<>$1 AND lower(u.email)<>lower($2)`,
                [previous.confirming, data.email],
              );
            }
            return { data };
          },
        },
      },
      session: {
        // The directory trigger already ends this company's sessions atomically.
        ...(path.startsWith("/scim/") ? { delete: { before: async () => false } } : {}),
        create: {
          before: async (session) => {
            const prior = previous.current;
            if (prior && prior.userId !== session.userId) return false;
            // Only a completed primary login or a pending challenge starts a new clock.
            let method = prior?.method ?? "primary";
            // The replacement of a login that gave up its second step proves the first
            // one only. A company login stays marked, so leaving the company still ends it.
            if (prior && previous.lowered)
              method = method.replace(/^(?:totp|backup|passkey)(?::|$)/, "") || "primary";
            if (!prior) {
              if (path === "/two-factor/verify-totp") method = "totp";
              if (path === "/two-factor/verify-backup-code") method = "backup";
              if (path === "/passkey/verify-authentication") method = "passkey";
              if (path.startsWith("/callback/")) method = "social:" + path.split("/").pop();
              if (path.startsWith("/sso/")) method = "sso:" + path.split("/").pop();
              if (previous.challenge && (method === "totp" || method === "backup")) {
                const {
                  rows: [company],
                } = await database.query(
                  "DELETE FROM company_challenge WHERE digest=$1 AND expires_at>now() RETURNING provider",
                  [previous.challenge],
                );
                if (company) method += ":sso:" + company.provider;
              }
            }
            return { data: { ...session, loginAt: prior?.loginAt ?? new Date(), method } };
          },
          after: async (session) => {
            previous.made = session.id;
          },
        },
      },
    },
    emailAndPassword: {
      enabled: true,
      requireEmailVerification: true,
      revokeSessionsOnPasswordReset: true,
      minPasswordLength: 12,
    },
    emailVerification: { sendOnSignUp: false, sendVerificationEmail: mail("verify") },
    user: { changeEmail: { enabled: true, sendChangeEmailConfirmation: mail("confirm") } },
    account: {
      accountLinking: {
        enabled: previous.google === true || previous.apple === true,
        disableImplicitLinking: true,
      },
      encryptOAuthTokens: true,
    },
    socialProviders,
    plugins,
  };
}
