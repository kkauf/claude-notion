#!/usr/bin/env python3
"""Konban Notion API helper. Called by Claude skill.

Usage:
  python3 notion-api.py board          # Active items (standup view)
  python3 notion-api.py all            # All items including Done/Grave
  python3 notion-api.py search "query" # Search active tasks by keyword
  python3 notion-api.py create "Task name" [--status "To Do 📝"] [--priority High] [--timebox "1 h"] [--due 2026-02-20]
  python3 notion-api.py update PAGE_ID [--status "Doing ⚡️"] [--priority High] [--timebox "1 h"] [--due 2026-02-20]
  python3 notion-api.py trash PAGE_ID  # Move to trash
  python3 notion-api.py done PAGE_ID   # Mark as Done
  python3 notion-api.py log PAGE_ID "message"  # Append scheduling log entry
  python3 notion-api.py history PAGE_ID        # Read page content (log entries)
"""

import json, os, sys, urllib.request, argparse

def load_env():
    env_path = os.path.expanduser("~/.claude/secrets/notion.env")
    with open(env_path) as f:
        for line in f:
            line = line.strip()
            if line and not line.startswith("#"):
                line = line.removeprefix("export ")
                key, _, val = line.partition("=")
                os.environ[key] = val

def api(method, path, data=None):
    load_env()
    token = os.environ["NOTION_TOKEN"]
    url = f"https://api.notion.com/v1/{path}"
    body = json.dumps(data).encode() if data else None
    req = urllib.request.Request(url, data=body, method=method, headers={
        "Authorization": f"Bearer {token}",
        "Notion-Version": "2022-06-28",
        "Content-Type": "application/json",
    })
    with urllib.request.urlopen(req) as resp:
        return json.loads(resp.read())

def db_id():
    load_env()
    return os.environ["KONBAN_DATABASE_ID"]

def format_item(item):
    title = "".join(t["plain_text"] for t in item["properties"]["Task name"]["title"])
    status = item["properties"]["Status"]["status"]["name"] if item["properties"]["Status"]["status"] else "-"
    p = item["properties"]["Priority"]["select"]
    priority = p["name"] if p else "-"
    t = item["properties"]["Timebox"]["select"]
    timebox = t["name"] if t else "-"
    d = item["properties"]["Due"]["date"]
    due = d["start"] if d else "-"
    return f"{status:25s} | {priority:8s} | {timebox:30s} | {due:12s} | {title} [{item['id']}]"

def cmd_board(args):
    data = api("POST", f"databases/{db_id()}/query", {
        "filter": {"and": [
            {"property": "Status", "status": {"does_not_equal": "Done \U0001f64c"}},
            {"property": "Status", "status": {"does_not_equal": "Grave \U0001faa6"}},
        ]},
        "sorts": [
            {"property": "Status", "direction": "ascending"},
            {"property": "Priority", "direction": "ascending"},
        ]
    })
    if not data["results"]:
        print("Board is empty — no active tasks.")
        return
    for item in data["results"]:
        print(format_item(item))

def cmd_all(args):
    data = api("POST", f"databases/{db_id()}/query", {
        "sorts": [
            {"property": "Status", "direction": "ascending"},
            {"property": "Priority", "direction": "ascending"},
        ],
        "page_size": 100,
    })
    for item in data["results"]:
        print(format_item(item))

def cmd_create(args):
    props = {
        "Task name": {"title": [{"text": {"content": args.name}}]},
        "Status": {"status": {"name": args.status}},
    }
    if args.priority:
        props["Priority"] = {"select": {"name": args.priority}}
    if args.timebox:
        props["Timebox"] = {"select": {"name": args.timebox}}
    if args.due:
        props["Due"] = {"date": {"start": args.due}}
    result = api("POST", "pages", {
        "parent": {"database_id": db_id()},
        "properties": props,
    })
    print(f"Created: {result['id']}")

def cmd_update(args):
    props = {}
    if args.name:
        props["Task name"] = {"title": [{"text": {"content": args.name}}]}
    if args.status:
        props["Status"] = {"status": {"name": args.status}}
    if args.priority:
        props["Priority"] = {"select": {"name": args.priority}}
    if args.timebox:
        props["Timebox"] = {"select": {"name": args.timebox}}
    if args.due:
        props["Due"] = {"date": {"start": args.due}}
    if not props:
        print("Nothing to update. Use --name, --status, --priority, --timebox, or --due.")
        sys.exit(1)
    result = api("PATCH", f"pages/{args.page_id}", {"properties": props})
    print(f"Updated: {result['id']}")

def cmd_trash(args):
    result = api("PATCH", f"pages/{args.page_id}", {"in_trash": True})
    print(f"Trashed: {result['id']}")

def cmd_done(args):
    result = api("PATCH", f"pages/{args.page_id}", {
        "properties": {"Status": {"status": {"name": "Done \U0001f64c"}}}
    })
    print(f"Done: {result['id']}")

def cmd_log(args):
    from datetime import date
    today = date.today().isoformat()
    api("PATCH", f"blocks/{args.page_id}/children", {
        "children": [{
            "object": "block",
            "type": "bulleted_list_item",
            "bulleted_list_item": {
                "rich_text": [
                    {"type": "text", "text": {"content": today}, "annotations": {"bold": True}},
                    {"type": "text", "text": {"content": f" — {args.message}"}},
                ]
            }
        }]
    })
    print(f"Logged: {today} — {args.message}")

def cmd_search(args):
    """Search tasks by keyword in title. Checks active tasks (not Done/Grave)."""
    data = api("POST", f"databases/{db_id()}/query", {
        "filter": {"and": [
            {"property": "Task name", "rich_text": {"contains": args.query}},
            {"property": "Status", "status": {"does_not_equal": "Done \U0001f64c"}},
            {"property": "Status", "status": {"does_not_equal": "Grave \U0001faa6"}},
        ]},
        "sorts": [{"property": "Status", "direction": "ascending"}],
    })
    if not data["results"]:
        print(f"No active tasks matching \"{args.query}\"")
        return
    for item in data["results"]:
        print(format_item(item))


def cmd_history(args):
    data = api("GET", f"blocks/{args.page_id}/children")
    blocks = data.get("results", [])
    if not blocks:
        print("No history.")
        return
    for block in blocks:
        btype = block.get("type", "")
        rt = block.get(btype, {}).get("rich_text", [])
        text = "".join(t["plain_text"] for t in rt)
        if text:
            print(f"  • {text}")

parser = argparse.ArgumentParser(description="Konban Notion API")
sub = parser.add_subparsers(dest="command")

sub.add_parser("board", help="Active items")
sub.add_parser("all", help="All items")

p_create = sub.add_parser("create", help="Create task")
p_create.add_argument("name")
p_create.add_argument("--status", default="To Do \U0001f4dd")
p_create.add_argument("--priority")
p_create.add_argument("--timebox")
p_create.add_argument("--due")

p_update = sub.add_parser("update", help="Update task")
p_update.add_argument("page_id")
p_update.add_argument("--name")
p_update.add_argument("--status")
p_update.add_argument("--priority")
p_update.add_argument("--timebox")
p_update.add_argument("--due")

p_trash = sub.add_parser("trash", help="Trash task")
p_trash.add_argument("page_id")

p_done = sub.add_parser("done", help="Mark done")
p_done.add_argument("page_id")

p_log = sub.add_parser("log", help="Append scheduling log entry")
p_log.add_argument("page_id")
p_log.add_argument("message")

p_search = sub.add_parser("search", help="Search tasks by keyword")
p_search.add_argument("query")

p_history = sub.add_parser("history", help="Read page content (log)")
p_history.add_argument("page_id")

args = parser.parse_args()
if not args.command:
    parser.print_help()
    sys.exit(1)

{"board": cmd_board, "all": cmd_all, "create": cmd_create,
 "update": cmd_update, "trash": cmd_trash, "done": cmd_done,
 "log": cmd_log, "history": cmd_history, "search": cmd_search}[args.command](args)
