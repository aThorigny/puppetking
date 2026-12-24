"""A small program that answers like ck3-tiger, written for the tests.

Its remarks are made up here: nothing comes from ck3-tiger itself, which is under the GPL.
What it says and does is read from ``plan.json``, next to it.
"""

from __future__ import annotations

import json
import sys
import time
from pathlib import Path



def remark(key: str = "made-up", severity: str = "error", **changes) -> dict:
    """A made-up remark, with the fields of a real one."""
    place = {
        "path": "events/a.txt",
        "from": "MOD",
        "stage": 2,
        "fullpath": "C:\\Users\\Jane Doe\\mod\\events\\a.txt",
        "linenr": 3,
        "column": 1,
        "length": 4,
        "line": "  word = é",
        "tag": None,
    }
    place |= changes.pop("place", {})
    values = {
        "severity": severity,
        "confidence": "strong",
        "key": key,
        "message": f"made-up message about {key}",
        "info": "",
        "wiki": None,
        "locations": [place],
    }
    return values | changes


class FakeTiger:
    """The installed fake program: what it answers, and how it was called."""

    def __init__(self, folder: Path) -> None:
        folder.mkdir(parents=True, exist_ok=True)
        self.program = folder / "ck3-tiger"
        self.program.write_text(Path(__file__).read_text(encoding="utf-8"), encoding="utf-8")
        self.program.chmod(0o755)
        self.plan: dict = {"version": "1.21.0", "remarks": {}}
        self.save()

    def save(self) -> None:
        text = json.dumps(self.plan)
        (self.program.parent / "plan.json").write_text(text, encoding="utf-8")

    def answers(self, **plan) -> None:
        """Change the plan: ``remarks`` by mod file name, ``raw``, ``exit``, ``sleep``..."""
        self.plan |= plan
        self.save()

    @property
    def checks(self) -> list[dict]:
        """The calls that checked a mod, in order."""
        log = self.program.parent / "calls.jsonl"
        if not log.exists():
            return []
        return [json.loads(line) for line in log.read_text(encoding="utf-8").splitlines()]


def _main() -> int:
    here = Path(__file__).resolve().parent
    plan = json.loads((here / "plan.json").read_text(encoding="utf-8"))
    args = sys.argv[1:]
    if args == ["--version"]:
        print(f"ck3-tiger {plan['version']}" if plan["version"] else "no idea")
        return 0
    suppress = args[args.index("--suppress") + 1] if "--suppress" in args else None
    content = Path(suppress).read_bytes() if suppress else None
    call = {
        "args": args,
        "suppress": suppress,
        "content": content.decode("utf-8") if content is not None else None,
    }
    with (here / "calls.jsonl").open("a", encoding="utf-8") as log:
        log.write(json.dumps(call) + "\n")
    sys.stderr.buffer.write(plan.get("stderr", "Made-up note, é\n").encode("utf-8"))
    sys.stderr.flush()
    time.sleep(plan.get("sleep", 0))
    if "raw" in plan:
        sys.stdout.buffer.write(plan["raw"].encode("latin-1"))
        return plan.get("exit", 0)
    if plan.get("exit"):
        return plan["exit"]

    def mark(item: dict) -> list:
        places = [[place[name] for name in ("path", "line", "tag")] for place in item["locations"]]
        return [item["key"], item["message"], places]

    known = [mark(item) for item in json.loads(content)] if content else []
    found = plan["remarks"].get(Path(args[-1]).name, [])
    left = [item for item in found if mark(item) not in known]
    sys.stdout.buffer.write(json.dumps(left, ensure_ascii=False).encode("utf-8"))
    return 0


if __name__ == "__main__":
    raise SystemExit(_main())
