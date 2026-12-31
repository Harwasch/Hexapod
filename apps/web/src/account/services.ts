// Adapters bind to the current sign-in. Each organization operation also names its tenant.
export interface Security {
  challenge(): Promise<boolean>;
  verify(code: string, backup: boolean): Promise<void>;
  read(org: string): Promise<{
    twoStep: boolean;
    missing?: string;
    provider?: string;
    passkeys: { id: string; name: string; removable?: boolean }[];
    sessions: { id: string; name: string; current: boolean }[];
    policy?: {
      requireTwoStep: boolean;
      company?: string;
      requireCompany: boolean;
      recoveryReady: boolean;
      directory?: string;
    };
  }>;
  link?(org: string, provider: string, unlink: boolean): Promise<void>;
  enroll(
    org?: string,
    password?: string,
  ): Promise<{ secret: string; uri: string; backupCodes: string[] }>;
  change(
    org: string,
    action:
      | { type: "email"; email: string }
      | { type: "password"; password: string; next: string }
      | { type: "enable"; code: string }
      | { type: "disable"; password?: string }
      | { type: "addPasskey" }
      | { type: "removePasskey" | "revokeSession"; id: string }
      | { type: "requireCompany" | "requireTwoStep"; enabled: boolean },
  ): Promise<void>;
}
export interface Terms {
  document: "Terms" | "Privacy";
  version: string;
  path: string;
}
export interface Privacy {
  pending(): Promise<{ deletionAt?: string; terms: Terms[] }>;
  cancel(): Promise<void>;
  agree(terms: Terms[]): Promise<void>;
  read(org: string): Promise<{
    versions?: Record<string, string>;
    recording: boolean;
    provider?: { name: string; enabled: boolean };
    openai?: { name: string; enabled: boolean };
    drawProvider?: { name: string; enabled: boolean };
    retention: 30 | 90 | 365 | null;
    export?: { state: "Preparing" | "Ready" | "Failed"; expiresAt?: string; parts: string[] };
    deletion?: { eraseAt: string; items: string[] };
    support?: {
      places: { id: string; name: string }[];
      grants: { id: string; name: string; expiresAt: string }[];
      visits: { id: string; name: string; at: string }[];
    };
  }>;
  change(
    org: string,
    action:
      | {
          type: "recording" | "provider" | "openai" | "drawProvider";
          version?: string | undefined;
          enabled: boolean;
        }
      | { type: "retention"; days: 30 | 90 | 365 | null }
      | { type: "support"; place: string | null; hours: 24 | 72 }
      | { type: "revoke"; id: string }
      | { type: "export" | "delete" },
  ): Promise<void>;
  ownershipChoices?: boolean;
  download(part: string): Promise<void>;
}
export interface Plan {
  read(org: string): Promise<{
    status: "Trial" | "Active" | "Past due" | "Read only" | "Cancelled" | "Purchase order";
    trialEnds?: string;
    graceEnds?: string;
    cancelAt?: string;
    usage: {
      storageBytes: number;
      dailyBuilds: number;
      dailyScans: number;
      seats: number;
      places: number;
    };
    offers: { id: string; name: string; price: string }[];
    portal: boolean;
    invoices: { id: string; name: string }[];
  }>;
  // The adapter owns navigation and validates the destination against the billing provider.
  open(
    org: string,
    action: { type: "checkout" | "invoice"; id: string } | { type: "portal" },
  ): Promise<void>;
}
export interface Services {
  security?: Security;
  privacy?: Privacy;
  plan?: Plan;
}
