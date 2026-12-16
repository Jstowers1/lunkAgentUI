/*A small, dependency-free markdown renderer.

The renderer never trusts message text: every text node is HTML-escaped, raw
HTML in the source is shown as text, and link destinations are restricted to
http(s), mailto, and relative URLs. The only tags in the output are the ones
created below.*/

export type MarkdownAlign = "left" | "center" | "right" | null;

type MarkdownBlock =
  | { type: "paragraph"; text: string }
  | { type: "heading"; level: number; text: string }
  | { type: "code"; lang: string; code: string }
  | { type: "blockquote"; blocks: MarkdownBlock[] }
  | {
      type: "list";
      ordered: boolean;
      start: number;
      tight: boolean;
      items: MarkdownBlock[][];
    }
  | {
      type: "table";
      align: MarkdownAlign[];
      header: string[];
      rows: string[][];
    }
  | { type: "hr" };

const HTML_ESCAPES: Record<string, string> = {
  "&": "&amp;",
  "<": "&lt;",
  ">": "&gt;",
  '"': "&quot;",
  "'": "&#39;",
};

/**Escape text for use in both element contents and quoted attributes.*/
export function escapeHtml(value: string): string {
  return value.replace(/[&<>"']/g, (ch) => HTML_ESCAPES[ch]);
}

/**Allow normal web links but never executable or inline-data schemes.*/
export function sanitizeUrl(raw: string): string | null {
  let value = raw.trim();
  if (!value) return null;

  //Tabs and newlines are ignored by URL parsers, so reject them outright.
  if (/[\u0000-\u001f\u007f]/.test(value)) return null;

  if (value.startsWith("<") && value.endsWith(">")) {
    value = value.slice(1, -1).trim();
  }

  if (value.startsWith("//")) return "https:" + value;

  const scheme = value.match(/^([a-z][a-z0-9+.-]*):/i);
  if (scheme) {
    const name = scheme[1].toLowerCase();
    if (name === "http" || name === "https" || name === "mailto") return value;
    return null;
  }

  //Relative paths and in-page anchors are fine.
  return value;
}

export function renderInline(source: string): string {
  let out = "";
  let text = "";
  let i = 0;

  const flush = () => {
    if (text) {
      out += escapeHtml(text);
      text = "";
    }
  };

  while (i < source.length) {
    const ch = source[i];

    //A backslash escapes the next punctuation character.
    if (ch === "\\" && i + 1 < source.length && isEscapable(source[i + 1])) {
      text += source[i + 1];
      i += 2;
      continue;
    }

    if (ch === "`") {
      let ticks = 1;
      while (source[i + ticks] === "`") ticks++;
      const fence = "`".repeat(ticks);
      const close = findDelimiter(source, i + ticks, fence, fence.length);
      if (close !== -1) {
        let code = source.slice(i + ticks, close);
        //A single padding space around code is syntax, not content.
        if (
          code.length > 1 &&
          code.startsWith(" ") &&
          code.endsWith(" ") &&
          code.trim() !== ""
        ) {
          code = code.slice(1, -1);
        }
        flush();
        out += `<code>${escapeHtml(code)}</code>`;
        i = close + fence.length;
        continue;
      }
      text += fence;
      i += ticks;
      continue;
    }

    if (ch === "~" && source[i + 1] === "~") {
      const close = findDelimiter(source, i + 2, "~~", 2);
      if (close !== -1 && close > i + 2) {
        flush();
        out += `<del>${renderInline(source.slice(i + 2, close))}</del>`;
        i = close + 2;
        continue;
      }
      text += "~~";
      i += 2;
      continue;
    }

    if (ch === "*" || ch === "_") {
      //Underscores inside a word are part of the word, not emphasis.
      if (ch === "_" && i > 0 && /[\p{L}\p{N}]/u.test(source[i - 1])) {
        text += ch;
        i++;
        continue;
      }

      const triple = ch + ch + ch;
      if (source.startsWith(triple, i)) {
        const close = findDelimiter(source, i + 3, triple, 3);
        if (close !== -1 && close > i + 3) {
          const inner = source.slice(i + 3, close);
          if (hasEmphasisBody(inner)) {
            flush();
            out += `<strong><em>${renderInline(inner)}</em></strong>`;
            i = close + 3;
            continue;
          }
        }
      }

      const double = ch + ch;
      if (source.startsWith(double, i)) {
        const close = findDelimiter(source, i + 2, double, 2);
        if (close !== -1 && close > i + 2) {
          const inner = source.slice(i + 2, close);
          if (hasEmphasisBody(inner)) {
            flush();
            out += `<strong>${renderInline(inner)}</strong>`;
            i = close + 2;
            continue;
          }
        }
      }

      const close = findDelimiter(source, i + 1, ch, 1);
      if (close !== -1 && close > i + 1) {
        const inner = source.slice(i + 1, close);
        if (hasEmphasisBody(inner)) {
          flush();
          out += `<em>${renderInline(inner)}</em>`;
          i = close + 1;
          continue;
        }
      }

      text += ch;
      i++;
      continue;
    }

    if (ch === "!" && source[i + 1] === "[") {
      const link = parseLink(source, i + 1, true);
      if (link) {
        flush();
        out += link.html;
        i = link.next;
        continue;
      }
      text += ch;
      i++;
      continue;
    }

    if (ch === "[") {
      const link = parseLink(source, i, false);
      if (link) {
        flush();
        out += link.html;
        i = link.next;
        continue;
      }
      text += ch;
      i++;
      continue;
    }

    if (ch === "<") {
      const close = source.indexOf(">", i + 1);
      if (close !== -1) {
        const target = source.slice(i + 1, close).trim();
        const safe = /^(https?:\/\/|mailto:)/i.test(target)
          ? sanitizeUrl(target)
          : null;
        if (safe) {
          flush();
          out += anchorHtml(safe, escapeHtml(target), "");
          i = close + 1;
          continue;
        }
      }
      text += ch;
      i++;
      continue;
    }

    //Chat messages read better with visible soft line breaks.
    if (ch === "\n") {
      flush();
      out += "<br>\n";
      i++;
      continue;
    }

    text += ch;
    i++;
  }

  flush();
  return out;
}

function anchorHtml(href: string, body: string, title: string): string {
  const titleAttr = title ? ` title="${escapeHtml(title)}"` : "";
  return `<a href="${escapeHtml(href)}"${titleAttr} target="_blank" rel="noopener noreferrer">${body}</a>`;
}

function parseLink(
  source: string,
  open: number,
  image: boolean,
): { html: string; next: number } | null {
  if (source[open] !== "[") return null;
  const closeBracket = findMatching(source, open, "[", "]");
  if (closeBracket === -1 || source[closeBracket + 1] !== "(") return null;

  const closeParen = findMatching(source, closeBracket + 1, "(", ")");
  if (closeParen === -1) return null;

  const label = source.slice(open + 1, closeBracket);
  const rawTarget = source.slice(closeBracket + 2, closeParen).trim();
  if (!rawTarget) return null;

  let target = rawTarget;
  let title = "";

  if (target.startsWith("<")) {
    const end = target.indexOf(">");
    if (end === -1) return null;
    target = target.slice(1, end);
    const rest = rawTarget.slice(end + 1).trim();
    title = stripTitle(rest);
  } else {
    const titled = rawTarget.match(/^(\S+)(?:\s+(?:"([^"]*)"|'([^']*)'))\s*$/s);
    if (titled) {
      target = titled[1];
      title = titled[2] ?? titled[3] ?? "";
    } else {
      target = rawTarget.split(/\s+/)[0];
    }
  }

  const safe = sanitizeUrl(target);
  if (!safe) return null;

  if (image) {
    const alt = plainText(label);
    return {
      html: `<img src="${escapeHtml(safe)}" alt="${escapeHtml(alt)}" loading="lazy" decoding="async">`,
      next: closeParen + 1,
    };
  }

  return {
    html: anchorHtml(safe, renderInline(label), title),
    next: closeParen + 1,
  };
}

function stripTitle(value: string): string {
  const m = value.match(/^(?:"([^"]*)"|'([^']*)')$/s);
  return m ? m[1] ?? m[2] ?? "" : "";
}

function plainText(value: string): string {
  return value
    .replace(/!\[([^\]]*)\]\([^)]*\)/g, "$1")
    .replace(/\[([^\]]*)\]\([^)]*\)/g, "$1")
    .replace(/[`*_~]/g, "");
}

function hasEmphasisBody(value: string): boolean {
  if (!value.trim()) return false;
  return !/^\s/.test(value) && !/\s$/.test(value);
}

function isEscapable(ch: string): boolean {
  return /[\\`*_[\]{}()#+\-.!>~|]/.test(ch);
}

function findDelimiter(
  source: string,
  from: number,
  delimiter: string,
  width: number,
): number {
  let i = from;
  while (i < source.length) {
    if (source[i] === "\\") {
      i += 2;
      continue;
    }
    if (source.startsWith(delimiter, i)) {
      let run = width;
      while (source[i + run] === delimiter[0]) run++;
      if (width === 1) {
        if (run === 1) return i;
        //In *italic with **bold*** the final odd run closes both.
        if (run % 2 === 1) return i + run - 1;
      } else if (width === 2) {
        if (run >= 2) return i + run - 2;
      } else if (run >= width) {
        return i;
      }
      i += run;
      continue;
    }
    i++;
  }
  return -1;
}

function findMatching(
  source: string,
  start: number,
  open: string,
  close: string,
): number {
  let depth = 0;
  for (let i = start; i < source.length; i++) {
    if (source[i] === "\\") {
      i++;
      continue;
    }
    if (source[i] === open) depth++;
    else if (source[i] === close) {
      depth--;
      if (depth === 0) return i;
    }
  }
  return -1;
}

type ListMarker = {
  indent: number;
  ordered: boolean;
  start: number;
  content: string;
  contentIndent: number;
};

function matchListMarker(line: string): ListMarker | null {
  const m = line.match(/^([ \t]*)([-+*]|\d{1,9}[.)])([ \t]+)(.*)$/);
  if (!m) return null;
  const indent = m[1].replace(/\t/g, "    ").length;
  if (indent > 3) return null;
  const marker = m[2];
  const ordered = /^\d/.test(marker);
  return {
    indent,
    ordered,
    start: ordered ? Number.parseInt(marker, 10) : 1,
    content: m[4],
    contentIndent: indent + marker.length + Math.min(m[3].length, 4),
  };
}

function leadingSpaces(line: string): number {
  return (line.match(/^[ \t]*/)?.[0] || "").replace(/\t/g, "    ").length;
}

function isFence(line: string): boolean {
  return /^ {0,3}(`{3,}|~{3,})(.*)$/.test(line);
}

function isHeading(line: string): boolean {
  return /^ {0,3}#{1,6}(?:[ \t]+|$)/.test(line);
}

function isHr(line: string): boolean {
  return /^ {0,3}(?:(?:\*[ \t]*){3,}|(?:-[ \t]*){3,}|(?:_[ \t]*){3,})$/.test(
    line,
  );
}

function isBlockquote(line: string): boolean {
  return /^ {0,3}>/.test(line);
}

function splitTableRow(line: string): string[] {
  let value = line.trim();
  if (value.startsWith("|")) value = value.slice(1);
  if (value.endsWith("|") && !value.endsWith("\\|")) value = value.slice(0, -1);

  const cells: string[] = [];
  let cell = "";
  let escaped = false;
  for (const ch of value) {
    if (escaped) {
      cell += ch === "|" ? "|" : "\\" + ch;
      escaped = false;
    } else if (ch === "\\") {
      escaped = true;
    } else if (ch === "|") {
      cells.push(cell.trim());
      cell = "";
    } else {
      cell += ch;
    }
  }
  if (escaped) cell += "\\";
  cells.push(cell.trim());
  return cells;
}

function isTableDelimiter(line: string): boolean {
  if (!line.includes("|")) return false;
  const cells = splitTableRow(line);
  return (
    cells.length > 0 &&
    cells.every((cell) => /^:?-+:?$/.test(cell.trim()))
  );
}

function isTableStart(lines: string[], index: number): boolean {
  return (
    index + 1 < lines.length &&
    lines[index].includes("|") &&
    isTableDelimiter(lines[index + 1])
  );
}

function tableAlign(cell: string): MarkdownAlign {
  const value = cell.trim();
  const left = value.startsWith(":");
  const right = value.endsWith(":");
  if (left && right) return "center";
  if (right) return "right";
  if (left) return "left";
  return null;
}

function startsBlock(lines: string[], index: number): boolean {
  const line = lines[index];
  if (!line.trim()) return true;
  if (isFence(line) || isHeading(line) || isHr(line) || isBlockquote(line)) {
    return true;
  }
  if (matchListMarker(line)) return true;
  if (isTableStart(lines, index)) return true;
  return false;
}

function parseList(
  lines: string[],
  start: number,
): { block: MarkdownBlock; next: number } {
  const first = matchListMarker(lines[start])!;
  const items: MarkdownBlock[][] = [];
  let current: string[] = [];
  let loose = false;
  let i = start;

  const finishItem = () => {
    if (current.length) items.push(parseBlocks(current));
    current = [];
  };

  while (i < lines.length) {
    const line = lines[i];
    const marker = matchListMarker(line);

    if (marker && marker.indent === first.indent) {
      if (marker.ordered !== first.ordered) break;
      finishItem();
      current = [marker.content];
      i++;
      continue;
    }

    if (!line.trim()) {
      let j = i + 1;
      while (j < lines.length && !lines[j].trim()) j++;
      if (j >= lines.length) {
        i = j;
        break;
      }

      const nextMarker = matchListMarker(lines[j]);
      if (
        nextMarker &&
        nextMarker.indent === first.indent &&
        nextMarker.ordered === first.ordered
      ) {
        loose = true;
        i = j;
        continue;
      }

      if (leadingSpaces(lines[j]) > first.indent) {
        loose = true;
        current.push("");
        i++;
        continue;
      }

      i = j;
      break;
    }

    const indent = leadingSpaces(line);
    if (indent > first.indent) {
      const remove = Math.min(indent, first.contentIndent);
      current.push(line.slice(remove));
      i++;
      continue;
    }

    //A non-indented line can lazily continue the current item's paragraph.
    if (!startsBlock(lines, i)) {
      current.push(line.trim());
      i++;
      continue;
    }

    break;
  }

  finishItem();
  return {
    block: {
      type: "list",
      ordered: first.ordered,
      start: first.start,
      tight: !loose,
      items,
    },
    next: i,
  };
}

function parseBlocks(lines: string[]): MarkdownBlock[] {
  const blocks: MarkdownBlock[] = [];
  let i = 0;

  while (i < lines.length) {
    const line = lines[i];

    if (!line.trim()) {
      i++;
      continue;
    }

    const fence = line.match(/^ {0,3}(`{3,}|~{3,})(.*)$/);
    if (fence) {
      const marker = fence[1];
      const char = marker[0];
      const info = fence[2].trim();
      const lang = (info.split(/\s+/)[0] || "").replace(/[^a-z0-9_+-]/gi, "");
      const code: string[] = [];
      i++;
      while (i < lines.length) {
        const close = lines[i].match(/^ {0,3}(`{3,}|~{3,})[ \t]*$/);
        if (
          close &&
          close[1][0] === char &&
          close[1].length >= marker.length
        ) {
          i++;
          break;
        }
        code.push(lines[i]);
        i++;
      }
      blocks.push({ type: "code", lang, code: code.join("\n") });
      continue;
    }

    const heading = line.match(/^ {0,3}(#{1,6})(?:[ \t]+(.*?))?[ \t]*$/);
    if (heading) {
      const text = (heading[2] || "").replace(/[ \t]+#+[ \t]*$/, "");
      blocks.push({ type: "heading", level: heading[1].length, text });
      i++;
      continue;
    }

    if (isHr(line)) {
      blocks.push({ type: "hr" });
      i++;
      continue;
    }

    if (isBlockquote(line)) {
      const quote: string[] = [];
      while (i < lines.length) {
        const quoted = lines[i].match(/^ {0,3}> ?(.*)$/);
        if (quoted) {
          quote.push(quoted[1]);
          i++;
          continue;
        }
        //Lazy continuation: a plain following line belongs to the quote.
        if (quote.length && lines[i].trim() && !startsBlock(lines, i)) {
          quote.push(lines[i].trim());
          i++;
          continue;
        }
        break;
      }
      blocks.push({ type: "blockquote", blocks: parseBlocks(quote) });
      continue;
    }

    if (matchListMarker(line)) {
      const parsed = parseList(lines, i);
      blocks.push(parsed.block);
      i = parsed.next;
      continue;
    }

    if (isTableStart(lines, i)) {
      const align = splitTableRow(lines[i + 1]).map(tableAlign);
      const width = align.length;
      const header = splitTableRow(lines[i]).slice(0, width);
      while (header.length < width) header.push("");

      const rows: string[][] = [];
      i += 2;
      while (i < lines.length && lines[i].trim() && lines[i].includes("|")) {
        const row = splitTableRow(lines[i]).slice(0, width);
        while (row.length < width) row.push("");
        rows.push(row);
        i++;
      }
      blocks.push({ type: "table", align, header, rows });
      continue;
    }

    if (i + 1 < lines.length) {
      const setext = lines[i + 1].match(/^ {0,3}(=+|-+)[ \t]*$/);
      if (setext) {
        blocks.push({
          type: "heading",
          level: setext[1][0] === "=" ? 1 : 2,
          text: line.trim(),
        });
        i += 2;
        continue;
      }
    }

    const paragraph: string[] = [line.trim()];
    i++;
    while (i < lines.length && lines[i].trim()) {
      if (startsBlock(lines, i)) break;
      paragraph.push(lines[i].trim());
      i++;
    }
    blocks.push({ type: "paragraph", text: paragraph.join("\n") });
  }

  return blocks;
}

function renderBlocks(blocks: MarkdownBlock[], tight: boolean): string {
  return blocks
    .map((block) => {
      switch (block.type) {
        case "paragraph":
          return tight
            ? renderInline(block.text)
            : `<p>${renderInline(block.text)}</p>`;
        case "heading":
          return `<h${block.level}>${renderInline(block.text)}</h${block.level}>`;
        case "code": {
          const cls = block.lang ? ` class="language-${block.lang}"` : "";
          return `<pre><code${cls}>${escapeHtml(block.code)}</code></pre>`;
        }
        case "blockquote":
          return `<blockquote>${renderBlocks(block.blocks, false)}</blockquote>`;
        case "list": {
          const tag = block.ordered ? "ol" : "ul";
          const start =
            block.ordered && block.start !== 1 ? ` start="${block.start}"` : "";
          const items = block.items
            .map(
              (item) =>
                `<li>${renderBlocks(item, block.tight)}</li>`,
            )
            .join("\n");
          return `<${tag}${start}>\n${items}\n</${tag}>`;
        }
        case "table": {
          const head = block.header
            .map((cell, index) => {
              const alignment = alignClass(block.align[index]);
              return `<th${alignment}>${renderInline(cell)}</th>`;
            })
            .join("");
          const body = block.rows
            .map((row) => {
              const cells = row
                .map((cell, index) => {
                  const alignment = alignClass(block.align[index]);
                  return `<td${alignment}>${renderInline(cell)}</td>`;
                })
                .join("");
              return `<tr>${cells}</tr>`;
            })
            .join("\n");
          const bodyHtml = body ? `<tbody>\n${body}\n</tbody>` : "";
          return `<div class="md-table-wrap"><table><thead><tr>${head}</tr></thead>${bodyHtml}</table></div>`;
        }
        case "hr":
          return "<hr>";
      }
    })
    .join("\n");
}

function alignClass(align: MarkdownAlign): string {
  return align ? ` class="md-align-${align}"` : "";
}

/**Render untrusted markdown to a safe HTML string.*/
export function renderMarkdown(source: string): string {
  const normalized = source.replace(/\r\n?/g, "\n").replace(/\t/g, "    ");
  return renderBlocks(parseBlocks(normalized.split("\n")), false);
}
