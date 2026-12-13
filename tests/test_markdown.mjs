import assert from 'node:assert/strict';
import fs from 'node:fs';
import path from 'node:path';
import { pathToFileURL } from 'node:url';

// Compile markdown.ts via esbuild (bundled inside Vite) into a temp mjs module for direct testing
const uiDir = path.resolve(import.meta.dirname, '..', 'ui');
const esbuild = await import(pathToFileURL(path.join(uiDir, 'node_modules', 'esbuild', 'lib', 'main.js')).href);
const outFile = path.join(import.meta.dirname, '.markdown.test.bundle.mjs');

await esbuild.build({
  entryPoints: [path.join(uiDir, 'src', 'markdown.ts')],
  outfile: outFile,
  bundle: true,
  format: 'esm',
  platform: 'node',
});

try {
  const { renderMarkdown, parseUnifiedDiff, extractReviewFindings } = await import(pathToFileURL(outFile).href);

  // 1. C2: Must never infinite-loop on incomplete headings/lists/math
  const edgeInputs = ['# ', '## ', '### ', '- ', '* ', '1. ', '$$unclosed', '```ts\nunclosed', '>', ''];
  for (const inp of edgeInputs) {
    const t0 = performance.now();
    const out = renderMarkdown(inp);
    const dt = performance.now() - t0;
    assert.ok(dt < 200, `Slow/hung render on ${JSON.stringify(inp)}: ${dt}ms`);
    assert.equal(typeof out, 'string');
  }

  // 2. M1: Link with inline code/formatting must NOT corrupt HTML attribute structure
  const linkHtml = renderMarkdown('[`name`](https://example.org/path) and [P0 check](https://example.org/P0)');
  assert.ok(!linkHtml.includes('href="https://example.org/<'), `Attribute corrupted: ${linkHtml}`);
  assert.ok(linkHtml.includes('href="https://example.org/P0"'), `URL mutated: ${linkHtml}`);

  // 3. N3: Inline backtick $$...$$ must stay literal code, not display math
  const tickMath = renderMarkdown('Use `$$x^2$$` literally, while $$E = mc^2$$ renders math.');
  assert.ok(tickMath.includes('<code class="md-inline-code">$$x^2$$</code>'), `Inline backtick corrupted: ${tickMath}`);
  assert.ok(tickMath.includes('katex-display'), `Display math missing: ${tickMath}`);

  // 4. N3: Code highlighter must not break strings containing // or #
  const codeHtml = renderMarkdown('```python\nurl = "https://example.com/#frag" # real comment\n```');
  assert.ok(codeHtml.includes('<span class="tok-str">&quot;https://example.com/#frag&quot;</span>'), `String split by comment: ${codeHtml}`);
  assert.ok(codeHtml.includes('<span class="tok-cmt"># real comment</span>'), `Comment missing: ${codeHtml}`);

  // 5. N3: Table cell with |x| inside math must not split into extra columns
  const tbl = renderMarkdown('| Expr | Value |\n| --- | --- |\n| $|x| = 1$ | ok |');
  assert.equal((tbl.match(/<td>/g) || []).length, 2, `Table split math pipe: ${tbl}`);

  // 6. M8: Untracked file diff without `diff --git` header parses as its own file
  const diff = parseUnifiedDiff('--- /dev/null\n+++ b/src/new_file.ts\n@@ -0,0 +1,2 @@\n+const a = 1;\n+const b = 2;\n');
  assert.equal(diff.length, 1);
  assert.equal(diff[0].path, 'src/new_file.ts');
  assert.equal(diff[0].isUntracked, true);
  assert.equal(diff[0].additions, 2);
  assert.equal(diff[0].lines[diff[0].lines.length - 1].newNum, 2);

  // 7. Findings extractor
  const f = extractReviewFindings('P0: critical bug\n- [P1] warning\nP2: minor');
  assert.deepEqual(f, { p0: 1, p1: 1, p2: 1, total: 3 });

  console.log('All 7 markdown/diff/security regression tests passed!');
} finally {
  fs.rmSync(outFile, { force: true });
}
