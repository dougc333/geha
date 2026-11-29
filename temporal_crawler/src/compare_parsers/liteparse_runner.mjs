import { writeFileSync } from "node:fs";
import { pathToFileURL } from "node:url";

const [sdkPath, sourcePath, outputPath, tableModel] = process.argv.slice(2);
if (!sdkPath || !sourcePath || !outputPath) {
  throw new Error("usage: liteparse_runner.mjs <sdk> <source.pdf> <output.json> [table-model]");
}

const { LiteParse } = await import(pathToFileURL(sdkPath).href);
const parser = new LiteParse({
  extractBlocks: true,
  outputFormat: "json",
  quiet: true,
  ...(tableModel ? { tableModel } : {}),
});

try {
  const result = await parser.parse(sourcePath);
  const pages = result.pages.map((page) => ({
    pageNum: page.pageNum,
    width: page.width,
    height: page.height,
    blocks: (page.blocks ?? []).map((block) => ({
      kind: block.kind,
      bbox: block.bbox,
    })),
  }));
  writeFileSync(outputPath, JSON.stringify({ pages }, null, 2));
} finally {
  parser.close();
}
