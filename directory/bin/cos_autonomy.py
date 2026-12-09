#!/usr/bin/env python3
"""cos_autonomy.py - read and toggle the user-editable autonomy switch.

  cos.py autonomy              print whether autonomy hooks are active
  cos.py autonomy on           enable autonomy hooks
  cos.py autonomy off          disable autonomy hooks
"""
import os
import re
import sys

sys.path.insert(0, os.path.dirname(os.path.realpath(__file__)))
import cosconfig  # noqa: E402
import costate  # noqa: E402


def state(where, cfg):
    """("on"|"off", reason)."""
    if os.path.exists(costate.off_switch(where)):
        return "off", "kill switch file"
    val = str(cfg.get("autonomy") or "on").strip().lower()
    if val == "off":
        return "off", "autonomy: off in cos-config.yaml"
    return "on", "default"


def set_mode(where, mode):
    """Edit only the autonomy: line in the user's config, creating it if needed. Remove kill-switch when enabling."""
    mode = "off" if str(mode).strip().lower() == "off" else "on"
    path = where["config"]
    lines = []
    if os.path.exists(path):
        with open(path, encoding="utf-8", newline="") as f:
            lines = f.readlines()
    pat = re.compile(r'^([ \t]*autonomy[ \t]*:[ \t]*)["\']?\w+["\']?(.*)$', re.I)
    replaced = False
    for i, line in enumerate(lines):
        m = pat.match(line)
        if m:
            lines[i] = m.group(1) + mode + m.group(2)
            replaced = True
            break
    if not replaced:
        if lines and not lines[-1].endswith("\n") and not lines[-1].endswith("\r"):
            lines.append("\n")
        lines.append("autonomy: %s\n" % mode)
    os.makedirs(os.path.dirname(path), exist_ok=True)
    tmp = "%s.%d.tmp" % (path, os.getpid())
    with open(tmp, "w", encoding="utf-8", newline="") as f:
        f.writelines(lines)
    os.replace(tmp, path)
    if mode == "on":
        ks = costate.off_switch(where)
        if os.path.exists(ks):
            os.remove(ks)
    return "autonomy: %s" % mode


def main(args):
    if args and args[0].lower() == "autonomy":
        args = args[1:]
    where = costate.resolve()
    cfg = cosconfig.load(where["config"])
    if args and args[0].lower() in ("on", "off"):
        print(set_mode(where, args[0].lower()))
        return 0
    mode, reason = state(where, cfg)
    if mode == "off":
        print("autonomy: off (%s)" % reason)
    else:
        print("autonomy: on")
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
