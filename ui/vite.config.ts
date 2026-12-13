import { defineConfig, type Plugin } from 'vite';
import { viteSingleFile } from 'vite-plugin-singlefile';
import path from 'node:path';

const ESSENTIAL_KATEX_FONTS = new Set([
  'KaTeX_AMS-Regular.woff2',
  'KaTeX_Caligraphic-Regular.woff2',
  'KaTeX_Main-Bold.woff2',
  'KaTeX_Main-Italic.woff2',
  'KaTeX_Main-Regular.woff2',
  'KaTeX_Math-Italic.woff2',
  'KaTeX_Size1-Regular.woff2',
  'KaTeX_Size2-Regular.woff2',
  'KaTeX_Size3-Regular.woff2',
  'KaTeX_Size4-Regular.woff2',
]);

/**
 * Strip redundant .woff/.ttf fallbacks and rarely-used decorative font faces
 * from KaTeX CSS (keeping all 10 core math/AMS/Caligraphic/Size woff2 fonts),
 * and switch font-display from block -> swap so math fonts never block paint.
 */
function optimizeKatexCss(): Plugin {
  return {
    name: 'optimize-katex-css',
    enforce: 'pre',
    transform(code, id) {
      if (!id.replace(/\\/g, '/').endsWith('katex/dist/katex.min.css')) {
        return null;
      }
      const optimized = code
        .replace(/@font-face\{[^}]+\}/g, (block) => {
          const m = /fonts\/(KaTeX_[^.)]+\.woff2)/.exec(block);
          if (!m || !ESSENTIAL_KATEX_FONTS.has(m[1])) {
            return '';
          }
          return block
            .replace(
              /url\(([^)]+\.woff2)\) format\("woff2"\)(?:,url\([^)]+\.(?:woff|ttf)\) format\("(?:woff|truetype)"\))+/g,
              'url($1) format("woff2")'
            )
            .replace(/font-display:block/g, 'font-display:swap');
        });
      return { code: optimized, map: null };
    },
  };
}

export default defineConfig({
  plugins: [optimizeKatexCss(), viteSingleFile()],
  esbuild: {
    jsx: 'automatic',
    jsxImportSource: 'preact',
  },
  build: {
    outDir: path.resolve(__dirname, '../dist'),
    emptyOutDir: true,
    target: 'es2022',
    minify: 'esbuild',
    cssMinify: true,
    assetsInlineLimit: 100 * 1024 * 1024,
    rollupOptions: {
      output: {
        inlineDynamicImports: true,
      },
    },
  },
});
