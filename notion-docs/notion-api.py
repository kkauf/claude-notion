#!/usr/bin/env python3
"""KH Brain — Notion Knowledge Base API helper.

Hierarchical page structure under the 🧠 KH Brain page. Five sections
(Strategy, Operations, Product, Research, Archive) act as typed containers.
Metadata stored as a callout block at the top of each page.

Usage:
  python3 notion-api.py index                  # Hierarchical semantic map
  python3 notion-api.py index --all            # Include Archive section
  python3 notion-api.py read "Title"           # Full page content as markdown
  python3 notion-api.py update "Title"         # Update page content from stdin (full rewrite)
  python3 notion-api.py patch "Title" --section "H2 Name"  # Update one section only (fast)
  python3 notion-api.py create "Title" --parent "Section" --domain Strategy --summary "..."
  python3 notion-api.py move "Title" --to "Section"  # Move page between sections
  python3 notion-api.py search "query"         # Full-text search (includes section children)
  python3 notion-api.py comments "Title"       # List open comments with block context
  python3 notion-api.py comment "Title" "text" [-d discussion_id]  # Reply or create comment
  python3 notion-api.py archive "Title"        # Mark as archived in metadata
  python3 notion-api.py meta "Title"           # Update metadata (--domain, --summary, --status)
"""

import json, os, sys, re, urllib.request, urllib.error, argparse, time
from datetime import date
from concurrent.futures import ThreadPoolExecutor, as_completed

METADATA_ICON = "📋"

# ── Config ──────────────────────────────────────────────────────────────────

def load_env():
    env_path = os.path.expanduser("~/.claude/secrets/notion.env")
    with open(env_path) as f:
        for line in f:
            line = line.strip()
            if line and not line.startswith("#"):
                line = line.removeprefix("export ")
                key, _, val = line.partition("=")
                os.environ[key] = val

def api(method, path, data=None, _retries=3, _exit_on_error=True):
    load_env()
    token = os.environ["NOTION_TOKEN"]
    url = f"https://api.notion.com/v1/{path}"
    body = json.dumps(data).encode() if data else None
    for attempt in range(_retries):
        req = urllib.request.Request(url, data=body, method=method, headers={
            "Authorization": f"Bearer {token}",
            "Notion-Version": "2022-06-28",
            "Content-Type": "application/json",
        })
        try:
            with urllib.request.urlopen(req) as resp:
                return json.loads(resp.read())
        except urllib.error.HTTPError as e:
            if e.code == 429:
                retry_after = float(e.headers.get("Retry-After", 1))
                time.sleep(retry_after)
                continue
            err = e.read().decode()
            if _exit_on_error:
                print(f"API error {e.code}: {err}", file=sys.stderr)
                sys.exit(1)
            raise
    if _exit_on_error:
        print(f"API rate limited after {_retries} retries: {path}", file=sys.stderr)
        sys.exit(1)
    raise RuntimeError(f"Rate limited: {path}")

def brain_page_id():
    load_env()
    # Try generic name first, then legacy name for backward compatibility
    return os.environ.get("BRAIN_PAGE_ID") or os.environ["KH_BRAIN_PAGE_ID"]


# ── Metadata (callout block at top of each page) ──────────────────────────

def make_metadata_block(domain="", status="Current", updated="", summary=""):
    """Create a callout block containing page metadata."""
    if not updated:
        updated = date.today().isoformat()
    line1 = f"Domain: {domain} | Status: {status} | Updated: {updated}"
    content = f"{line1}\nSummary: {summary}" if summary else line1
    return {
        "object": "block",
        "type": "callout",
        "callout": {
            "icon": {"type": "emoji", "emoji": METADATA_ICON},
            "rich_text": [{"type": "text", "text": {"content": content[:2000]}}],
        }
    }

def parse_metadata(callout_block):
    """Parse metadata from a callout block. Returns dict."""
    meta = {"domain": "", "status": "Current", "updated": "", "summary": ""}
    rt = callout_block.get("callout", {}).get("rich_text", [])
    text = "".join(t.get("plain_text", "") for t in rt)
    lines = text.split("\n")

    # Parse first line: "Domain: X | Status: Y | Updated: Z"
    if lines:
        for part in lines[0].split("|"):
            part = part.strip()
            if part.startswith("Domain:"):
                meta["domain"] = part[7:].strip()
            elif part.startswith("Status:"):
                meta["status"] = part[7:].strip()
            elif part.startswith("Updated:"):
                meta["updated"] = part[8:].strip()

    # Parse second line: "Summary: ..."
    if len(lines) > 1 and lines[1].startswith("Summary:"):
        meta["summary"] = lines[1][8:].strip()

    return meta

def get_metadata(page_id):
    """Read the metadata callout from a page. Returns (meta_dict, block_id)."""
    blocks = api("GET", f"blocks/{page_id}/children?page_size=3")
    for block in blocks.get("results", []):
        if block.get("type") == "callout":
            icon = block.get("callout", {}).get("icon", {})
            if icon.get("emoji") == METADATA_ICON:
                return parse_metadata(block), block["id"]
    return {"domain": "", "status": "Current", "updated": "", "summary": ""}, None


# ── Markdown → Notion Blocks ───────────────────────────────────────────────

def parse_rich_text(text):
    """Convert markdown inline formatting to Notion rich text objects."""
    if not text:
        return [{"type": "text", "text": {"content": ""}}]

    segments = []
    pattern = re.compile(
        r'(\*\*(.+?)\*\*)'        # bold
        r'|(\*(.+?)\*)'           # italic
        r'|(~~(.+?)~~)'           # strikethrough
        r'|(`(.+?)`)'             # inline code
        r'|(\[([^\]]+)\]\(([^)]+)\))'  # link
    )

    pos = 0
    for m in pattern.finditer(text):
        if m.start() > pos:
            plain = text[pos:m.start()]
            if plain:
                segments.extend(_split_rich_text(plain))

        if m.group(2):  # bold
            segments.extend(_split_rich_text(m.group(2), bold=True))
        elif m.group(4):  # italic
            segments.extend(_split_rich_text(m.group(4), italic=True))
        elif m.group(6):  # strikethrough
            segments.extend(_split_rich_text(m.group(6), strikethrough=True))
        elif m.group(8):  # code
            segments.extend(_split_rich_text(m.group(8), code=True))
        elif m.group(10):  # link
            segments.append({
                "type": "text",
                "text": {"content": m.group(10)[:2000], "link": {"url": m.group(11)}},
            })

        pos = m.end()

    if pos < len(text):
        segments.extend(_split_rich_text(text[pos:]))

    return segments if segments else [{"type": "text", "text": {"content": ""}}]


def _split_rich_text(content, bold=False, italic=False, strikethrough=False, code=False):
    """Split text into chunks of max 2000 chars with annotations."""
    chunks = []
    for i in range(0, len(content), 2000):
        seg = {"type": "text", "text": {"content": content[i:i+2000]}}
        annotations = {}
        if bold: annotations["bold"] = True
        if italic: annotations["italic"] = True
        if strikethrough: annotations["strikethrough"] = True
        if code: annotations["code"] = True
        if annotations:
            seg["annotations"] = annotations
        chunks.append(seg)
    return chunks


def md_to_blocks(md_text):
    """Convert markdown text to Notion block objects."""
    lines = md_text.split('\n')
    blocks = []
    i = 0

    while i < len(lines):
        line = lines[i]

        # Code block
        if line.startswith('```'):
            lang = line[3:].strip() or "plain text"
            code_lines = []
            i += 1
            while i < len(lines) and not lines[i].startswith('```'):
                code_lines.append(lines[i])
                i += 1
            code_content = '\n'.join(code_lines)
            rt = _split_rich_text(code_content)
            blocks.append({
                "object": "block", "type": "code",
                "code": {"rich_text": rt, "language": lang}
            })
            i += 1
            continue

        # Table
        if line.strip().startswith('|') and '|' in line[1:]:
            table_lines = []
            while i < len(lines) and lines[i].strip().startswith('|'):
                stripped = lines[i].strip()
                if not re.match(r'^\|[\s\-:|]+\|$', stripped):
                    table_lines.append(stripped)
                i += 1
            if table_lines:
                blocks.append(_table_block(table_lines))
            continue

        if line.startswith('### '):
            blocks.append({"object": "block", "type": "heading_3",
                "heading_3": {"rich_text": parse_rich_text(line[4:])}})
        elif line.startswith('## '):
            blocks.append({"object": "block", "type": "heading_2",
                "heading_2": {"rich_text": parse_rich_text(line[3:])}})
        elif line.startswith('# '):
            blocks.append({"object": "block", "type": "heading_1",
                "heading_1": {"rich_text": parse_rich_text(line[2:])}})
        elif line.strip() in ('---', '***', '___'):
            blocks.append({"object": "block", "type": "divider", "divider": {}})
        elif line.startswith('> '):
            blocks.append({"object": "block", "type": "quote",
                "quote": {"rich_text": parse_rich_text(line[2:])}})
        elif line.startswith('- ') or line.startswith('* '):
            blocks.append({"object": "block", "type": "bulleted_list_item",
                "bulleted_list_item": {"rich_text": parse_rich_text(line[2:])}})
        elif re.match(r'^\d+\.\s', line):
            text = re.sub(r'^\d+\.\s', '', line)
            blocks.append({"object": "block", "type": "numbered_list_item",
                "numbered_list_item": {"rich_text": parse_rich_text(text)}})
        elif line.strip() == '':
            pass
        else:
            blocks.append({"object": "block", "type": "paragraph",
                "paragraph": {"rich_text": parse_rich_text(line)}})

        i += 1

    return blocks


def _table_block(table_lines):
    rows = []
    for line in table_lines:
        cells = [c.strip() for c in line.strip('|').split('|')]
        rows.append(cells)
    if not rows:
        return {"object": "block", "type": "paragraph", "paragraph": {"rich_text": []}}
    width = max(len(r) for r in rows)
    for r in rows:
        while len(r) < width:
            r.append("")
    table_rows = [{"type": "table_row", "table_row": {
        "cells": [parse_rich_text(cell) for cell in row]}} for row in rows]
    return {"object": "block", "type": "table", "table": {
        "table_width": width, "has_column_header": True,
        "has_row_header": False, "children": table_rows}}


# ── Notion Blocks → Markdown ───────────────────────────────────────────────

def blocks_to_md(blocks, skip_metadata=True):
    """Convert Notion blocks to markdown text."""
    lines = []
    for block in blocks:
        btype = block.get("type", "")

        # Skip metadata callout
        if skip_metadata and btype == "callout":
            icon = block.get("callout", {}).get("icon", {})
            if icon.get("emoji") == METADATA_ICON:
                continue

        if btype == "heading_1":
            lines.append(f"# {_rt_to_md(block['heading_1']['rich_text'])}")
            lines.append("")
        elif btype == "heading_2":
            lines.append(f"## {_rt_to_md(block['heading_2']['rich_text'])}")
            lines.append("")
        elif btype == "heading_3":
            lines.append(f"### {_rt_to_md(block['heading_3']['rich_text'])}")
            lines.append("")
        elif btype == "paragraph":
            text = _rt_to_md(block['paragraph']['rich_text'])
            lines.append(text)
            lines.append("")
        elif btype == "bulleted_list_item":
            text = _rt_to_md(block['bulleted_list_item']['rich_text'])
            lines.append(f"- {text}")
            if block.get("has_children"):
                children = _get_children(block["id"])
                for child in children:
                    ctype = child.get("type", "")
                    if ctype == "bulleted_list_item":
                        lines.append(f"  - {_rt_to_md(child[ctype]['rich_text'])}")
                    elif ctype == "numbered_list_item":
                        lines.append(f"  1. {_rt_to_md(child[ctype]['rich_text'])}")
        elif btype == "numbered_list_item":
            text = _rt_to_md(block['numbered_list_item']['rich_text'])
            lines.append(f"1. {text}")
            if block.get("has_children"):
                children = _get_children(block["id"])
                for child in children:
                    ctype = child.get("type", "")
                    if ctype in ("bulleted_list_item", "numbered_list_item"):
                        lines.append(f"   - {_rt_to_md(child[ctype]['rich_text'])}")
        elif btype == "code":
            lang = block['code'].get('language', '')
            if lang == 'plain text': lang = ''
            code = _rt_to_md(block['code']['rich_text'])
            lines.append(f"```{lang}")
            lines.append(code)
            lines.append("```")
            lines.append("")
        elif btype == "divider":
            lines.append("---")
            lines.append("")
        elif btype == "quote":
            text = _rt_to_md(block['quote']['rich_text'])
            for qline in text.split('\n'):
                lines.append(f"> {qline}")
            lines.append("")
        elif btype == "callout":
            text = _rt_to_md(block['callout']['rich_text'])
            lines.append(f"> {text}")
            lines.append("")
        elif btype == "table":
            table_rows = _get_children(block["id"]) if block.get("has_children") else []
            if table_rows:
                for idx, row in enumerate(table_rows):
                    if row.get("type") == "table_row":
                        cells = row["table_row"]["cells"]
                        cell_texts = [_rt_to_md(cell) for cell in cells]
                        lines.append("| " + " | ".join(cell_texts) + " |")
                        if idx == 0:
                            lines.append("|" + "|".join("---" for _ in cell_texts) + "|")
                lines.append("")
        elif btype == "toggle":
            text = _rt_to_md(block['toggle']['rich_text'])
            lines.append(f"### {text}")
            if block.get("has_children"):
                children = _get_children(block["id"])
                lines.append(blocks_to_md(children))
        elif btype in ("child_page", "child_database"):
            pass  # skip nested pages/databases
        else:
            data = block.get(btype, {})
            if isinstance(data, dict) and "rich_text" in data:
                lines.append(_rt_to_md(data["rich_text"]))
                lines.append("")

    return '\n'.join(lines)


def _rt_to_md(rich_text_list):
    parts = []
    for rt in rich_text_list:
        text = rt.get("plain_text", "")
        annotations = rt.get("annotations", {})
        link = rt.get("text", {}).get("link")
        if link:
            text = f"[{text}]({link['url']})"
        if annotations.get("code"):
            text = f"`{text}`"
        if annotations.get("bold"):
            text = f"**{text}**"
        if annotations.get("italic"):
            text = f"*{text}*"
        if annotations.get("strikethrough"):
            text = f"~~{text}~~"
        parts.append(text)
    return "".join(parts)


def _get_children(block_id):
    all_blocks = []
    cursor = None
    while True:
        path = f"blocks/{block_id}/children?page_size=100"
        if cursor:
            path += f"&start_cursor={cursor}"
        data = api("GET", path)
        all_blocks.extend(data.get("results", []))
        if not data.get("has_more"):
            break
        cursor = data.get("next_cursor")
    return all_blocks


# ── Section Cache ─────────────────────────────────────────────────────────

_section_cache = None  # {normalized_id: title}

def _get_section_cache():
    """Cache section page IDs (direct children of Brain root that are section containers)."""
    global _section_cache
    if _section_cache is not None:
        return _section_cache
    brain_id = brain_page_id()
    children = _get_children(brain_id)
    _section_cache = {}
    for child in children:
        if child.get("type") == "child_page":
            title = child["child_page"]["title"]
            if title in ("Strategy", "Operations", "Product", "Research", "Archive"):
                _section_cache[child["id"].replace("-", "")] = title
    return _section_cache


def _get_section_ids():
    """Return set of normalized section page IDs."""
    return set(_get_section_cache().keys())


def _find_section_page(section_name):
    """Find a section page by name. Returns page ID or None."""
    cache = _get_section_cache()
    for nid, title in cache.items():
        if title.lower() == section_name.lower():
            # Re-add dashes for Notion API
            return f"{nid[:8]}-{nid[8:12]}-{nid[12:16]}-{nid[16:20]}-{nid[20:]}"
    return None


# ── Page Operations ───────────────────────────────────────────────────────

def find_page(title):
    """Find a page by title — searches Brain root and all section children.

    Uses Notion Search API first (1 call), falls back to traversal if needed.
    """
    brain_id = brain_page_id()
    brain_id_norm = brain_id.replace("-", "")
    section_ids = _get_section_ids()
    valid_parents = {brain_id_norm} | section_ids

    # Try Search API first (fast — 1 call)
    data = api("POST", "search", {
        "query": title,
        "filter": {"value": "page", "property": "object"},
        "page_size": 20,
    })
    for page in data.get("results", []):
        parent = page.get("parent", {})
        parent_id = parent.get("page_id", "").replace("-", "")
        if parent_id not in valid_parents:
            continue
        title_prop = page.get("properties", {}).get("title", {}).get("title", [])
        page_title = "".join(t["plain_text"] for t in title_prop)
        if page_title == title:
            return page

    # Fallback: traverse Brain root children
    children = _get_children(brain_id)
    for child in children:
        if child.get("type") == "child_page":
            if child["child_page"]["title"] == title:
                return api("GET", f"pages/{child['id']}")

    # Fallback: traverse section children
    for section_id_norm in section_ids:
        sid = f"{section_id_norm[:8]}-{section_id_norm[8:12]}-{section_id_norm[12:16]}-{section_id_norm[16:20]}-{section_id_norm[20:]}"
        section_children = _get_children(sid)
        for child in section_children:
            if child.get("type") == "child_page":
                if child["child_page"]["title"] == title:
                    return api("GET", f"pages/{child['id']}")

    return None


def _delete_blocks_parallel(block_ids):
    """Delete a list of blocks in parallel."""
    if not block_ids:
        return
    total = len(block_ids)
    deleted = [0]

    def _delete_one(bid):
        api("DELETE", f"blocks/{bid}")
        deleted[0] += 1
        if deleted[0] % 20 == 0 or deleted[0] == total:
            print(f"  Deleting: {deleted[0]}/{total}", file=sys.stderr)

    # Notion rate limit: ~3 req/s average. 5 workers with retry-on-429 handles this.
    with ThreadPoolExecutor(max_workers=5) as pool:
        futures = [pool.submit(_delete_one, bid) for bid in block_ids]
        for f in as_completed(futures):
            f.result()  # raises if any deletion failed


def delete_all_blocks(page_id):
    """Delete all child blocks from a page (parallel for speed)."""
    blocks = _get_children(page_id)
    _delete_blocks_parallel([b["id"] for b in blocks])


def append_blocks(page_id, blocks):
    """Append blocks to a page. Handles batching (max 100 per request)."""
    for i in range(0, len(blocks), 100):
        batch = blocks[i:i+100]
        api("PATCH", f"blocks/{page_id}/children", {"children": batch})


def _insert_blocks_after(page_id, blocks, after_id=None):
    """Insert blocks after a specific block. Handles batching with correct ordering."""
    cursor = after_id
    for i in range(0, len(blocks), 100):
        batch = blocks[i:i+100]
        payload = {"children": batch}
        if cursor:
            payload["after"] = cursor
        result = api("PATCH", f"blocks/{page_id}/children", payload)
        # Track last inserted block ID for next batch
        created = result.get("results", [])
        if created:
            cursor = created[-1]["id"]


def _find_section(blocks, section_name):
    """Find a section by heading text. Returns (start_idx, end_idx, level) or None.

    The section spans from the heading to the next heading at the same or higher level.
    """
    section_start = None
    section_level = None

    for idx, block in enumerate(blocks):
        btype = block.get("type", "")
        if btype in ("heading_1", "heading_2", "heading_3"):
            text = _rt_to_md(block[btype]["rich_text"]).strip()
            if text == section_name:
                section_start = idx
                section_level = int(btype[-1])
                break

    if section_start is None:
        return None

    # Find section end: next heading at same or higher level, or end of page
    section_end = len(blocks)
    for idx in range(section_start + 1, len(blocks)):
        btype = blocks[idx].get("type", "")
        if btype in ("heading_1", "heading_2", "heading_3"):
            level = int(btype[-1])
            if level <= section_level:
                section_end = idx
                break

    return section_start, section_end, section_level


# ── Comments ──────────────────────────────────────────────────────────────

def _get_all_blocks_deep(page_id):
    """Get all blocks including nested children (table rows, toggle contents, etc.).
    Returns (flat_list, block_map) where block_map includes nested blocks."""
    top_blocks = _get_children(page_id)

    # Find blocks with children that need deep scanning
    parents_to_scan = [b["id"] for b in top_blocks if b.get("has_children")]

    nested_blocks = []
    if parents_to_scan:
        def _fetch_children(bid):
            try:
                return _get_children(bid)
            except Exception:
                return []

        with ThreadPoolExecutor(max_workers=5) as pool:
            futures = [pool.submit(_fetch_children, bid) for bid in parents_to_scan]
            for f in as_completed(futures):
                nested_blocks.extend(f.result())

    all_blocks = top_blocks + nested_blocks
    return all_blocks


def _fetch_all_comments(page_id, all_blocks):
    """Fetch all unresolved comments from page + all blocks (including nested) in parallel."""
    ids = [page_id]
    for b in all_blocks:
        btype = b.get("type", "")
        if btype not in ("divider", "breadcrumb"):
            ids.append(b["id"])

    all_comments = []
    checked = [0]
    total = len(ids)

    def _fetch_one(bid):
        try:
            comments = []
            cursor = None
            while True:
                path = f"comments?block_id={bid}&page_size=100"
                if cursor:
                    path += f"&start_cursor={cursor}"
                data = api("GET", path, _exit_on_error=False)
                comments.extend(data.get("results", []))
                if not data.get("has_more"):
                    break
                cursor = data.get("next_cursor")
            checked[0] += 1
            if checked[0] % 25 == 0 or checked[0] == total:
                print(f"  Scanning: {checked[0]}/{total}", file=sys.stderr)
            return comments
        except Exception:
            checked[0] += 1
            return []

    t0 = time.time()
    print(f"Scanning {total} blocks for comments...", file=sys.stderr)
    with ThreadPoolExecutor(max_workers=5) as pool:
        futures = [pool.submit(_fetch_one, bid) for bid in ids]
        for f in as_completed(futures):
            all_comments.extend(f.result())
    elapsed = time.time() - t0
    print(f"  Done in {elapsed:.1f}s", file=sys.stderr)

    # Deduplicate (same comment can appear from parent and child block queries)
    seen = set()
    unique = []
    for c in all_comments:
        cid = c["id"]
        if cid not in seen:
            seen.add(cid)
            unique.append(c)
    return unique


# ── Commands ───────────────────────────────────────────────────────────────

def _block_context(block):
    """Get readable context from a block, including table_row cells."""
    btype = block.get("type", "")
    if btype == "table_row":
        cells = block.get("table_row", {}).get("cells", [])
        cell_texts = []
        for cell in cells:
            cell_texts.append("".join(t.get("plain_text", "") for t in cell))
        return " | ".join(cell_texts)
    return blocks_to_md([block], skip_metadata=False).strip()


def cmd_comments(args):
    """List all open comments on a page with block context."""
    page = find_page(args.title)
    if not page:
        print(f"Page not found: {args.title}", file=sys.stderr)
        sys.exit(1)

    page_id = page["id"]

    # Deep scan: get all blocks including nested (table rows, toggle contents, etc.)
    print("Loading page blocks (including nested)...", file=sys.stderr)
    all_blocks = _get_all_blocks_deep(page_id)

    # Build block map with all blocks (including nested)
    block_map = {b["id"].replace("-", ""): b for b in all_blocks}

    # Also build a parent→children mapping for section lookup
    # Top-level blocks are used for section headings
    top_blocks = _get_children(page_id)

    all_comments = _fetch_all_comments(page_id, all_blocks)

    if not all_comments:
        print(f"No open comments on \"{args.title}\"")
        return

    # Group by discussion_id
    discussions = {}
    for c in all_comments:
        did = c["discussion_id"]
        discussions.setdefault(did, []).append(c)

    # Sort discussions by first comment's created_time
    sorted_discussions = sorted(
        discussions.items(),
        key=lambda x: min(c.get("created_time", "") for c in x[1])
    )

    print(f"## Comments on \"{args.title}\" ({len(sorted_discussions)} discussions)\n")

    for i, (did, thread) in enumerate(sorted_discussions, 1):
        # Find what block this discussion is on
        parent = thread[0].get("parent", {})
        parent_id = parent.get("block_id", parent.get("page_id", "")).replace("-", "")

        context = ""
        if parent_id in block_map:
            block = block_map[parent_id]
            context = _block_context(block)

        # Section hint: find nearest heading in top-level blocks
        # For nested blocks (table rows), find the parent table's position
        section = ""
        search_id = parent_id
        # If block isn't in top-level, search for its parent (e.g., table that contains this row)
        if search_id not in {b["id"].replace("-", ""): True for b in top_blocks}:
            # Find which top-level block contains this nested block
            for tb in top_blocks:
                if tb.get("has_children"):
                    # Check if any child matches
                    for nb in all_blocks:
                        if (nb["id"].replace("-", "") == search_id and
                                nb.get("parent", {}).get("block_id", "").replace("-", "") == tb["id"].replace("-", "")):
                            search_id = tb["id"].replace("-", "")
                            break

        # Now find the section heading
        target_idx = next((j for j, b in enumerate(top_blocks)
                           if b["id"].replace("-", "") == search_id), None)
        if target_idx is not None:
            for j in range(target_idx - 1, -1, -1):
                btype = top_blocks[j].get("type", "")
                if btype in ("heading_1", "heading_2", "heading_3"):
                    section = _rt_to_md(top_blocks[j][btype]["rich_text"]).strip()
                    break

        print(f"[{i}] Discussion: {did}")
        if section:
            print(f"    Section: {section}")
        if context:
            print(f"    On: \"{context[:200]}\"")
        else:
            print(f"    On: (page-level)")

        for c in sorted(thread, key=lambda x: x.get("created_time", "")):
            text = "".join(t.get("plain_text", "") for t in c.get("rich_text", []))
            ts = c.get("created_time", "")[:16].replace("T", " ")
            print(f"    > [{ts}] {text}")
        print()


def cmd_comment(args):
    """Reply to a comment discussion or add a new page-level comment."""
    text = args.text
    if not text and not sys.stdin.isatty():
        text = sys.stdin.read().strip()
    if not text:
        print("Provide comment text as argument or via stdin", file=sys.stderr)
        sys.exit(1)

    if args.discussion:
        api("POST", "comments", {
            "discussion_id": args.discussion,
            "rich_text": [{"type": "text", "text": {"content": text[:2000]}}]
        })
        print(f"Replied to discussion {args.discussion[:8]}...")
    else:
        page = find_page(args.title)
        if not page:
            print(f"Page not found: {args.title}", file=sys.stderr)
            sys.exit(1)
        api("POST", "comments", {
            "parent": {"page_id": page["id"]},
            "rich_text": [{"type": "text", "text": {"content": text[:2000]}}]
        })
        print(f"Commented on \"{args.title}\"")


def cmd_index(args):
    """List all pages with summaries — hierarchical semantic map."""
    brain_id = brain_page_id()
    children = _get_children(brain_id)
    section_ids = _get_section_ids()
    show_all = getattr(args, 'all', False)

    # Separate root-level pages from sections
    root_pages = []
    sections = {}  # {title: page_id}

    for child in children:
        if child.get("type") != "child_page":
            continue
        cid = child["id"].replace("-", "")
        title = child["child_page"]["title"]
        if cid in section_ids:
            sections[title] = child["id"]
        else:
            meta, _ = get_metadata(child["id"])
            if meta["status"] == "Archived" and not show_all:
                continue
            root_pages.append((title, meta))

    # Fetch section children in parallel
    section_pages = {}  # {section_title: [(page_title, meta), ...]}
    section_order = ["Strategy", "Operations", "Product", "Research"]
    if show_all:
        section_order.append("Archive")

    def _fetch_section(section_title):
        sid = sections.get(section_title)
        if not sid:
            return section_title, []
        section_children = _get_children(sid)
        pages = []
        for child in section_children:
            if child.get("type") != "child_page":
                continue
            title = child["child_page"]["title"]
            meta, _ = get_metadata(child["id"])
            if meta["status"] == "Archived" and not show_all:
                continue
            pages.append((title, meta))
        return section_title, pages

    with ThreadPoolExecutor(max_workers=5) as pool:
        futures = [pool.submit(_fetch_section, s) for s in section_order if s in sections]
        for f in as_completed(futures):
            sec_title, pages = f.result()
            section_pages[sec_title] = pages

    # Print root-level pages
    if root_pages:
        root_pages.sort(key=lambda x: x[0])
        for title, meta in root_pages:
            summary = meta['summary'][:70] if meta['summary'] else ''
            print(f"  {title:42s} {meta['updated']:12s}  {summary}")

    # Print sections
    section_icons = {"Strategy": "🧭", "Operations": "⚙️", "Product": "🏗️", "Research": "🔬", "Archive": "📦"}
    for sec in section_order:
        if sec not in section_pages:
            continue
        pages = section_pages[sec]
        icon = section_icons.get(sec, "")
        print(f"\n{icon} {sec}/")
        if not pages:
            print(f"  (empty)")
            continue
        pages.sort(key=lambda x: x[0])
        for title, meta in pages:
            summary = meta['summary'][:70] if meta['summary'] else ''
            print(f"  {title:42s} {meta['updated']:12s}  {summary}")


def cmd_read(args):
    """Read full page content as markdown."""
    page = find_page(args.title)
    if not page:
        print(f"Page not found: {args.title}", file=sys.stderr)
        sys.exit(1)

    if not args.raw:
        meta, _ = get_metadata(page["id"])
        print(f"# {args.title}")
        print(f"")
        print(f"> **Domain:** {meta['domain']} | **Status:** {meta['status']} | **Updated:** {meta['updated']}")
        if meta['summary']:
            print(f"> **Summary:** {meta['summary']}")
        print(f"")

    blocks = _get_children(page["id"])
    md = blocks_to_md(blocks, skip_metadata=True)
    print(md)


def _has_open_comments(page_id):
    """Quick check: does this page have any open comments? Returns count."""
    try:
        data = api("GET", f"comments?block_id={page_id}&page_size=1", _exit_on_error=False)
        page_comments = len(data.get("results", []))
        if page_comments > 0:
            return True
        # Also spot-check first few content blocks (catches most inline comments)
        blocks = api("GET", f"blocks/{page_id}/children?page_size=10", _exit_on_error=False)
        for b in blocks.get("results", []):
            if b.get("type") in ("divider", "breadcrumb"):
                continue
            data = api("GET", f"comments?block_id={b['id']}&page_size=1", _exit_on_error=False)
            if data.get("results"):
                return True
        return False
    except Exception:
        return False  # If we can't check, don't block the operation


def cmd_update(args):
    """Update page content from stdin/file. Preserves metadata callout."""
    page = find_page(args.title)
    if not page:
        print(f"Page not found: {args.title}", file=sys.stderr)
        sys.exit(1)

    if args.file:
        with open(args.file) as f:
            content = f.read()
    elif not sys.stdin.isatty():
        content = sys.stdin.read()
    else:
        print("Provide content via stdin or --file", file=sys.stderr)
        sys.exit(1)

    # Safety check: abort if page has open comments (update = delete-all = nuke comments)
    if not getattr(args, 'force', False):
        print("Checking for open comments...", file=sys.stderr)
        if _has_open_comments(page["id"]):
            print(f"⚠ ABORT: \"{args.title}\" has open comments.", file=sys.stderr)
            print(f"  `update` does a full delete+rewrite which DESTROYS all comments.", file=sys.stderr)
            print(f"  Use `patch --section \"Name\"` to update specific sections (preserves comments).", file=sys.stderr)
            print(f"  Or use --force to override this safety check.", file=sys.stderr)
            sys.exit(1)

    # Preserve existing metadata
    meta, _ = get_metadata(page["id"])
    meta["updated"] = date.today().isoformat()

    content_blocks = md_to_blocks(content)
    total_blocks = len(content_blocks) + 1  # +1 for metadata

    t0 = time.time()
    print(f"Updating {args.title} ({total_blocks} blocks)...", file=sys.stderr)

    # Delete all blocks (parallel)
    delete_all_blocks(page["id"])
    t1 = time.time()
    print(f"  Deleted in {t1-t0:.1f}s. Appending...", file=sys.stderr)

    # Brief pause to let Notion commit deletions before appending
    # (Without this, first batch can be silently lost due to eventual consistency)
    time.sleep(1)

    # Metadata callout first, then content
    all_blocks = [make_metadata_block(**meta)]
    all_blocks.extend(content_blocks)

    if all_blocks:
        append_blocks(page["id"], all_blocks)

    # Verify block count matches expectations
    verify_blocks = _get_children(page["id"])
    actual = len(verify_blocks)
    expected = len(all_blocks)
    if actual < expected * 0.9:  # More than 10% loss = likely bug
        print(f"  WARNING: Expected ~{expected} blocks but found {actual}. First batch may have been lost.", file=sys.stderr)

    elapsed = time.time() - t0
    print(f"Updated: {args.title} ({len(content_blocks)} blocks in {elapsed:.1f}s)")


def cmd_create(args):
    """Create a new page under the Brain page or a section."""
    parent_id = brain_page_id()
    if getattr(args, 'parent', None):
        section_id = _find_section_page(args.parent)
        if not section_id:
            print(f"Section not found: {args.parent}", file=sys.stderr)
            print(f"Available sections: {', '.join(_get_section_cache().values())}", file=sys.stderr)
            sys.exit(1)
        parent_id = section_id

    page_data = {
        "parent": {"page_id": parent_id},
        "properties": {
            "title": {"title": [{"text": {"content": args.title}}]}
        },
    }
    if getattr(args, 'icon', None):
        page_data["icon"] = {"type": "emoji", "emoji": args.icon}
    page = api("POST", "pages", page_data)

    # Build metadata callout
    meta_block = make_metadata_block(
        domain=args.domain or "",
        status=args.status or "Current",
        summary=args.summary or "",
    )

    # Read content if provided
    content = None
    if args.file:
        with open(args.file) as f:
            content = f.read()
    elif not sys.stdin.isatty():
        content = sys.stdin.read()

    all_blocks = [meta_block]
    if content:
        content_blocks = md_to_blocks(content)
        all_blocks.extend(content_blocks)

    append_blocks(page["id"], all_blocks)
    content_count = len(all_blocks) - 1  # exclude metadata
    print(f"Created: {args.title} ({content_count} blocks)")


def cmd_move(args):
    """Move a page to a different section via copy-and-archive.

    Notion API doesn't support reparenting pages between pages, so we:
    1. Create a new page under the target section
    2. Copy all blocks from the old page
    3. Archive the old page (set title to "[Migrated] ...")
    """
    page = find_page(args.title)
    if not page:
        print(f"Page not found: {args.title}", file=sys.stderr)
        sys.exit(1)

    if args.to.lower() == "root":
        target_id = brain_page_id()
    else:
        target_id = _find_section_page(args.to)
        if not target_id:
            print(f"Section not found: {args.to}", file=sys.stderr)
            print(f"Available: {', '.join(_get_section_cache().values())}, root", file=sys.stderr)
            sys.exit(1)

    old_id = page["id"]
    title = args.title
    t0 = time.time()

    # 1. Read all blocks from old page
    blocks = _get_children(old_id)
    print(f"Moving \"{title}\" ({len(blocks)} blocks)...", file=sys.stderr)

    # 2. Create new page under target
    new_page = api("POST", "pages", {
        "parent": {"page_id": target_id},
        "properties": {
            "title": {"title": [{"text": {"content": title}}]}
        },
    })
    new_id = new_page["id"]

    # 3. Copy blocks — rebuild as new block objects (strip IDs and read-only fields)
    def _clean_block(block):
        """Convert an existing block to a create-compatible block object."""
        btype = block.get("type", "")
        if btype in ("child_page", "child_database", "unsupported"):
            return None

        new_block = {"object": "block", "type": btype}

        # Copy the type-specific content
        if btype in block:
            content = block[btype]
            # For blocks with children (tables, toggles, etc.), we need to handle recursively
            cleaned = {}
            for key, val in content.items():
                if key == "children":
                    continue  # Skip — we'll handle nested blocks separately
                cleaned[key] = val
            new_block[btype] = cleaned

        return new_block

    # Process blocks — handle tables specially (they need children inline)
    blocks_to_append = []
    for block in blocks:
        cleaned = _clean_block(block)
        if cleaned is None:
            continue

        btype = block.get("type", "")
        # Tables and toggles need their children embedded
        if block.get("has_children") and btype in ("table", "toggle", "column_list"):
            children = _get_children(block["id"])
            child_blocks = []
            for child in children:
                cleaned_child = _clean_block(child)
                if cleaned_child:
                    child_blocks.append(cleaned_child)
            if child_blocks:
                cleaned[btype]["children"] = child_blocks

        blocks_to_append.append(cleaned)

    # 4. Append blocks to new page
    if blocks_to_append:
        append_blocks(new_id, blocks_to_append)

    # 5. Archive old page
    api("PATCH", f"pages/{old_id}", {
        "archived": True,
    })

    elapsed = time.time() - t0
    print(f"Moved: \"{title}\" -> {args.to} ({len(blocks_to_append)} blocks, {elapsed:.1f}s)")


def cmd_search(args):
    """Search pages by text."""
    data = api("POST", "search", {
        "query": args.query,
        "filter": {"value": "page", "property": "object"},
        "page_size": 20,
    })

    brain_id = brain_page_id().replace("-", "")
    section_ids = _get_section_ids()
    section_cache = _get_section_cache()
    valid_parents = {brain_id} | section_ids

    for page in data["results"]:
        parent = page.get("parent", {})
        parent_id = parent.get("page_id", "").replace("-", "")
        if parent_id not in valid_parents:
            continue
        # Skip section container pages themselves
        page_id_norm = page["id"].replace("-", "")
        if page_id_norm in section_ids:
            continue
        title_prop = page.get("properties", {}).get("title", {}).get("title", [])
        title = "".join(t["plain_text"] for t in title_prop)
        section = section_cache.get(parent_id, "")
        section_label = f" [{section}]" if section else ""
        meta, _ = get_metadata(page["id"])
        print(f"{title:40s} | {section_label:14s} | {meta['summary'][:60]}")


def cmd_archive(args):
    """Mark page as archived in metadata."""
    page = find_page(args.title)
    if not page:
        print(f"Page not found: {args.title}", file=sys.stderr)
        sys.exit(1)

    meta, block_id = get_metadata(page["id"])
    if block_id:
        api("DELETE", f"blocks/{block_id}")

    meta["status"] = "Archived"
    meta["updated"] = date.today().isoformat()
    append_blocks_at_start(page["id"], [make_metadata_block(**meta)])
    print(f"Archived: {args.title}")


def cmd_patch(args):
    """Patch a single section of a page instead of rewriting the whole page.

    Algorithm:
    1. Find the page, read all blocks
    2. Locate the target section by heading text
    3. Delete only the blocks in that section
    4. Insert new blocks at the same position
    5. Update metadata timestamp
    """
    page = find_page(args.title)
    if not page:
        print(f"Page not found: {args.title}", file=sys.stderr)
        sys.exit(1)

    if args.file:
        with open(args.file) as f:
            content = f.read()
    elif not sys.stdin.isatty():
        content = sys.stdin.read()
    else:
        print("Provide section content via stdin or --file", file=sys.stderr)
        sys.exit(1)

    t0 = time.time()
    blocks = _get_children(page["id"])
    result = _find_section(blocks, args.section)
    if result is None:
        print(f"Section not found: \"{args.section}\"", file=sys.stderr)
        print("Available sections:", file=sys.stderr)
        for b in blocks:
            btype = b.get("type", "")
            if btype in ("heading_1", "heading_2", "heading_3"):
                text = _rt_to_md(b[btype]["rich_text"]).strip()
                print(f"  [{btype[-1]}] {text}", file=sys.stderr)
        sys.exit(1)

    start_idx, end_idx, level = result
    section_blocks = blocks[start_idx:end_idx]
    section_ids = [b["id"] for b in section_blocks]

    # Determine anchor: block just before the section (for reinsertion)
    anchor_id = blocks[start_idx - 1]["id"] if start_idx > 0 else None

    print(f"Patching \"{args.section}\" in {args.title} ({len(section_ids)} blocks to replace)...", file=sys.stderr)

    # Delete old section blocks
    _delete_blocks_parallel(section_ids)
    t1 = time.time()
    print(f"  Deleted in {t1-t0:.1f}s. Inserting...", file=sys.stderr)

    # Convert new content to blocks
    new_blocks = md_to_blocks(content)

    # Insert at the right position
    _insert_blocks_after(page["id"], new_blocks, after_id=anchor_id)

    # Update metadata timestamp
    meta, block_id = get_metadata(page["id"])
    if block_id:
        meta["updated"] = date.today().isoformat()
        api("PATCH", f"blocks/{block_id}", {
            "callout": {
                "icon": {"type": "emoji", "emoji": METADATA_ICON},
                "rich_text": [{
                    "type": "text",
                    "text": {"content": f"Domain: {meta['domain']} | Status: {meta['status']} | Updated: {meta['updated']}\nSummary: {meta['summary']}"[:2000]}
                }],
            }
        })

    elapsed = time.time() - t0
    print(f"Patched: \"{args.section}\" in {args.title} ({len(new_blocks)} blocks in {elapsed:.1f}s)")


def cmd_meta(args):
    """Update page metadata callout.

    Strategy: If metadata callout exists, update it IN-PLACE via block PATCH
    (fast, safe — no content deletion). Only use append for pages without metadata.
    """
    page = find_page(args.title)
    if not page:
        print(f"Page not found: {args.title}", file=sys.stderr)
        sys.exit(1)

    meta, block_id = get_metadata(page["id"])

    if args.domain: meta["domain"] = args.domain
    if args.summary: meta["summary"] = args.summary
    if args.status: meta["status"] = args.status
    meta["updated"] = date.today().isoformat()

    # Update page properties (name, icon) in one call if needed
    page_patch = {}
    if args.name:
        page_patch["properties"] = {"title": {"title": [{"text": {"content": args.name}}]}}
    if getattr(args, 'icon', None):
        page_patch["icon"] = {"type": "emoji", "emoji": args.icon}
    if page_patch:
        api("PATCH", f"pages/{page['id']}", page_patch)

    # Build the metadata text
    meta_text = f"Domain: {meta.get('domain', '')} | Status: {meta.get('status', 'Current')} | Updated: {meta['updated']}"
    if meta.get("summary"):
        meta_text += f"\nSummary: {meta['summary']}"

    if block_id:
        # UPDATE IN-PLACE — fast and safe, no content deletion
        api("PATCH", f"blocks/{block_id}", {
            "callout": {
                "rich_text": [{"type": "text", "text": {"content": meta_text}}]
            }
        })
    else:
        # No existing metadata — append new callout at end (Notion only supports append)
        append_blocks(page["id"], [make_metadata_block(**meta)])

    print(f"Updated metadata: {args.title if not args.name else args.name}")


def append_blocks_at_start(page_id, blocks):
    """Append blocks (Notion only supports append, so metadata goes first on fresh pages)."""
    append_blocks(page_id, blocks)


# ── CLI ────────────────────────────────────────────────────────────────────

parser = argparse.ArgumentParser(description="KH Brain — Notion Knowledge Base")
sub = parser.add_subparsers(dest="command")

p_index = sub.add_parser("index", help="Semantic map")
p_index.add_argument("--all", action="store_true", help="Include Archive section")

p_read = sub.add_parser("read", help="Read page as markdown")
p_read.add_argument("title")
p_read.add_argument("--raw", action="store_true", help="Skip metadata header")

p_update = sub.add_parser("update", help="Update page content")
p_update.add_argument("title")
p_update.add_argument("--file", help="Read content from file instead of stdin")
p_update.add_argument("--force", action="store_true", help="Skip open-comment safety check")

p_create = sub.add_parser("create", help="Create page")
p_create.add_argument("title")
p_create.add_argument("--domain", default="")
p_create.add_argument("--summary", default="")
p_create.add_argument("--status", default="Current")
p_create.add_argument("--file", help="Read content from file instead of stdin")
p_create.add_argument("--parent", help="Section name to create under (default: Brain root)")
p_create.add_argument("--icon", help="Emoji icon for the page (e.g. '🔬')")

p_move = sub.add_parser("move", help="Move page to a section")
p_move.add_argument("title")
p_move.add_argument("--to", required=True, help="Target section name (or 'root')")

p_patch = sub.add_parser("patch", help="Patch a single section of a page")
p_patch.add_argument("title")
p_patch.add_argument("--section", required=True, help="Heading text of the section to replace")
p_patch.add_argument("--file", help="Read section content from file instead of stdin")

p_comments = sub.add_parser("comments", help="List open comments on a page")
p_comments.add_argument("title")

p_comment = sub.add_parser("comment", help="Reply to or add a comment")
p_comment.add_argument("title")
p_comment.add_argument("text")
p_comment.add_argument("--discussion", "-d", help="Reply to this discussion ID")

p_search = sub.add_parser("search", help="Search pages")
p_search.add_argument("query")

p_archive = sub.add_parser("archive", help="Archive page")
p_archive.add_argument("title")

p_meta = sub.add_parser("meta", help="Update metadata")
p_meta.add_argument("title")
p_meta.add_argument("--domain")
p_meta.add_argument("--summary")
p_meta.add_argument("--status")
p_meta.add_argument("--name")
p_meta.add_argument("--icon")

args = parser.parse_args()
if not args.command:
    parser.print_help()
    sys.exit(1)

{"index": cmd_index, "read": cmd_read, "update": cmd_update, "patch": cmd_patch,
 "create": cmd_create, "move": cmd_move, "search": cmd_search, "comments": cmd_comments,
 "comment": cmd_comment, "archive": cmd_archive, "meta": cmd_meta}[args.command](args)
