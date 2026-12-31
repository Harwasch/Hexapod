/// <reference types="vite/client" />

import type { CesiumSceneManager } from "./cesium/CesiumSceneManager";

declare global {
  const CESIUM_BASE_URL: string;

  interface Window {
    /** Development-only handle to the scene manager for debugging and browser automation. */
    __twin?: CesiumSceneManager | undefined;
  }

  interface ImportMetaEnv {
    readonly VITE_STAFF_LOGIN?: string;
    readonly VITE_ENABLE_LAND_EXPLORATION?: string;
    readonly VITE_LAND_OIDC_AUTHORITY?: string;
    readonly VITE_LAND_OIDC_CLIENT_ID?: string;
    readonly VITE_LAND_OIDC_AUDIENCE?: string;
    readonly VITE_CESIUM_ION_ACCESS_TOKEN?: string;
    readonly VITE_DEFAULT_SPLAT_ASSET_ID?: string;
    readonly VITE_DEFAULT_MESH_ASSET_ID?: string;
    readonly VITE_DEFAULT_POINTCLOUD_ASSET_ID?: string;
    readonly VITE_API_BASE_URL?: string;
    readonly VITE_NEON_AUTH_URL?: string;
    readonly VITE_OFFLINE_CATALOG_URL?: string;
    readonly VITE_ENABLE_PHOTOREALISTIC?: string;
    readonly VITE_ENABLE_DEV_TOOLS?: string;
    readonly VITE_SPLAT_GPU_MOTION?: string;
    readonly VITE_ENABLE_DRONE_EXPORT?: string;
    /** Public by design (a DSN only lets a page send events): src/lib/errorReport.ts. */
    readonly VITE_SENTRY_DSN?: string;
    readonly VITE_SENTRY_ENVIRONMENT?: string;
    readonly VITE_RELEASE?: string;
  }
}

export {};
