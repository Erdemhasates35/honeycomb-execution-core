import test from "node:test";
import assert from "node:assert/strict";
import { createServer } from "node:http";
import { ExecutionRouter } from "../execution/execution_router.js";
import { createExecutionHttpHandler } from "../nexus_http_server.js";

const CONTROL_TOKEN = "honeycomb-test-control-token-32-bytes";

async function withApi(
  optimizerConfig: { endpoint?: string; token?: string; timeoutMs?: number },
  run: (baseUrl: string) => Promise<void>,
): Promise<void> {
  const router = new ExecutionRouter({ mode: "PAPER" });
  const server = createServer(createExecutionHttpHandler(router, CONTROL_TOKEN, [], optimizerConfig));
  await new Promise<void>((resolve, reject) => {
    server.once("error", reject);
    server.listen(0, "127.0.0.1", () => resolve());
  });
  const address = server.address();
  if (!address || typeof address === "string") throw new Error("test_server_address_unavailable");
  try {
    await run("http://127.0.0.1:" + address.port);
  } finally {
    await new Promise<void>((resolve, reject) => {
      server.close((error) => error ? reject(error) : resolve());
    });
  }
}

test("NVIDIA optimizer route requires the control API bearer token", async () => {
  await withApi({ endpoint: "", token: "" }, async (baseUrl) => {
    const response = await fetch(baseUrl + "/optimization/capital-allocation", {
      method: "POST",
      headers: { "content-type": "application/json" },
      body: JSON.stringify({}),
    });
    assert.equal(response.status, 401);
    const payload = await response.json() as { error?: string };
    assert.equal(payload.error, "unauthorized");
  });
});

test("NVIDIA optimizer route fails explicitly when the service is not configured", async () => {
  await withApi({ endpoint: "", token: "" }, async (baseUrl) => {
    const response = await fetch(baseUrl + "/optimization/capital-allocation", {
      method: "POST",
      headers: {
        authorization: "Bearer " + CONTROL_TOKEN,
        "content-type": "application/json",
      },
      body: JSON.stringify({}),
    });
    assert.equal(response.status, 503);
    const payload = await response.json() as { error?: string };
    assert.equal(payload.error, "nvidia_optimizer_not_configured");
  });
});

test("NVIDIA frontier route fails explicitly when the service is not configured", async () => {
  await withApi({ endpoint: "", token: "" }, async (baseUrl) => {
    const response = await fetch(baseUrl + "/optimization/capital-allocation/frontier", {
      method: "POST",
      headers: {
        authorization: "Bearer " + CONTROL_TOKEN,
        "content-type": "application/json",
      },
      body: JSON.stringify({}),
    });
    assert.equal(response.status, 503);
    const payload = await response.json() as { error?: string };
    assert.equal(payload.error, "nvidia_optimizer_not_configured");
  });
});
