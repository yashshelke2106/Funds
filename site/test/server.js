// A static file server that behaves like GitHub Pages: the site lives under /Funds/, and every answer allows other origins.
//   node test/server.js 8000   ->   http://localhost:8000/Funds/
import { createReadStream, existsSync, statSync } from "node:fs";
import { createServer } from "node:http";
import { extname, join, normalize, sep } from "node:path";
import { fileURLToPath } from "node:url";

const SITE = fileURLToPath(new URL("..", import.meta.url));
const TYPES = { ".html": "text/html; charset=utf-8", ".js": "text/javascript; charset=utf-8", ".css": "text/css; charset=utf-8",
  ".json": "application/json", ".svg": "image/svg+xml", ".woff2": "font/woff2", ".txt": "text/plain; charset=utf-8" };

export function serve(port = 0, { prefix = "/Funds/", broken = () => false, pages = {} } = {}) {
  const server = createServer((req, res) => {
    const path = decodeURIComponent(new URL(req.url, "http://x").pathname);
    if (pages[path]) return res.writeHead(200, { "Content-Type": TYPES[".html"] }).end(pages[path]);
    const file = join(SITE, normalize(path.slice(prefix.length) || "index.html"));
    const inside = path.startsWith(prefix) && file.startsWith(SITE.endsWith(sep) ? SITE : SITE + sep) && !file.includes("node_modules");
    if (!inside || broken(path) || !existsSync(file) || !statSync(file).isFile()) return res.writeHead(404, { "Access-Control-Allow-Origin": "*" }).end("not found");
    res.writeHead(200, { "Content-Type": TYPES[extname(file)] ?? "application/octet-stream", "Access-Control-Allow-Origin": "*", "Cache-Control": "no-store" });
    return createReadStream(file).pipe(res);
  });
  return new Promise((done) => {
    server.listen(port, "127.0.0.1", () => done({ url: `http://127.0.0.1:${server.address().port}${prefix}`, close: () => server.close() }));
  });
}

if (process.argv[1] === fileURLToPath(import.meta.url)) {
  const { url } = await serve(Number(process.argv[2]) || 8000);
  console.log(`Serving the site at ${url}  (Ctrl+C stops it)`);
}
