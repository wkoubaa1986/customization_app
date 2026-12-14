import {build} from "esbuild";
import {writeFile} from "node:fs/promises";
const result = await build({entryPoints: ["session.js"], bundle: true, minify: true, format: "esm", platform: "browser", write: false});
const script = result.outputFiles[0].text.replace(/<\/script/gi, "<\\/script");
await writeFile("../session_widget.html", `<!doctype html><html lang="fr"><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1"><title>Session Articles</title><body><script type="module">${script}</script></body></html>`);
