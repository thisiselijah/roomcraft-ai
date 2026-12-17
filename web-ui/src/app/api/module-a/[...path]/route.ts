import { serviceProxy } from "@/lib/serviceProxy";

/**
 * Proxy to the Module A service (module_a/service): a phone video of a room
 * -> a metric point cloud, returned to the browser and not kept by the service.
 *
 *   MODULE_A_URL    service base URL (default http://127.0.0.1:8120)
 *   MODULE_A_TOKEN  sent as "Authorization: Bearer …" when set
 */
const proxy = serviceProxy({
  name: "Module A",
  baseUrl: process.env.MODULE_A_URL ?? "http://127.0.0.1:8120",
  token: process.env.MODULE_A_TOKEN,
  allowed: /^(health|jobs(\/[0-9a-f]{32}(\/room\.ply)?)?)$/,
});

export { proxy as GET, proxy as POST, proxy as DELETE };
