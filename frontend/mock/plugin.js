import { createMockApi } from "./server.js";

const DELAY_MS = 350;

async function readBody(request) {
  const chunks = [];
  for await (const chunk of request) chunks.push(chunk);
  return Buffer.concat(chunks);
}

/** Answers /api from memory. Start with MOCK_EMPTY=1 for an empty tray. */
export function mockApiPlugin() {
  const api = createMockApi({ empty: process.env.MOCK_EMPTY === "1" });
  return {
    name: "invoice-intake-mock-api",
    apply: "serve",
    configureServer(server) {
      server.middlewares.use("/api", async (request, response) => {
        const bytes = await readBody(request);
        const isFile = request.headers["content-type"] === "application/octet-stream";
        const answer = api.handle({
          method: request.method,
          url: request.originalUrl,
          body: isFile ? bytes : bytes.toString("utf8"),
        });
        await new Promise((resolve) => setTimeout(resolve, DELAY_MS));
        if (answer.bytes) {
          response.writeHead(200, {
            "Content-Type": "application/octet-stream",
            "Content-Disposition": `attachment; filename*=UTF-8''${encodeURIComponent(answer.name)}`,
          });
          response.end(answer.bytes);
          return;
        }
        response.writeHead(answer.status, { "Content-Type": "application/json" });
        response.end(JSON.stringify(answer.body));
      });
    },
  };
}
