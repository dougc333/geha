import { defineConfig } from 'vite';
import { randomUUID } from 'node:crypto';
import { createReadStream, existsSync, mkdirSync, readFileSync, readdirSync, renameSync, statSync, writeFileSync } from 'node:fs';
import { join } from 'node:path';
import { fileURLToPath } from 'node:url';

const run = process.env.QC_RUN_DIR || '/Users/dc/geha/tmp/microsoft-pdf-html-qc/output/microsoft';
const reviews = process.env.QC_REVIEW_DIR || fileURLToPath(new URL('./reviews/', import.meta.url));
const padded = (n, width) => String(n).padStart(width, '0');
const pageDir = (n) => join(run, 'pages', 'page-' + padded(n, 4));
const label = (n) => 'page-' + padded(n, 3);
const json = (res, value, code = 200) => {
  res.writeHead(code, { 'Content-Type': 'application/json', 'Cache-Control': 'no-store' });
  res.end(JSON.stringify(value));
};
const assets = {
  'source.pdf': 'application/pdf', 'final.html': 'text/html; charset=utf-8',
  'source-render.png': 'image/png', 'source.png': 'image/png', 'final.png': 'image/png',
};
function serve(res, path, type) {
  if (!existsSync(path)) return json(res, { error: 'Artifact unavailable' }, 404);
  res.setHeader('Content-Security-Policy', "default-src 'none'; img-src 'self' data:; style-src 'unsafe-inline'; font-src 'self' data:; sandbox");
  res.writeHead(200, { 'Content-Type': type, 'Content-Length': statSync(path).size });
  createReadStream(path).pipe(res);
}
function manifest() {
  return readdirSync(join(run, 'pages')).filter((name) => /^page-\d{4}$/.test(name)).sort().map((name) => {
    const page = Number(name.slice(5));
    const html = join(pageDir(page), 'final.html');
    const png = join(pageDir(page), 'final.png');
    const size = existsSync(png) ? readFileSync(png).subarray(16, 24) : null;
    const markup = existsSync(html) ? readFileSync(html, 'utf8') : '';
    const dimensions = /(?:html\s*,\s*body|body)\s*\{[^}]*?width:\s*(\d+)px[^}]*?height:\s*(\d+)px/i.exec(markup);
    return { page, html: existsSync(html), pdf: existsSync(join(pageDir(page), 'source.pdf')),
      width: Number(dimensions?.[1]) || size?.readUInt32BE(0) || 1188,
      height: Number(dimensions?.[2]) || size?.readUInt32BE(4) || 1548 };
  });
}
function readState(path, fallback) {
  return existsSync(path) ? JSON.parse(readFileSync(path, 'utf8')) : fallback;
}
function save(path, data) {
  mkdirSync(reviews, { recursive: true });
  const tmp = join(reviews, '.' + randomUUID() + '.tmp');
  writeFileSync(tmp, JSON.stringify(data, null, 2) + '\n');
  renameSync(tmp, path);
}
async function handle(req, res, next) {
  const pathname = new URL(req.url, 'http://localhost').pathname;
  const pdfData = /^\/pdf-data\/(standard_fonts|cmaps|wasm)\/([\w.-]+\.(?:pfb|ttf|bcmap|wasm))$/.exec(pathname);
  if (req.method === 'GET' && pdfData) {
    const root = fileURLToPath(new URL('./node_modules/pdfjs-dist/', import.meta.url));
    return serve(res, join(root, pdfData[1], pdfData[2]), pdfData[2].endsWith('.wasm') ? 'application/wasm' : 'application/octet-stream');
  }
  if (!pathname.startsWith('/qc/')) return next();
  try {
    if (req.method === 'GET' && pathname === '/qc/input.pdf') return serve(res, join(run, 'input.pdf'), assets['source.pdf']);
    if (req.method === 'GET' && pathname === '/qc/pages') return json(res, manifest());
    const asset = /^\/qc\/pages\/(\d{1,4})\/([\w.-]+)$/.exec(pathname);
    if (req.method === 'GET' && asset && Object.hasOwn(assets, asset[2])) {
      return serve(res, join(pageDir(Number(asset[1])), asset[2]), assets[asset[2]]);
    }
    const review = /^\/qc\/review\/(\d{1,4})$/.exec(pathname);
    if (!review) return json(res, { error: 'Unknown review route' }, 404);
    const page = Number(review[1]);
    if (!existsSync(pageDir(page))) return json(res, { error: 'Unknown page' }, 404);
    const errorFile = join(reviews, label(page) + '-error.json');
    const approvalFile = join(reviews, label(page) + '-approval.json');
    let action;
    if (req.method === 'POST') {
      if (req.headers.origin !== 'http://' + req.headers.host || !req.headers['content-type']?.startsWith('application/json')) {
        return json(res, { error: 'Review changes require the local app origin' }, 403);
      }
      let input = '';
      for await (const chunk of req) {
        input += chunk;
        if (input.length > 8192) return json(res, { error: 'Request too large' }, 413);
      }
      try { action = JSON.parse(input); }
      catch { return json(res, { error: 'Invalid JSON' }, 400); }
    } else if (req.method !== 'GET') return json(res, { error: 'Unsupported method' }, 405);
    let approval = readState(approvalFile, { approved: false });
    const errors = readState(errorFile, { page, coordinateSpace: 'normalized top-left', boxes: [] });
    const now = new Date().toISOString();
    if (action?.type === 'add') {
      const { view, x, y, width, height } = action.box || {};
      if (!['input', 'pdf', 'html'].includes(view) || ![x,y,width,height].every(Number.isFinite)
        || x < 0 || y < 0 || width <= 0 || height <= 0 || x + width > 1.000001 || y + height > 1.000001) {
        return json(res, { error: 'Invalid error box' }, 400);
      }
      errors.boxes.push({ id: randomUUID(), view, x, y, width, height, createdAt: now });
      save(errorFile, errors);
      if (approval.approved) {
        approval = { page, approved: false, updatedAt: now };
        save(approvalFile, approval);
      }
    } else if (action?.type === 'remove') {
      errors.boxes = errors.boxes.filter((box) => box.id !== action.id);
      save(errorFile, errors);
    } else if (action?.type === 'approve' || action?.type === 'reopen') {
      if (action.type === 'approve' && errors.boxes.length) return json(res, { error: 'Remove open error boxes before approving' }, 409);
      approval = { page, approved: action.type === 'approve', updatedAt: now };
      save(approvalFile, approval);
    } else if (req.method === 'POST') return json(res, { error: 'Unknown review action' }, 400);
    json(res, { page, approved: approval.approved && !errors.boxes.length, boxes: errors.boxes, errorFile: label(page) + '-error.json' });
  } catch (error) {
    console.error(error);
    json(res, { error: 'Could not access the QC artifacts or save the review' }, 500);
  }
}

export default defineConfig({
  plugins: [{
    name: 'local-qc',
    configureServer(server) { server.middlewares.use(handle); },
    configurePreviewServer(server) { server.middlewares.use(handle); },
  }],
  server: { port: 5186, strictPort: true },
  preview: { port: 5186, strictPort: true },
});
