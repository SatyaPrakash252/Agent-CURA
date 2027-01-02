import { execFileSync } from 'node:child_process';
import fs from 'node:fs';
import http from 'node:http';
import path from 'node:path';
import { createRequire } from 'node:module';

const require = createRequire(import.meta.url);
const frontendDir = path.resolve(import.meta.dirname, '..');
const outDir = path.join(process.env.TEMP || '/tmp', 'cura-primitives-harness');
fs.mkdirSync(outDir, { recursive: true });

// 1. Compile Tailwind CSS strictly using project tokens & tailwind.config.ts
const cssEntry = path.join(outDir, 'harness.css');
const cssOut = path.join(outDir, 'bundle.css');
const globalsPath = path.join(frontendDir, 'src/app/globals.css').replace(/\\/g, '/');
fs.writeFileSync(cssEntry, `@import "${globalsPath}";\n`);

const twBin = path.join(
  frontendDir,
  'node_modules/.bin',
  process.platform === 'win32' ? 'tailwindcss.cmd' : 'tailwindcss'
);
execFileSync(
  process.platform === 'win32' ? 'cmd.exe' : twBin,
  [
    ...(process.platform === 'win32' ? ['/c', twBin] : []),
    '-c',
    path.join(frontendDir, 'tailwind.config.ts'),
    '-i',
    cssEntry,
    '-o',
    cssOut,
  ],
  { cwd: frontendDir, stdio: 'inherit' }
);

// 2. Transpile harness TSX & UI components via installed TypeScript compiler, then bundle with Next's webpack
const ts = require(path.join(frontendDir, 'node_modules/typescript'));
const webpackMod = require(path.join(frontendDir, 'node_modules/next/dist/compiled/webpack/webpack.js'));
webpackMod.init();
const webpack = webpackMod.webpack;

const tsOutDir = path.join(outDir, 'tsc');
fs.rmSync(tsOutDir, { recursive: true, force: true });
fs.mkdirSync(tsOutDir, { recursive: true });

const sources = [
  path.join(frontendDir, 'tests/harness.tsx'),
  path.join(frontendDir, 'src/lib/reducedMotion.ts'),
  ...fs.readdirSync(path.join(frontendDir, 'src/components/ui')).map((f) => path.join(frontendDir, 'src/components/ui', f)),
  ...fs.readdirSync(path.join(frontendDir, 'src/components/icons')).map((f) => path.join(frontendDir, 'src/components/icons', f)),
].filter((p) => p.endsWith('.ts') || p.endsWith('.tsx'));

const program = ts.createProgram(sources, {
  jsx: ts.JsxEmit.ReactJSX,
  target: ts.ScriptTarget.ES2020,
  module: ts.ModuleKind.ESNext,
  moduleResolution: ts.ModuleResolutionKind.Bundler,
  esModuleInterop: true,
  allowSyntheticDefaultImports: true,
  skipLibCheck: true,
  strict: true,
  outDir: tsOutDir,
  rootDir: frontendDir,
});
program.emit();

// Bundle transpiled JS via webpack memory/temp compiler
await new Promise((resolve, reject) => {
  const compiler = webpack({
    mode: 'development',
    entry: path.join(tsOutDir, 'tests/harness.js'),
    output: { path: outDir, filename: 'bundle.js' },
    resolve: {
      extensions: ['.js'],
      modules: [path.join(frontendDir, 'node_modules'), 'node_modules'],
    },
    devtool: false,
  });
  compiler.run((err, stats) => {
    if (err) return reject(err);
    if (stats?.hasErrors()) {
      return reject(new Error(stats.toString({ errors: true })));
    }
    resolve(undefined);
  });
});

// Copy CSS & HTML template
const html = `<!doctype html>
<html lang="en">
<head>
  <meta charset="utf-8" />
  <meta name="viewport" content="width=device-width, initial-scale=1" />
  <title>CURA Phase 2 Primitives Harness</title>
  <link rel="stylesheet" href="/bundle.css" />
</head>
<body class="bg-paper text-ink antialiased">
  <div id="root"></div>
  <script src="/bundle.js"></script>
</body>
</html>`;
fs.writeFileSync(path.join(outDir, 'index.html'), html);

const port = Number(process.env.HARNESS_PORT || 3102);
const server = http.createServer((req, res) => {
  if (req.url === '/bundle.css') {
    res.writeHead(200, { 'Content-Type': 'text/css' });
    fs.createReadStream(cssOut).pipe(res);
    return;
  }
  if (req.url === '/bundle.js') {
    res.writeHead(200, { 'Content-Type': 'application/javascript' });
    fs.createReadStream(path.join(outDir, 'bundle.js')).pipe(res);
    return;
  }
  res.writeHead(200, { 'Content-Type': 'text/html' });
  fs.createReadStream(path.join(outDir, 'index.html')).pipe(res);
});

server.listen(port, '127.0.0.1', () => {
  console.log(`Primitives harness ready at http://127.0.0.1:${port}`);
});
