import fs from "node:fs";
import path from "node:path";

const rawBackendUrl = (process.env.BACKEND_URL || "").trim().replace(/\/+$/, "");

if (process.env.VERCEL && !rawBackendUrl) {
  console.error(
    "Missing BACKEND_URL environment variable. Set BACKEND_URL in Vercel Project Settings to your remote backend URL (e.g. https://your-backend.onrender.com)."
  );
  process.exit(1);
}

if (rawBackendUrl && !/^https?:\/\/.+/i.test(rawBackendUrl)) {
  console.error(`Invalid BACKEND_URL "${rawBackendUrl}". Expected http:// or https:// URL.`);
  process.exit(1);
}

const configPath = path.resolve("frontend", "config.js");
const content = `window.APP_CONFIG = {\n  apiBaseUrl: ${JSON.stringify(rawBackendUrl)},\n};\n`;
fs.writeFileSync(configPath, content, "utf8");
console.log(`Wrote ${configPath} with apiBaseUrl=${rawBackendUrl || "(same-origin)"}`);
