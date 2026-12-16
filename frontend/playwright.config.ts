import { defineConfig } from "@playwright/test";
import path from "node:path";
import { fileURLToPath } from "node:url";

const HERE = path.dirname(fileURLToPath(import.meta.url));
const PYTHON = path.resolve(HERE, "../../.conda/envs/irs_chat/python.exe");
const BACKEND_SCRIPT = path.resolve(HERE, "tests/mock_backend.py");

export default defineConfig({
  testDir: "./tests",
  timeout: 45_000,
  expect: {
    timeout: 10_000,
  },
  fullyParallel: false,
  workers: 1,
  reporter: [["list"]],
  webServer: {
    command: `"${PYTHON}" "${BACKEND_SCRIPT}"`,
    url: "http://127.0.0.1:5055/health/ready",
    reuseExistingServer: false,
    timeout: 30_000,
  },
  use: {
    channel: "chrome",
    headless: true,
    viewport: { width: 1366, height: 768 },
    ignoreHTTPSErrors: true,
  },
});
