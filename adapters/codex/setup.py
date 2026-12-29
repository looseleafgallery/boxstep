"""Preview or add Boxstep commands to the current user's Codex hooks file."""
import argparse
import json
import os
from pathlib import Path
import tempfile


def unique(pairs):
    if len(pairs) != len(dict(pairs)):
        raise ValueError("duplicate field")
    return dict(pairs)


def merged(path, original):
    data = json.loads(original, object_pairs_hook=unique) if original is not None else {}
    hooks = data.setdefault("hooks", {})
    template = json.loads(Path(__file__).with_name("hooks.json").read_text(encoding="utf-8"))
    added = []
    for event, groups in template["hooks"].items():
        current = hooks.setdefault(event, [])
        matches = [(group, hook) for group in current for hook in group["hooks"]
                   if hook.get("command") == "boxstep hook codex"]
        if matches:
            group, hook = matches[0]
            if (len(matches) != 1 or group.get("matcher") or hook.get("async")
                    or not hook.get("enabled", True) or hook.get("type") != "command"):
                raise ValueError("review the existing " + event + " handler in " + str(path))
            continue
        current.extend(groups)
        added.append(event)
    return data, added


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--apply", action="store_true", help="write the additions")
    args = parser.parse_args()
    path = Path(os.environ.get("CODEX_HOME") or Path.home() / ".codex") / "hooks.json"
    if path.is_symlink():
        parser.error("merge the example into the source of the hooks.json symlink instead")
    try:
        before = path.read_bytes() if path.exists() else None
        data, added = merged(path, before)
    except (AttributeError, KeyError, TypeError, ValueError, OSError) as error:
        parser.error("cannot merge hooks.json: " + str(error))
    if not added:
        print("Boxstep hooks already present in", path)
        return
    print("Add 'boxstep hook codex' in", path, "for", ", ".join(added))
    if not args.apply:
        print("Run again with --apply to write these additions.")
        return
    path.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
    with tempfile.NamedTemporaryFile(dir=path.parent, mode="w", delete=False, encoding="utf-8") as tmp:
        json.dump(data, tmp, indent=2)
        tmp.write("\n")
    try:
        if path.is_symlink() or (path.read_bytes() if path.exists() else None) != before:
            parser.error("hooks.json changed during setup, retry")
        os.replace(tmp.name, path)
    finally:
        Path(tmp.name).unlink(missing_ok=True)
    print("Use /hooks in Codex to review and trust the new commands.")


if __name__ == "__main__":
    main()
