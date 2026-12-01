"""Flag Crashlytics events that match the watched-issues list: crashes that should never happen.

    python watched_issues.py <events.json> [--list watched_issues.toml] [--json]
    python watched_issues.py --validate [--list watched_issues.toml]

The events are the JSON array bq prints for Crashlytics export rows, one row per event
(README.md, "Watched issues"). Exits 1 when the list is invalid.
"""
import argparse
import json
import re
import sys
from datetime import date
from pathlib import Path

import known_issues as ki

DEFAULT_LIST = Path(__file__).with_name("watched_issues.toml")
NAME_RE = re.compile(r"^[a-z0-9]+(-[a-z0-9]+)*$")
REQUIRED = ("name", "title", "why", "action", "added_on", "match")
OPTIONAL = ("notes",)
MATCHERS = ("exception", "method", "message", "log", "invariant")
MATCH_OPTIONAL = ("error_types",)


def name_parts(name):
    """A Java or Kotlin name as normalized parts, without its argument list or anonymous and lambda classes."""
    parts = re.split(r"[.$/]", (name or "").split("(")[0])
    return [ki.normalize(p) for p in parts if p and not p.isdigit() and p != "lambda"]


def type_matches(pattern, name):
    """Whether an exception type ends with the pattern's parts: SQLiteException matches android.database.sqlite.SQLiteException."""
    want, have = name_parts(pattern), name_parts(name)
    return bool(want) and have[-len(want):] == want


def method_matches(pattern, symbol):
    """Whether a frame's symbol holds the pattern's parts in a row, so a class alone matches all its methods and their lambdas."""
    want, have = name_parts(pattern), name_parts(symbol)
    return bool(want) and any(have[i:i + len(want)] == want for i in range(len(have) - len(want) + 1))


def _check_match(where, m):
    if not isinstance(m, dict):
        raise ki.ListError("%s: must be a [[watch.match]] table" % where)
    ki.check_fields(where, m, (), MATCHERS + MATCH_OPTIONAL)
    if not any(m.get(f) not in (None, "", []) for f in MATCHERS):
        raise ki.ListError("%s: needs at least one of %s" % (where, ", ".join(MATCHERS)))
    for f in ("exception", "method", "error_types"):
        v = m.get(f, [])
        if not isinstance(v, list) or not all(isinstance(x, str) and name_parts(x) for x in v):
            raise ki.ListError("%s: %s must be a list of names" % (where, f))
    for t in m.get("error_types", []):
        if t not in ki.ERROR_TYPES:
            raise ki.ListError("%s: error_types must be among %s" % (where, ", ".join(ki.ERROR_TYPES)))
    for f in ("message", "log"):
        if f in m:
            if not isinstance(m[f], str):
                raise ki.ListError("%s: %s must be a regular expression string" % (where, f))
            try:
                re.compile(m[f])
            except re.error as e:
                raise ki.ListError("%s: %s is not a valid regular expression: %s" % (where, f, e))
    if "invariant" in m and not (isinstance(m["invariant"], str) and m["invariant"].strip()):
        raise ki.ListError("%s: invariant must be a name" % where)


def _check_entry(n, e):
    where = "entry %d (%s)" % (n, e.get("name", "no name"))
    ki.check_fields(where, e, REQUIRED, OPTIONAL)
    if not isinstance(e["name"], str) or not NAME_RE.fullmatch(e["name"]):
        raise ki.ListError("%s: name must be lowercase words joined by hyphens" % where)
    if not isinstance(e["added_on"], date):
        raise ki.ListError("%s: added_on must be a TOML date, like 2026-12-01" % where)
    if not isinstance(e["match"], list):
        raise ki.ListError("%s: match must be one or more [[watch.match]] tables" % where)
    for k, m in enumerate(e["match"], 1):
        _check_match("%s match %d" % (where, k), m)


def load(path=DEFAULT_LIST):
    """The list as {name: entry}, raising ListError when an entry breaks a rule."""
    data = ki.read_toml(path, {"watch"})
    entries = {}
    for n, e in enumerate(data.get("watch", []), 1):
        _check_entry(n, e)
        if e["name"] in entries:
            raise ki.ListError("entry %d: %s is listed twice" % (n, e["name"]))
        entries[e["name"]] = e
    return entries


def custom_key(event, key):
    """A custom key's value, from the export's [{key, value}] list or a plain dict."""
    keys = event.get("custom_keys") or []
    if isinstance(keys, dict):
        return keys.get(key)
    return next((k.get("value") for k in keys if k.get("key") == key), None)


def frame_symbols(event):
    """The symbols of every frame in the exception chain, the blamed or crashed threads and the blame frame."""
    symbols = [f.get("symbol") for x in event.get("exceptions") or [] for f in x.get("frames") or []]
    symbols += [f.get("symbol") for t in event.get("threads") or [] if t.get("blamed") or t.get("crashed")
                for f in t.get("frames") or []]
    symbols.append((event.get("blame_frame") or {}).get("symbol"))
    return [s for s in symbols if s]


def matches(m, event):
    """Whether one [[watch.match]] table matches an event: every matcher it gives must hold."""
    if m.get("error_types") and event.get("error_type") not in m["error_types"]:
        return False
    exceptions = event.get("exceptions") or []
    if m.get("exception") and not any(type_matches(p, x.get("type")) for p in m["exception"] for x in exceptions):
        return False
    if m.get("method"):
        symbols = frame_symbols(event)
        if not any(method_matches(p, s) for p in m["method"] for s in symbols):
            return False
    if m.get("message") and not any(re.search(m["message"], x.get("exception_message") or "")
                                     for x in exceptions):
        return False
    if m.get("log") and not any(re.search(m["log"], line.get("message") or "")
                                for line in event.get("logs") or []):
        return False
    if m.get("invariant") and (custom_key(event, "invariant") or "").strip() != m["invariant"].strip():
        return False
    return True


def entry_matches(entry, event):
    """Whether any of the entry's match tables matches the event."""
    return any(matches(m, event) for m in entry["match"])


def app_version(event):
    return event.get("app_version") or (event.get("application") or {}).get("display_version")


def check(events, entries):
    """One finding per entry seen at least once in the events, in list order."""
    found = {}
    for event in events:
        for name, entry in entries.items():
            if not entry_matches(entry, event):
                continue
            f = found.setdefault(name, {"name": name, "title": entry["title"], "why": entry["why"],
                                        "action": entry["action"], "notes": entry.get("notes"),
                                        "events": 0, "devices": set(), "apps": set(), "versions": set(),
                                        "projects": set(), "error_types": set(), "issue_ids": set(),
                                        "first_seen": None, "last_seen": None, "sample_event_id": None})
            f["events"] += 1
            f["devices"].add(custom_key(event, "device_id") or event.get("installation_uuid"))
            f["apps"].add(event.get("app") or "commcare")
            f["versions"].add(app_version(event))
            f["projects"].add(ki.project_of(custom_key(event, "domain")) or None)
            f["error_types"].add(event.get("error_type"))
            f["issue_ids"].add(event.get("issue_id"))
            ts = event.get("event_timestamp")
            if ts:
                f["first_seen"] = min(filter(None, (f["first_seen"], ts)))
                f["last_seen"] = max(filter(None, (f["last_seen"], ts)))
            f["sample_event_id"] = f["sample_event_id"] or event.get("event_id")
    out = []
    for name in entries:
        if name in found:
            f = found[name]
            f["devices"] = len(f["devices"] - {None})
            for k in ("apps", "versions", "projects", "error_types", "issue_ids"):
                f[k] = sorted(f[k] - {None}, key=str)
            out.append(f)
    return out


def render(findings):
    out = ["## Watched issues", ""]
    if not findings:
        out.append("No watched issue was seen.")
        return "\n".join(out)
    out.append("| Watched issue | Events (devices) | Apps and versions | Projects | Why | What to do |")
    out.append("|---|---|---|---|---|---|")
    for f in findings:
        out.append("| %s `%s` | %d (%d) | %s; %s | %s | %s | %s |" % (
            f["title"], f["name"], f["events"], f["devices"], ", ".join(f["apps"]),
            ", ".join(f["versions"]) or "unknown version", ", ".join(f["projects"]) or "none reported",
            f["why"], f["action"]))
    return "\n".join(out)


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("events", nargs="?", help="events.json, Crashlytics export rows as bq prints them")
    ap.add_argument("--list", default=str(DEFAULT_LIST))
    ap.add_argument("--json", action="store_true", help="print the findings as JSON instead of markdown")
    ap.add_argument("--validate", action="store_true", help="only check the list")
    a = ap.parse_args(argv)
    try:
        entries = load(a.list)
    except ki.ListError as e:
        print("ERROR: %s" % e, file=sys.stderr)
        return 1
    if a.validate:
        print("%s: %d entries, valid" % (a.list, len(entries)))
        return 0
    if not a.events:
        ap.error("give events.json, or --validate")
    findings = check(json.loads(Path(a.events).read_text(encoding="utf-8")), entries)
    print(json.dumps(findings, indent=1) if a.json else render(findings))
    return 0


if __name__ == "__main__":
    sys.exit(main())
