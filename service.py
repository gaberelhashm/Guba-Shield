"""GUBA Shield background service: watches new SMS, new downloads and newly installed apps.

Started from the Live Shield tool. It polls every few seconds (no special Java class needed), writes alerts to
the shared event log and shows a notification. Every step is wrapped so one failure never stops the service.
"""
import os
import time
import traceback

import core
import shieldcore as sc

POLL = 12
DATA = os.environ.get("PYTHON_SERVICE_ARGUMENT", "") or ""
if DATA:
    core.set_data_dir(DATA)


def safe(fn, *a, **kw):
    try:
        return fn(*a, **kw)
    except Exception as e:  # keep the service alive
        sc.add_event("error", "Service step failed", f"{fn.__name__}: {type(e).__name__}")
        return None


def watch_sms(state):
    rows = sc.read_inbox(limit=30, since_ms=state["sms_since"])
    if not rows:
        return
    state["sms_since"] = max(r["date"] for r in rows)
    blocked = core.load_settings().get("blocked_numbers", [])
    for m in sorted(rows, key=lambda r: r["date"]):
        res = sc.classify_sms(m["sender"], m["body"], blocked)
        if res["verdict"] != "OK":
            why = res["reasons"][0] if res["reasons"] else res["verdict"]
            sc.add_event("sms", f"{res['verdict']} SMS from {m['sender'][:20]}", why, res["score"])
            sc.notify(f"{res['verdict']} message", f"{m['sender'][:20]}: {why}", 1000 + (m["date"] % 1000))


def watch_downloads(state):
    seen = state["files"]
    for item in sc.scan_download_folders(limit=60):
        if item["path"] in seen:
            continue
        seen.add(item["path"])
        if state["first"]:
            continue  # existing files are not news
        if item["score"] >= 30:
            name = os.path.basename(item["path"])
            sc.add_event("file", f"Risky download: {name[:40]}", "; ".join(item["reasons"][:2]), item["score"])
            sc.notify("Risky file downloaded", f"{name[:40]} scored {item['score']}/100", 2000 + len(seen) % 500)


def watch_apps(state):
    apps = sc.list_apps_detailed()
    names = {a["package"] for a in apps}
    if state["pkgs"] is None:
        state["pkgs"] = names
        return
    new = [a for a in apps if a["package"] not in state["pkgs"]]
    gone = state["pkgs"] - names
    state["pkgs"] = names
    if not new:
        return
    dev = safe(sc.collect_device_state) or {}
    _, ranked = sc.analyze_spyware(new, dev)
    for r in ranked:
        sc.add_event("app", f"New app: {r['name'][:40]}", "; ".join(r["reasons"][:2]) or "Nothing suspicious found", r["score"])
        if r["score"] >= 30:
            sc.notify("Suspicious app installed", f"{r['name'][:40]} scored {r['score']}/100", 3000 + len(names) % 500)
    if gone:
        pass


def main():
    sc.add_event("info", "Live Shield started", "Watching in the background")
    state = {"sms_since": int(time.time() * 1000), "files": set(), "pkgs": None, "first": True}
    while True:
        cfg = sc.live_settings()
        if not cfg["on"]:
            break
        if cfg["sms"]:
            safe(watch_sms, state)
        if cfg["downloads"]:
            safe(watch_downloads, state)
        if cfg["apps"]:
            safe(watch_apps, state)
        state["first"] = False
        time.sleep(POLL)


if __name__ == "__main__":
    try:
        main()
    except Exception:
        try:
            sc.add_event("error", "Live Shield crashed", traceback.format_exc()[-200:])
        except Exception:
            pass
