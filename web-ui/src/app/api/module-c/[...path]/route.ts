import { serviceProxy } from "@/lib/serviceProxy";

/**
 * Proxy to the Module C service (module_c/service): Chinese placement
 * instructions -> verified poses.
 *
 *   MODULE_C_URL    service base URL (default http://127.0.0.1:8110)
 *   MODULE_C_TOKEN  sent as "Authorization: Bearer …" when set
 */
const proxy = serviceProxy({
  name: "Module C",
  baseUrl: process.env.MODULE_C_URL ?? "http://127.0.0.1:8110",
  token: process.env.MODULE_C_TOKEN,
  allowed:
    /^(health|chat|assets(\/[a-z][a-z0-9_]*)?|rooms(\/[\w-]+(\/placements)?)?|placements\/[0-9a-f]{32}(\/files\/[\w.-]+(\/[\w.-]+)*)?)$/,
});

export { proxy as GET, proxy as POST, proxy as DELETE };
