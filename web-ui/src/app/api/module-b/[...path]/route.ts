import { serviceProxy } from "@/lib/serviceProxy";

/**
 * Proxy to the Module B service (module_b/service).
 *
 *   MODULE_B_URL    service base URL (default http://127.0.0.1:8100)
 *   MODULE_B_TOKEN  sent as "Authorization: Bearer …" when set
 */
const proxy = serviceProxy({
  name: "Module B",
  baseUrl: process.env.MODULE_B_URL ?? "http://127.0.0.1:8100",
  token: process.env.MODULE_B_TOKEN,
  allowed:
    /^(health|templates|classify|exports|exports\/[0-9a-f]{32}\/files\/[\w.-]+(\/[\w.-]+)*|furniture(\/[0-9a-f]{32}(\/calibrate|\/files\/[\w.-]+(\/[\w.-]+)*)?)?)$/,
  // Output files never change for a given path (calibration writes new names).
  immutable: /\/files\//,
});

export { proxy as GET, proxy as POST, proxy as DELETE };
