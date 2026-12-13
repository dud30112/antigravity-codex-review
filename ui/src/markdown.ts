import katex from 'katex';

export function escapeHtml(s: string): string {
  return s
    .replace(/&/g, '&amp;')
    .replace(/</g, '&lt;')
    .replace(/>/g, '&gt;')
    .replace(/"/g, '&quot;')
    .replace(/'/g, '&#39;');
}

function renderMathSafe(tex: string, displayMode: boolean): string {
  try {
    return katex.renderToString(tex.trim(), {
      displayMode,
      throwOnError: false,
      strict: false,
      trust: false,
    });
  } catch {
    return `<code class="math-fallback">${escapeHtml(tex)}</code>`;
  }
}

const CODE_TOKEN_RE =
  /("(?:\\.|[^"\\])*"|'(?:\\.|[^'\\])*'|`(?:\\.|[^`\\])*`|\/\/[^\n]*|#[^\n]*|\b(?:const|let|var|function|return|async|await|import|export|from|type|interface|class|extends|implements|new|if|else|for|while|switch|case|break|continue|try|catch|finally|throw|def|elif|pass|with|as|yield|lambda|None|True|False|true|false|null|undefined|pub|fn|struct|enum|impl|match|mut|ref|use|mod|crate)\b|\b\d+(?:\.\d+)?\b)/g;

function highlightCode(code: string, lang: string): string {
  if (lang === 'diff') {
    return escapeHtml(code)
      .split('\n')
      .map((line) => {
        if (line.startsWith('+') && !line.startsWith('+++')) return `<span class="tok-add">${line}</span>`;
        if (line.startsWith('-') && !line.startsWith('---')) return `<span class="tok-del">${line}</span>`;
        if (line.startsWith('@@')) return `<span class="tok-hunk">${line}</span>`;
        return line;
      })
      .join('\n');
  }

  let out = '';
  let last = 0;
  CODE_TOKEN_RE.lastIndex = 0;
  let m: RegExpExecArray | null;
  while ((m = CODE_TOKEN_RE.exec(code)) !== null) {
    if (m.index > last) {
      out += escapeHtml(code.slice(last, m.index));
    }
    const tok = m[0];
    const esc = escapeHtml(tok);
    if (tok.startsWith('//') || tok.startsWith('#')) {
      out += `<span class="tok-cmt">${esc}</span>`;
    } else if (tok.startsWith('"') || tok.startsWith("'") || tok.startsWith('`')) {
      out += `<span class="tok-str">${esc}</span>`;
    } else if (/^\d/.test(tok)) {
      out += `<span class="tok-num">${esc}</span>`;
    } else {
      out += `<span class="tok-kw">${esc}</span>`;
    }
    last = m.index + tok.length;
  }
  if (last < code.length) out += escapeHtml(code.slice(last));
  return out;
}

/**
 * Format plain text ONLY (never called on already-generated HTML tags/attributes).
 */
function formatPlainText(plain: string): string {
  let s = escapeHtml(plain);
  s = s.replace(/\*\*([^*\n]+)\*\*/g, '<strong>$1</strong>');
  s = s.replace(/~~([^~\n]+)~~/g, '<del>$1</del>');
  s = s.replace(/(^|[\s(])\*([^*\n]+)\*(?=[\s).,!?:;]|$)/g, '$1<em>$2</em>');
  s = s.replace(
    /(^|[\s(])\[?(P0|P1|P2)\]?(?=[:：\s]|$)/g,
    (_, pre: string, lvl: string) =>
      `${pre}<span class="sev-badge sev-${lvl.toLowerCase()}">${lvl}</span>`
  );
  return s;
}

/**
 * Single-pass inline tokenizer: separates code spans, inline math, safe links,
 * and plain text so regexes NEVER corrupt HTML attributes (fixes M1).
 */
function renderInline(raw: string): string {
  const tokenRe =
    /`([^`\n]+)`|\\\((.+?)\\\)|\$(?!\$)([^$\n]+?)\$|\[([^\]]+)\]\(((?:https?:\/\/|file:\/\/\/)[^)\s]+)\)/g;

  let out = '';
  let last = 0;
  let m: RegExpExecArray | null;

  while ((m = tokenRe.exec(raw)) !== null) {
    if (m.index > last) {
      out += formatPlainText(raw.slice(last, m.index));
    }

    if (m[1] !== undefined) {
      // Inline code
      out += `<code class="md-inline-code">${escapeHtml(m[1])}</code>`;
    } else if (m[2] !== undefined) {
      // \( ... \) inline math
      out += renderMathSafe(m[2], false);
    } else if (m[3] !== undefined) {
      // $ ... $ inline math (avoid plain currency like $100)
      const tex = m[3];
      if (/^\s*\d/.test(tex) && !/[\\^_{}=+\-*/()]/.test(tex)) {
        out += formatPlainText(m[0]);
      } else {
        out += renderMathSafe(tex, false);
      }
    } else if (m[4] !== undefined && m[5] !== undefined) {
      // Safe link [label](url)
      const labelHtml = formatPlainText(m[4]);
      const url = m[5];
      const safeHref = escapeHtml(url);
      if (url.startsWith('file:///')) {
        out += `<a class="md-file-link" href="#" data-open-file="${safeHref}">${labelHtml}</a>`;
      } else {
        out += `<a class="md-link" href="${safeHref}" target="_blank" rel="noopener noreferrer">${labelHtml}</a>`;
      }
    }

    last = m.index + m[0].length;
  }

  if (last < raw.length) {
    out += formatPlainText(raw.slice(last));
  }
  return out;
}

function splitTableRow(row: string): string[] {
  const trimmed = row.trim().replace(/^\|/, '').replace(/\|$/, '');
  const cells: string[] = [];
  let cur = '';
  let inCode = false;
  let inMath = false;
  for (let i = 0; i < trimmed.length; i++) {
    const ch = trimmed[i];
    if (ch === '`' && !inMath) inCode = !inCode;
    else if (ch === '$' && !inCode && trimmed[i - 1] !== '\\') inMath = !inMath;
    else if (ch === '|' && !inCode && !inMath) {
      cells.push(cur.trim());
      cur = '';
      continue;
    }
    cur += ch;
  }
  cells.push(cur.trim());
  return cells;
}

const BLOCK_SENTINEL = '@@ACR_BLK_';

/**
 * Render Markdown + KaTeX math + P0/P1/P2 badges into safe HTML.
 * Guarantees forward progress on every loop iteration (impossible to hang).
 */
export function renderMarkdown(source: string): string {
  if (!source) return '';
  const blocks: string[] = [];
  const holdBlock = (html: string) => {
    const id = blocks.length;
    blocks.push(html);
    return `\n${BLOCK_SENTINEL}${id}@@\n`;
  };

  let text = source.replace(/\r\n/g, '\n');

  // 1. Fenced code blocks first
  text = text.replace(/```([a-zA-Z0-9_+-]*)\n([\s\S]*?)```/g, (_, langRaw: string, code: string) => {
    const lang = (langRaw || 'text').toLowerCase();
    const trimmed = code.replace(/\n$/, '');
    const highlighted = highlightCode(trimmed, lang);
    const encoded = encodeURIComponent(trimmed);
    return holdBlock(
      `<div class="md-code-wrap"><div class="md-code-head"><span class="md-code-lang">${escapeHtml(lang)}</span><button type="button" class="md-copy-btn" data-copy="${encoded}">Copy</button></div><pre class="md-pre"><code>${highlighted}</code></pre></div>`
    );
  });

  // 2. Display math blocks ($$ ... $$ and \[ ... \]) — skip inline backtick code spans!
  if (text.includes('$$') || text.includes('\\[')) {
    const inlineMasks: string[] = [];
    text = text.replace(/`[^`\n]+`/g, (m) => {
      const idx = inlineMasks.length;
      inlineMasks.push(m);
      return `@@ACR_IC_${idx}@@`;
    });

    const wrapMathBlock = (tex: string) => {
      const encodedTex = encodeURIComponent(tex.trim());
      return holdBlock(
        `<div class="md-math-block"><button type="button" class="math-copy-btn" data-copy="${encodedTex}" title="Copy LaTeX">TeX</button>${renderMathSafe(tex, true)}</div>`
      );
    };

    text = text.replace(/\$\$([\s\S]+?)\$\$/g, (_, tex: string) => wrapMathBlock(tex));
    text = text.replace(/\\\[([\s\S]+?)\\\]/g, (_, tex: string) => wrapMathBlock(tex));

    text = text.replace(/@@ACR_IC_(\d+)@@/g, (_, idx) => inlineMasks[Number(idx)] ?? '');
  }

  // 3. Block-level Markdown parsing with guaranteed loop progress
  const lines = text.split('\n');
  const out: string[] = [];
  let i = 0;

  const isBlockStart = (ln: string) =>
    /^@@ACR_BLK_\d+@@$/.test(ln.trim()) ||
    /^(#{1,4})\s+\S/.test(ln) ||
    /^>\s?/.test(ln) ||
    /^\s*[-*+]\s+\S/.test(ln) ||
    /^\s*\d+\.\s+\S/.test(ln) ||
    /^(?:---|\*\*\*|___)\s*$/.test(ln.trim());

  while (i < lines.length) {
    const prevI = i;
    const line = lines[i];
    const trimmed = line.trim();

    if (/^@@ACR_BLK_(\d+)@@$/.test(trimmed)) {
      const idx = Number(trimmed.slice(BLOCK_SENTINEL.length, -2));
      out.push(blocks[idx] ?? '');
      i++;
      continue;
    }

    if (!trimmed) {
      i++;
      continue;
    }

    const hMatch = /^(#{1,4})\s+(.+)$/.exec(line);
    if (hMatch && hMatch[2].trim()) {
      const lvl = hMatch[1].length;
      out.push(`<h${lvl} class="md-h${lvl}">${renderInline(hMatch[2].trim())}</h${lvl}>`);
      i++;
      continue;
    }

    if (/^(?:---|\*\*\*|___)\s*$/.test(trimmed)) {
      out.push('<hr class="md-hr" />');
      i++;
      continue;
    }

    if (line.startsWith('>')) {
      const qLines: string[] = [];
      while (i < lines.length && lines[i].startsWith('>')) {
        qLines.push(lines[i].replace(/^>\s?/, ''));
        i++;
      }
      out.push(`<blockquote class="md-quote">${qLines.map(renderInline).join('<br />')}</blockquote>`);
      continue;
    }

    if (line.includes('|') && i + 1 < lines.length && /^\s*\|?[\s:-]+\|[\s|:-]*$/.test(lines[i + 1])) {
      const headers = splitTableRow(line);
      i += 2;
      const rows: string[][] = [];
      while (i < lines.length && lines[i].includes('|') && lines[i].trim()) {
        rows.push(splitTableRow(lines[i]));
        i++;
      }
      const thead = `<thead><tr>${headers.map((h) => `<th>${renderInline(h)}</th>`).join('')}</tr></thead>`;
      const tbody = `<tbody>${rows
        .map((r) => `<tr>${r.map((c) => `<td>${renderInline(c)}</td>`).join('')}</tr>`)
        .join('')}</tbody>`;
      out.push(`<div class="md-table-wrap"><table class="md-table">${thead}${tbody}</table></div>`);
      continue;
    }

    if (/^\s*[-*+]\s+\S/.test(line)) {
      const items: string[] = [];
      while (i < lines.length && /^\s*[-*+]\s+\S/.test(lines[i])) {
        items.push(`<li>${renderInline(lines[i].replace(/^\s*[-*+]\s+/, ''))}</li>`);
        i++;
      }
      out.push(`<ul class="md-list">${items.join('')}</ul>`);
      continue;
    }

    if (/^\s*\d+\.\s+\S/.test(line)) {
      const items: string[] = [];
      while (i < lines.length && /^\s*\d+\.\s+\S/.test(lines[i])) {
        items.push(`<li>${renderInline(lines[i].replace(/^\s*\d+\.\s+/, ''))}</li>`);
        i++;
      }
      out.push(`<ol class="md-list">${items.join('')}</ol>`);
      continue;
    }

    const pLines: string[] = [];
    while (i < lines.length && lines[i].trim() && !isBlockStart(lines[i])) {
      pLines.push(lines[i]);
      i++;
    }
    if (pLines.length === 0) {
      // Guaranteed progress fallback (prevents infinite loop on lines like "# ")
      out.push(`<p class="md-p">${renderInline(line)}</p>`);
      i = prevI + 1;
      continue;
    }
    out.push(`<p class="md-p">${pLines.map(renderInline).join('<br />')}</p>`);
  }

  return out.join('\n');
}

export interface ReviewFindingsSummary {
  p0: number;
  p1: number;
  p2: number;
  total: number;
}

export function extractReviewFindings(text: string): ReviewFindingsSummary {
  if (!text) return { p0: 0, p1: 0, p2: 0, total: 0 };
  const stripped = text.replace(/```[\s\S]*?```/g, '');
  let p0 = 0;
  let p1 = 0;
  let p2 = 0;
  const re = /(?:^|[\s([*#-])(P0|P1|P2)(?:\]|\*)?(?=[:：\s]|$)/gm;
  let m: RegExpExecArray | null;
  while ((m = re.exec(stripped)) !== null) {
    if (m[1] === 'P0') p0++;
    else if (m[1] === 'P1') p1++;
    else if (m[1] === 'P2') p2++;
  }
  return { p0, p1, p2, total: p0 + p1 + p2 };
}

export interface DiffLine {
  type: 'add' | 'del' | 'hunk' | 'meta' | 'ctx';
  text: string;
  oldNum: number | null;
  newNum: number | null;
}

export interface ParsedDiffFile {
  path: string;
  isUntracked: boolean;
  additions: number;
  deletions: number;
  lines: DiffLine[];
}

export function parseUnifiedDiff(diffText: string): ParsedDiffFile[] {
  if (!diffText.trim()) return [];
  const files: ParsedDiffFile[] = [];
  let cur: ParsedDiffFile | null = null;
  let inHunk = false;
  let oldLine = 0;
  let newLine = 0;

  const rawLines = diffText.replace(/\r\n/g, '\n').replace(/\n$/, '').split('\n');
  for (let idx = 0; idx < rawLines.length; idx++) {
    const rawLine = rawLines[idx];

    if (rawLine.startsWith('diff --git ')) {
      const m = /^diff --git a\/(.+?) b\/(.+)$/.exec(rawLine);
      cur = {
        path: m ? m[2] : rawLine.slice(11),
        isUntracked: false,
        additions: 0,
        deletions: 0,
        lines: [],
      };
      files.push(cur);
      inHunk = false;
      continue;
    }

    // Detect untracked file block emitted without `diff --git` header:
    // --- /dev/null
    // +++ b/<path>
    if (
      rawLine === '--- /dev/null' &&
      idx + 1 < rawLines.length &&
      rawLines[idx + 1].startsWith('+++ b/')
    ) {
      const nextPath = rawLines[idx + 1].slice(6).trim();
      if (!cur || cur.path !== nextPath || cur.lines.length > 0) {
        cur = {
          path: nextPath,
          isUntracked: true,
          additions: 0,
          deletions: 0,
          lines: [],
        };
        files.push(cur);
      }
      cur.lines.push({ type: 'meta', text: rawLine, oldNum: null, newNum: null });
      cur.lines.push({ type: 'meta', text: rawLines[idx + 1], oldNum: null, newNum: null });
      idx++;
      inHunk = false;
      continue;
    }

    if (!cur) {
      cur = { path: 'changes.patch', isUntracked: false, additions: 0, deletions: 0, lines: [] };
      files.push(cur);
    }

    if (rawLine.startsWith('@@')) {
      const hm = /^@@ -(\d+)(?:,\d+)? \+(\d+)(?:,\d+)? @@/.exec(rawLine);
      oldLine = hm ? Number(hm[1]) : 1;
      newLine = hm ? Number(hm[2]) : 1;
      inHunk = true;
      cur.lines.push({ type: 'hunk', text: rawLine, oldNum: null, newNum: null });
      continue;
    }

    if (!inHunk) {
      cur.lines.push({ type: 'meta', text: rawLine, oldNum: null, newNum: null });
      continue;
    }

    if (rawLine.startsWith('+')) {
      cur.additions++;
      cur.lines.push({ type: 'add', text: rawLine, oldNum: null, newNum: newLine++ });
    } else if (rawLine.startsWith('-')) {
      cur.deletions++;
      cur.lines.push({ type: 'del', text: rawLine, oldNum: oldLine++, newNum: null });
    } else {
      cur.lines.push({ type: 'ctx', text: rawLine, oldNum: oldLine++, newNum: newLine++ });
    }
  }
  return files;
}
