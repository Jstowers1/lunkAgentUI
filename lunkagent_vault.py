#!/usr/bin/env python3
"""
Vault explorer pane for LunkAgent, a GTK3 graph view plus a markdown note reader, it stays offline
"""
from __future__ import annotations

import html
import json
import os
import re
import sys
import tempfile
from pathlib import Path
from urllib.parse import quote, unquote

import gi

gi.require_version("Gtk", "3.0")

for _wk_ver in ("4.1", "4.0"):
    try:
        gi.require_version("WebKit2", _wk_ver)
        break
    except ValueError:
        continue
else:
    print("ERROR: No WebKit2 typelib found.\n"
          "  CachyOS: sudo pacman -S webkit2gtk-4.1\n"
          "  Ubuntu:  sudo apt install gir1.2-webkit2-4.1", file=sys.stderr)
    sys.exit(1)

from gi.repository import Gtk, WebKit2  # noqa: E402

REPO_DIR = Path(__file__).resolve().parent
VIEWER_HTML = REPO_DIR / "vault" / "viewer.html"
DEFAULT_VAULT = Path.home() / "Documents" / "Obsidian Vault"
GRAPH_MARKER = "//__GRAPH_PUSH__"

EMBED_SUFFIXES = {".png", ".jpg", ".jpeg", ".gif", ".svg", ".webp",
                  ".pdf", ".mp3", ".mp4", ".wav"}


#Graph scan

def _read(path: Path) -> str:
    """Read a text file and return an empty string on error"""
    try:
        return path.read_text(encoding="utf-8", errors="replace")
    except OSError:
        return ""


def _note_files(vault_dir: Path):
    """Yield markdown files, skip dot folders and dot files"""
    for root, dirs, files in os.walk(vault_dir):
        dirs[:] = sorted(d for d in dirs if not d.startswith("."))
        for name in sorted(files):
            if name.endswith(".md") and not name.startswith("."):
                yield Path(root) / name


def _iter_notes(vault_dir: Path):
    """Yield one note per stem, the first file wins on a duplicate stem"""
    seen = set()
    for path in _note_files(vault_dir):
        stem = path.stem.lower()
        if stem in seen:
            continue
        seen.add(stem)
        yield path


def _scan_links(text: str):
    """Yield wikilink targets from raw markdown, a plain find loop with no regex"""
    i = 0
    while True:
        start = text.find("[[", i)
        if start < 0:
            return
        end = text.find("]]", start + 2)
        if end < 0:
            return
        raw = text[start + 2:end]
        i = end + 2
        if "\n" in raw or len(raw) > 300:
            continue
        target = raw.split("|", 1)[0].split("#", 1)[0].strip()
        if not target:
            continue
        target = target.replace("\\", "/").rsplit("/", 1)[-1]
        if target.lower().endswith(".md"):
            target = target[:-3]
        elif Path(target).suffix.lower() in EMBED_SUFFIXES:
            continue
        if target:
            yield target


def build_graph(vault_dir: Path) -> dict:
    """Read the vault once and return nodes, links and an unresolved count"""
    vault_dir = Path(vault_dir)
    notes = list(_iter_notes(vault_dir))
    if not notes:
        return {"nodes": [], "links": [], "unresolved": 0}

    by_lower = {path.stem.lower(): path.stem for path in notes}
    nodes = []
    pending = []
    unresolved = set()

    for path in notes:
        text = _read(path)
        targets = []
        for target in _scan_links(text):
            hit = by_lower.get(target.lower())
            if hit is None:
                unresolved.add((path.stem, target.lower()))
            elif hit != path.stem:
                targets.append(hit)
        rel = path.relative_to(vault_dir)
        nodes.append({
            "id": path.stem,
            "title": path.stem,
            "folder": rel.parts[0] if len(rel.parts) > 1 else "root",
            "degree": 0,
            "words": len(text.split()),
        })
        pending.append((path.stem, targets))

    links = []
    seen = set()
    for source, targets in pending:
        for target in targets:
            pair = (source, target)
            if pair in seen:
                continue
            seen.add(pair)
            links.append({"source": source, "target": target})

    degree = {node["id"]: 0 for node in nodes}
    for link in links:
        degree[link["source"]] += 1
        degree[link["target"]] += 1
    for node in nodes:
        node["degree"] = degree[node["id"]]

    nodes.sort(key=lambda n: n["title"].lower())
    return {"nodes": nodes, "links": links, "unresolved": len(unresolved)}


#Markdown

_INLINE_CODE = re.compile(r"`([^`\n]+)`")
_WIKILINK = re.compile(r"(!?)\[\[([^\[\]\n]+)\]\]")
_IMAGE = re.compile(r"!\[([^\]\n]*)\]\(([^)\n]*)\)")
_BOLD = re.compile(r"\*\*(.+?)\*\*")
_ITALIC = re.compile(r"(?<![\w*])\*([^*\n]+)\*(?![\w*])")
_UNDERSCORE = re.compile(r"(?<![\w_])_([^_\n]+)_(?![\w_])")
_HEADING = re.compile(r"^(#{1,6})\s+(.*?)\s*#*\s*$")
_RULE = re.compile(r"^\s*([-*_])(\s*\1){2,}\s*$")
_BULLET = re.compile(r"^\s*[-*+]\s+(.*)$")
_NUMBER = re.compile(r"^\s*\d+[.)]\s+(.*)$")
_TABLE_SEP = re.compile(r"^\s*\|?\s*:?-{2,}")
_SLUG = re.compile(r"[^a-z0-9_-]+")


def _slug(text: str) -> str:
    return _SLUG.sub("-", text.lower()).strip("-") or "text"


def _wikilink(match: re.Match) -> str:
    """Build an internal link, the text arrives escaped"""
    bang, body = match.group(1), match.group(2)
    target, _, alias = body.partition("|")
    target = target.split("#", 1)[0].strip().replace("\\", "/").rsplit("/", 1)[-1]
    if not target:
        return ""
    if bang:
        return f'<span class="embed">Embedded file: {target}</span>'
    href = "lunkvault:" + quote(html.unescape(target), safe="")
    return f'<a class="wikilink" href="{href}">{(alias or target).strip()}</a>'


def _inline(text: str) -> str:
    """Apply inline marks, the input must be escaped already"""
    codes = []

    def stash(match):
        codes.append(match.group(1))
        return f"\x00{len(codes) - 1}\x00"

    text = _INLINE_CODE.sub(stash, text)
    text = _WIKILINK.sub(_wikilink, text)
    text = _IMAGE.sub(
        lambda m: f'<span class="embed">Image: {m.group(1) or m.group(2)}</span>', text)
    text = _BOLD.sub(r"<strong>\1</strong>", text)
    text = _ITALIC.sub(r"<em>\1</em>", text)
    text = _UNDERSCORE.sub(r"<em>\1</em>", text)
    return re.sub(r"\x00(\d+)\x00",
                  lambda m: f"<code>{codes[int(m.group(1))]}</code>", text)


def _starts_block(line: str) -> bool:
    return bool(_HEADING.match(line) or _RULE.match(line) or _BULLET.match(line)
                or _NUMBER.match(line) or line.lstrip().startswith(("```", ">")))


def _table_cells(line: str) -> list[str]:
    text = line.strip()
    if text.startswith("|"):
        text = text[1:]
    if text.endswith("|"):
        text = text[:-1]
    return [cell.strip() for cell in text.split("|")]


def _is_table(lines: list[str], i: int) -> bool:
    return (i + 1 < len(lines) and "|" in lines[i]
            and bool(_TABLE_SEP.match(lines[i + 1])) and "|" in lines[i + 1])


def _table_html(lines: list[str], i: int) -> tuple[str, int]:
    heads = "".join(f"<th>{_inline(html.escape(c))}</th>" for c in _table_cells(lines[i]))
    rows = []
    i += 2
    while i < len(lines) and lines[i].strip() and "|" in lines[i]:
        cells = "".join(f"<td>{_inline(html.escape(c))}</td>" for c in _table_cells(lines[i]))
        rows.append(f"<tr>{cells}</tr>")
        i += 1
    return (f"<table><thead><tr>{heads}</tr></thead><tbody>{''.join(rows)}</tbody></table>", i)


def _md_to_html(markdown: str) -> str:
    """Convert the markdown subset to HTML, escape every note string before markup"""
    lines = markdown.replace("\r\n", "\n").replace("\r", "\n").split("\n")
    if lines and lines[0].strip() == "---":
        for index in range(1, len(lines)):
            if lines[index].strip() in ("---", "..."):
                lines = lines[index + 1:]
                break

    out = []
    i, total = 0, len(lines)
    while i < total:
        line = lines[i]
        if not line.strip():
            i += 1
            continue

        if line.lstrip().startswith("```"):
            lang = line.strip().strip("`").strip()
            block = []
            i += 1
            while i < total and not lines[i].lstrip().startswith("```"):
                block.append(lines[i])
                i += 1
            i += 1
            cls = f' class="lang-{_slug(lang)}"' if lang else ""
            body = html.escape("\n".join(block))
            out.append(f"<pre><code{cls}>{body}</code></pre>")
            continue

        match = _HEADING.match(line)
        if match:
            level = len(match.group(1))
            out.append(f"<h{level}>{_inline(html.escape(match.group(2)))}</h{level}>")
            i += 1
            continue

        if _RULE.match(line):
            out.append("<hr>")
            i += 1
            continue

        if line.lstrip().startswith(">"):
            block = []
            while i < total and lines[i].lstrip().startswith(">"):
                block.append(lines[i].lstrip()[1:].lstrip())
                i += 1
            inner = "<br>".join(_inline(html.escape(part)) for part in block if part.strip())
            out.append(f"<blockquote>{inner}</blockquote>")
            continue

        if _is_table(lines, i):
            table, i = _table_html(lines, i)
            out.append(table)
            continue

        if _BULLET.match(line) or _NUMBER.match(line):
            ordered = bool(_NUMBER.match(line))
            pattern = _NUMBER if ordered else _BULLET
            items = []
            while i < total:
                hit = pattern.match(lines[i])
                if not hit:
                    break
                items.append(f"<li>{_inline(html.escape(hit.group(1)))}</li>")
                i += 1
            tag = "ol" if ordered else "ul"
            out.append(f"<{tag}>{''.join(items)}</{tag}>")
            continue

        block = []
        while i < total and lines[i].strip() and not _starts_block(lines[i]):
            block.append(lines[i].strip())
            i += 1
        if not block:
            i += 1
            continue
        out.append(f"<p>{_inline(html.escape(' '.join(block)))}</p>")

    return "\n".join(out)


_NOTE_PAGE = """<!DOCTYPE html>
<html lang="en"><head><meta charset="utf-8"><title>__TITLE__</title>
<style>
  :root { color-scheme: dark; }
  html { background: #111827; }
  body { margin: 0; color: #e5e7eb; font-size: 15px; line-height: 1.65;
         font-family: -apple-system, "Segoe UI", Roboto, "Noto Sans", sans-serif; }
  .crumb { max-width: 80ch; margin: 0 auto; padding: 18px 28px 0; color: #9ca3af;
           text-transform: uppercase; letter-spacing: .08em;
           font: 11px "JetBrains Mono", ui-monospace, monospace; }
  main { max-width: 80ch; margin: 0 auto; padding: 10px 28px 90px; }
  h1, h2, h3, h4, h5, h6 { color: #fff; line-height: 1.25; margin: 1.6em 0 .5em; }
  h1 { font-size: 1.9em; margin-top: .6em; border-bottom: 1px solid #374151; padding-bottom: .3em; }
  h2 { font-size: 1.4em; }
  h3 { font-size: 1.15em; }
  a { color: #60a5fa; text-decoration: none; }
  a:hover { text-decoration: underline; }
  a.wikilink { border-bottom: 1px dotted #3b82f6; }
  code { background: #1f2937; border: 1px solid #374151; border-radius: 4px; padding: 1px 5px;
         font-family: "JetBrains Mono", ui-monospace, monospace; font-size: .88em; }
  pre { background: #1f2937; border: 1px solid #374151; border-radius: 8px;
        padding: 12px 14px; overflow-x: auto; }
  pre code { background: none; border: none; padding: 0; font-size: 12.5px; line-height: 1.5; }
  blockquote { margin: 1em 0; padding: 2px 0 2px 16px; border-left: 3px solid #3b82f6; color: #9ca3af; }
  hr { border: none; border-top: 1px solid #374151; margin: 2em 0; }
  ul, ol { padding-left: 1.4em; }
  li { margin: .2em 0; }
  table { border-collapse: collapse; margin: 1em 0; font-size: .9em; display: block; overflow-x: auto; }
  th, td { border: 1px solid #374151; padding: 6px 10px; text-align: left; vertical-align: top; }
  th { background: #1f2937; color: #fff; }
  .embed { color: #9ca3af; border: 1px dashed #374151; border-radius: 4px;
           padding: 1px 6px; font-size: .9em; font-style: italic; }
  .missing { color: #f87171; }
  ::selection { background: rgba(59,130,246,.35); }
</style></head>
<body><div class="crumb">__FOLDER__</div><main>__BODY__</main></body></html>"""


def render_note(vault_dir: Path, note_id: str) -> str:
    """Render one note to a standalone HTML page with no external assets"""
    vault_dir = Path(vault_dir)
    note_id = (note_id or "").strip().replace("\\", "/").rsplit("/", 1)[-1]
    if note_id.lower().endswith(".md"):
        note_id = note_id[:-3]

    path = None
    for candidate in _iter_notes(vault_dir):
        if candidate.stem.lower() == note_id.lower():
            path = candidate
            break

    if path is None:
        title = note_id or "No note"
        folder = "vault"
        body = f'<p class="missing">Note not found: {html.escape(note_id)}</p>'
    else:
        title = path.stem
        rel = path.relative_to(vault_dir)
        folder = "/".join(rel.parts[:-1]) or "root"
        body = _md_to_html(_read(path))

    return (_NOTE_PAGE.replace("__TITLE__", html.escape(title))
                      .replace("__FOLDER__", html.escape(folder))
                      .replace("__BODY__", body))


#Viewer page

def _payload(value) -> str:
    return json.dumps(value, separators=(",", ":")).replace("</", "<\\/")


def _viewer_html(graph: dict) -> str:
    """Load viewer.html and inject the graph before the page runs"""
    try:
        page = VIEWER_HTML.read_text(encoding="utf-8")
    except OSError as exc:
        return ("<html><body style='background:#111827;color:#e5e7eb;font-family:monospace'>"
                f"Missing viewer.html: {html.escape(str(exc))}</body></html>")
    if GRAPH_MARKER not in page:
        raise RuntimeError("viewer.html has no graph marker")
    return page.replace(GRAPH_MARKER, f"window.__GRAPH__ = {_payload(graph)};")


#Vault discovery
#The app runs on any of his machines, so the vault path is not fixed
#A vault is any folder that holds notes and an .obsidian directory

VAULT_HINTS = ("Obsidian Vault", "obsidian", "vault", "lunkman-vault", "notes")
VAULT_ROOTS = (".", "Documents", "workspace", "repos", "src", "git")


def _note_count(path: Path) -> int:
    try:
        return sum(1 for _ in path.glob("*.md"))
    except OSError:
        return 0


def find_vault(configured: str | None = None) -> Path | None:
    """Return the first folder that looks like his vault, or None."""
    seen = set()

    def check(candidate: Path) -> Path | None:
        try:
            key = str(candidate.resolve())
        except OSError:
            return None
        if key in seen:
            return None
        seen.add(key)
        if (candidate / ".obsidian").is_dir() or _note_count(candidate) >= 1:
            return candidate
        return None

    if configured:
        hit = check(Path(configured).expanduser())
        if hit:
            return hit

    home = Path.home()
    for name in VAULT_HINTS:
        for root in VAULT_ROOTS:
            base = (home / root) if root != "." else home
            hit = check(base / name)
            if hit:
                return hit

    #Last resort, one level down, any folder with an .obsidian marker
    for root in VAULT_ROOTS:
        base = (home / root) if root != "." else home
        try:
            children = sorted(p for p in base.iterdir() if p.is_dir())
        except OSError:
            continue
        for child in children:
            if (child / ".obsidian").is_dir():
                return child
    return None


class VaultPane(Gtk.Box):
    """Graph on the left, note on the right, header with search and rebuild"""

    def __init__(self, vault_dir: Path, on_change=None):
        super().__init__(orientation=Gtk.Orientation.VERTICAL, spacing=0)
        self.vault_dir = Path(vault_dir)
        self._on_change = on_change
        self._graph = {"nodes": [], "links": [], "unresolved": 0}
        self._paths = {}
        self._current = ""
        self._graph_ready = False
        self._graph_ucom = None  # keep a reference, the handler dies when it is collected
        self._build()
        self.refresh()

    def _build(self):
        header = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=8)
        header.set_margin_top(8)
        header.set_margin_bottom(8)
        header.set_margin_start(10)
        header.set_margin_end(10)

        self._search = Gtk.SearchEntry()
        self._search.set_placeholder_text("Jump to a note")
        self._search.set_size_request(320, -1)
        self._search.connect("activate", self._on_search)
        header.pack_start(self._search, False, False, 0)

        self._count = Gtk.Label(label="")
        self._count.get_style_context().add_class("subtitle")
        self._count.set_xalign(0.0)
        header.pack_start(self._count, True, True, 0)

        rebuild = Gtk.Button(label="Rebuild graph")
        rebuild.get_style_context().add_class("switch")
        rebuild.connect("clicked", lambda button: self.refresh())
        header.pack_end(rebuild, False, False, 0)

        folder = Gtk.Button(label="Change folder")
        folder.get_style_context().add_class("switch")
        folder.connect("clicked", lambda button: self._pick_folder())
        header.pack_end(folder, False, False, 0)
        self.pack_start(header, False, False, 0)

        self._graph_view = WebKit2.WebView()
        self._note_view = WebKit2.WebView()

        paned = Gtk.Paned(orientation=Gtk.Orientation.HORIZONTAL)
        paned.set_position(760)
        paned.pack1(self._graph_view, True, False)
        paned.pack2(self._note_view, True, False)
        self.pack_start(paned, True, True, 0)

        ucom = self._graph_view.get_user_content_manager()
        ucom.register_script_message_handler("vaultNav")
        ucom.connect("script-message-received::vaultNav", self._on_graph_message)
        self._graph_ucom = ucom

        self._graph_view.connect("load-changed", self._on_graph_load)
        self._note_view.connect("decide-policy", self._on_note_policy)

    def refresh(self):
        """Rescan the vault and push the new graph into the viewer"""
        if not self.vault_dir.is_dir():
            self._count.set_text("vault not found")
            self._graph_view.load_html(
                "<body style='background:#111827;color:#9ca3af;font:14px "
                "monospace;padding:24px'>No vault at "
                + html.escape(str(self.vault_dir))
                + "<br><br>Use Change folder to pick it.</body>", "about:blank")
            return
        self._graph = build_graph(self.vault_dir)
        self._paths = {path.stem: path for path in _iter_notes(self.vault_dir)}
        self._count.set_text(
            f"{len(self._graph['nodes'])} notes \u00b7 {len(self._graph['links'])} links")
        if self._graph_ready:
            self._push_graph()
        else:
            self._graph_view.load_html(_viewer_html(self._graph), "about:blank")
        ids = {node["id"] for node in self._graph["nodes"]}
        if self._current not in ids:
            self.open_note(self._default_note())

    def _pick_folder(self):
        """Let him point at the vault, then remember it"""
        dialog = Gtk.FileChooserDialog(
            title="Select the vault folder",
            transient_for=self.get_toplevel(),
            action=Gtk.FileChooserAction.SELECT_FOLDER)
        dialog.add_buttons("Cancel", Gtk.ResponseType.CANCEL,
                           "Use this folder", Gtk.ResponseType.OK)
        try:
            dialog.set_current_folder(str(self.vault_dir))
        except Exception:
            pass
        response = dialog.run()
        chosen = dialog.get_filename()
        dialog.destroy()
        if response != Gtk.ResponseType.OK or not chosen:
            return
        self.vault_dir = Path(chosen)
        self._graph_ready = False
        self._current = ""
        if callable(self._on_change):
            self._on_change(str(self.vault_dir))
        self.refresh()

    def _default_note(self) -> str:
        nodes = self._graph["nodes"]
        if not nodes:
            return ""
        for node in nodes:
            if node["id"].lower() == "00 home":
                return node["id"]
        return max(nodes, key=lambda node: node["degree"])["id"]

    def open_note(self, note_id: str):
        if not note_id:
            return
        self._current = note_id
        self._note_view.load_html(render_note(self.vault_dir, note_id), "about:blank")

    def _push_graph(self):
        script = f"window.__setGraph({_payload(self._graph)});"
        self._graph_view.evaluate_javascript(script, -1, None, None, None, None)

    def _on_graph_load(self, view, event):
        if event == WebKit2.LoadEvent.FINISHED:
            self._graph_ready = True

    def _on_graph_message(self, ucom, result):
        """A posted object arrives as a JS value, a posted string arrives as JSON text"""
        try:
            value = result.get_js_value()
            raw = value.to_json(0) if value.is_object() else value.to_string()
            data = json.loads(raw)
            note_id = data.get("id") if isinstance(data, dict) else None
        except Exception:
            return
        if note_id:
            self.open_note(str(note_id))

    def _on_note_policy(self, view, decision, decision_type):
        """Keep note links inside the pane, lunkvault links open the target note"""
        if decision_type != WebKit2.PolicyDecisionType.NAVIGATION_ACTION:
            return False
        uri = decision.get_navigation_action().get_request().get_uri() or ""
        if uri.startswith("lunkvault:"):
            self.open_note(unquote(uri[len("lunkvault:"):]))
            decision.ignore()
            return True
        if uri.startswith(("about:", "data:", "blob:")):
            return False
        decision.ignore()
        return True

    def _on_search(self, entry):
        query = entry.get_text().strip().lower()
        if not query:
            return
        best_id, best_score = "", 0
        for node in self._graph["nodes"]:
            title = node["title"].lower()
            if title == query:
                score = 4
            elif title.startswith(query):
                score = 3
            elif query in title:
                score = 2
            else:
                path = self._paths.get(node["id"])
                score = 1 if path and query in _read(path).lower() else 0
            if score > best_score:
                best_id, best_score = node["id"], score
                if score == 4:
                    break
        if best_id:
            self.open_note(best_id)


#Selftest

def _selftest() -> int:
    vault = DEFAULT_VAULT
    print(f"Vault: {vault}")
    graph = build_graph(vault)
    nodes, links = graph["nodes"], graph["links"]
    print(f"nodes={len(nodes)} links={len(links)} unresolved={graph['unresolved']}")
    if not nodes:
        print("FAIL: no notes found")
        return 1
    top = sorted(nodes, key=lambda n: (-n["degree"], n["title"].lower()))[:5]
    print("Top degree:")
    for node in top:
        print(f"  {node['degree']:>3}  {node['title']}  ({node['folder']}, {node['words']} words)")

    with tempfile.TemporaryDirectory() as tmp:
        root = Path(tmp)
        (root / "Projects").mkdir()
        (root / "Alpha Note.md").write_text(
            "# Alpha\n[[beta note]] [[Beta Note|the beta one]] [[Missing Note]] [[Alpha Note]]\n",
            encoding="utf-8")
        (root / "beta note.md").write_text(
            "[[ALPHA NOTE]] [[Alpha Note]]\n", encoding="utf-8")
        (root / "Projects" / "Gamma.md").write_text(
            "[[Beta Note]]\n", encoding="utf-8")

        test = build_graph(root)
        ids = sorted(node["id"] for node in test["nodes"])
        assert ids == ["Alpha Note", "Gamma", "beta note"], ids
        pairs = {(link["source"], link["target"]) for link in test["links"]}
        assert pairs == {("Alpha Note", "beta note"),
                         ("beta note", "Alpha Note"),
                         ("Gamma", "beta note")}, pairs
        assert len(test["links"]) == 3, test["links"]
        assert test["unresolved"] == 1, test["unresolved"]
        degree = {node["id"]: node["degree"] for node in test["nodes"]}
        assert degree == {"Alpha Note": 2, "beta note": 3, "Gamma": 1}, degree
        folder = {node["id"]: node["folder"] for node in test["nodes"]}
        assert folder["Gamma"] == "Projects" and folder["Alpha Note"] == "root", folder
        print("tricky links: ok (case, alias, missing, self, duplicate)")

        (root / "Safe.md").write_text(
            "<script>alert(1)</script>\n\n**bold** `code` [[Alpha Note|go]]\n\n"
            "```\n<b>raw</b>\n```\n\n> quoted\n\n1. one\n\n| A | B |\n|---|---|\n| 1 | 2 |\n",
            encoding="utf-8")
        page = render_note(root, "Safe")
        assert "<script" not in page.lower(), "unescaped script tag"
        assert "&lt;script&gt;" in page, "note text was not escaped"
        assert 'href="lunkvault:Alpha%20Note"' in page, "wikilink href missing"
        assert "<strong>bold</strong>" in page, "bold missing"
        assert "<code>code</code>" in page, "inline code missing"
        assert "&lt;b&gt;raw&lt;/b&gt;" in page, "fenced code was not escaped"
        assert "<blockquote>quoted</blockquote>" in page, "blockquote missing"
        assert "<ol><li>one</li></ol>" in page, "ordered list missing"
        assert "<th>A</th>" in page and "<td>1</td>" in page, "table missing"
        missing = render_note(root, "No Such Note")
        assert "Note not found" in missing
        print("render escape: ok (code, list, quote, table)")

        spare = root / "spare"
        spare.mkdir()
        assert build_graph(spare) == {"nodes": [], "links": [], "unresolved": 0}
        print("empty vault: ok")

    real = render_note(vault, top[0]["id"])
    assert "<script" not in real.lower(), "real note produced a script tag"
    assert "<main>" in real and 'class="crumb"' in real
    print(f"real note render: ok ({top[0]['id']}, {len(real)} bytes)")

    viewer = VIEWER_HTML.read_text(encoding="utf-8")
    assert "http://" not in viewer and "https://" not in viewer, "viewer has an external URL"
    assert viewer.count(GRAPH_MARKER) == 1, "viewer marker count is not 1"
    assert "vaultNav" in viewer and "window.__setGraph" in viewer
    injected = _viewer_html(graph)
    assert "window.__GRAPH__ = {" in injected
    assert '"nodes"' in injected
    print(f"viewer offline check: ok ({len(viewer)} bytes, no external URL)")
    print("SELFTEST OK")
    return 0


def main() -> int:
    args = sys.argv[1:]
    if "--selftest" in args:
        return _selftest()

    vault = DEFAULT_VAULT
    if "--vault" in args:
        index = args.index("--vault")
        if index + 1 < len(args):
            vault = Path(args[index + 1]).expanduser()

    app = Gtk.Application(application_id="dev.lunkman.LunkAgent.Vault")

    def on_activate(application):
        window = Gtk.ApplicationWindow(application=application)
        window.set_title("Vault")
        window.set_default_size(1360, 860)
        window.add(VaultPane(vault))
        window.show_all()

    app.connect("activate", on_activate)
    return app.run([sys.argv[0]])


if __name__ == "__main__":
    sys.exit(main())
