"""Run the trials of a search for the mods behind a problem, and keep a journal of them.

Each trial loads a list of mods with :func:`load_separately`. Its outcome is added at once to
``find-mod.jsonl``, so that an interrupted search goes on where it stopped.
"""

from __future__ import annotations

import hashlib
import json
import math
import os
import statistics
from collections.abc import Callable, Iterable, Mapping
from dataclasses import dataclass
from pathlib import Path

from .error_groups import signature, split_entries
from .game_queue import DEFAULT_WAIT
from .mod_search import Outcome, SearchResult, Trial
from .separate_load import ModInfo, load_separately

JOURNAL_NAME = "find-mod.jsonl"
_FORMAT = 1


@dataclass(frozen=True)
class TrialResult:
    """Outcome of a trial, with what led to it. ``folder`` holds the logs of the launch."""

    outcome: Outcome
    reason: str
    exit_code: int | None = None
    duration: float | None = None
    folder: str | None = None
    resumed: bool = False


def judge(load, error: str | None = None) -> tuple[Outcome, str]:
    """Tell whether a load shows the problem: a crash, or ``error`` when it is given.

    ``unknown`` means that this load proves nothing, in one direction or the other.
    """
    if not load.log_written:
        return "unknown", "the game wrote no debug.log in the separate user folder"
    crashed = load.exit_code != 0 or not load.history_done
    if error is not None:
        wanted = signature(error).casefold()
        if any(wanted in signature(entry).casefold() for entry in split_entries(load.errors)):
            return "bad", "the error is there"
        if crashed:
            return "unknown", f"the game stopped before the end (exit code {load.exit_code})"
    elif crashed:
        return "bad", f"the game stopped before the end (exit code {load.exit_code})"
    if load.missing_mods:
        return "unknown", f"the game did not load {', '.join(load.missing_mods)}"
    return "good", "no problem"


def mod_fingerprint(player_dir: Path, mod: ModInfo, skip: Path | None = None) -> str:
    """Short code that changes when a file of the mod is added, removed, or modified.

    ``skip`` is a folder left out, such as the output of the search when a modder runs it
    from inside the folder of their mod: its logs would otherwise change the code.
    """
    digest = hashlib.sha256((Path(player_dir) / mod.descriptor).read_bytes())
    skipped = os.path.normcase(os.path.abspath(skip)) if skip is not None else None
    for root, folders, files in os.walk(mod.folder):
        folders[:] = sorted(
            name
            for name in folders
            if os.path.normcase(os.path.abspath(os.path.join(root, name))) != skipped
        )
        for name in sorted(files):
            path = os.path.join(root, name)
            try:
                st = os.stat(path)
            except OSError:
                continue
            relative = os.path.relpath(path, mod.folder)
            digest.update(f"{relative}|{st.st_size}|{st.st_mtime_ns}\n".encode("utf-8", "replace"))
    return digest.hexdigest()[:16]


def dependencies(mods: Iterable[ModInfo]) -> tuple[dict[str, list[str]], list[str]]:
    """Mods needed by each mod, from the names in ``dependencies={}``, and warnings."""
    mods = list(mods)
    by_name: dict[str, list[str]] = {}
    for mod in mods:
        by_name.setdefault(mod.name, []).append(mod.descriptor)
    needs: dict[str, list[str]] = {}
    warnings = []
    for mod in mods:
        for name in mod.dependencies:
            if name in by_name:
                needs.setdefault(mod.descriptor, []).extend(by_name[name])
            else:
                warnings.append(f"{mod.name} asks for {name!r}, which is not in the mod list")
    return needs, warnings


class Journal:
    """Trials of one search, one JSON object per line, after a line that describes it."""

    def __init__(self, folder: Path, search: Mapping[str, object]):
        self.path = Path(folder) / JOURNAL_NAME
        self.search = {"type": "search", "format": _FORMAT, **search}
        self.trials: list[dict] = []
        self.moved_to: Path | None = None  # an earlier search that could not go on

    def open(self) -> None:
        """Go on with the unfinished search of the folder, or start a new journal.

        An earlier journal that is finished, or that describes another search, is renamed.
        """
        if self.path.exists():
            records = self._read()
            finished = any(record.get("type") == "result" for record in records)
            if records and records[0] == self.search and not finished:
                self.trials = [record for record in records if record.get("type") == "trial"]
                return
            number = 1
            while (moved := self.path.with_name(f"find-mod.{number}.jsonl")).exists():
                number += 1
            self.path.rename(moved)
            self.moved_to = moved
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self._append(self.search)

    def find(self, trial: Trial, timeout: float) -> dict | None:
        """Trial already done with the same mods. A trial that proved nothing is only used
        again if the time limit is the same."""
        for record in self.trials:
            if (
                record.get("mods") == list(trial.mods)
                and (record.get("purpose") == "confirm") == (trial.purpose == "confirm")
                and record.get("outcome") in ("bad", "good", "unknown")
                and (record["outcome"] != "unknown" or record.get("timeout") == timeout)
            ):
                return record
        return None

    def add_trial(self, record: dict) -> None:
        record = {"type": "trial", **record}
        self.trials.append(record)
        self._append(record)

    def finish(self, result: SearchResult) -> None:
        self._append({"type": "result", "status": result.status, "mods": list(result.mods)})

    def _read(self) -> list[dict]:
        """Records of the file. A line cut by an interruption is dropped, also on disk."""
        content = self.path.read_bytes()
        whole = content[: content.rfind(b"\n") + 1]
        if whole != content:
            with open(self.path, "r+b") as f:
                f.truncate(len(whole))
        records = []
        for line in whole.splitlines():
            try:
                record = json.loads(line)
            except ValueError:
                continue
            if isinstance(record, dict):
                records.append(record)
        return records

    def _append(self, record: Mapping[str, object]) -> None:
        with open(self.path, "ab") as f:
            f.write(json.dumps(record, ensure_ascii=False).encode("utf-8") + b"\n")
            f.flush()
            os.fsync(f.fileno())


class Trials:
    """Answers the trials of ``find_smallest_group`` by launching the game."""

    def __init__(
        self,
        output: Path,
        journal: Journal,
        *,
        player_dir: Path,
        mods: Iterable[ModInfo],
        disabled_dlcs: Iterable[str],
        next_folder: Callable[[Path], Path],
        timeout: float,
        wait: float = DEFAULT_WAIT,
        error: str | None = None,
        on_start: Callable[[Trial, int, float | None], None] | None = None,
        on_end: Callable[[Trial, TrialResult], None] | None = None,
    ):
        self.output = Path(output)
        self.journal = journal
        self.player_dir = player_dir
        self.mods = {mod.descriptor: mod for mod in mods}
        self.disabled_dlcs = tuple(disabled_dlcs)
        self.next_folder = next_folder
        self.timeout = timeout
        self.wait = wait
        self.error = error
        self.on_start = on_start
        self.on_end = on_end
        self.results: list[tuple[Trial, TrialResult]] = []

    def __call__(self, trial: Trial) -> Outcome:
        done = self.journal.find(trial, self.timeout)
        if done is not None:
            keys = ("outcome", "reason", "exit_code", "duration", "folder")
            result = TrialResult(**{key: done.get(key) for key in keys}, resumed=True)
        else:
            if self.on_start is not None:
                self.on_start(trial, len(self.results) + 1, self._typical_duration())
            result = self._launch(trial)
            self.journal.add_trial(
                {
                    "purpose": trial.purpose,
                    "mods": list(trial.mods),
                    "outcome": result.outcome,
                    "reason": result.reason,
                    "exit_code": result.exit_code,
                    "duration": result.duration,
                    "timeout": self.timeout,
                    "folder": result.folder,
                }
            )
        self.results.append((trial, result))
        if self.on_end is not None:
            self.on_end(trial, result)
        return result.outcome

    def _launch(self, trial: Trial) -> TrialResult:
        from .load_check import LoadTimeout

        run_dir = self.next_folder(self.output)
        try:
            load = load_separately(
                run_dir,
                player_dir=self.player_dir,
                mods=[self.mods[name] for name in trial.mods],
                disabled_dlcs=self.disabled_dlcs,
                timeout=self.timeout,
                wait=self.wait,
            )
        except LoadTimeout:
            reason = f"still loading after {self.timeout:.0f} s"
            return TrialResult("unknown", reason, None, self.timeout, run_dir.name)
        outcome, reason = judge(load, self.error)
        return TrialResult(
            outcome, reason, load.exit_code, round(load.duration, 1), run_dir.name
        )

    def _typical_duration(self) -> float | None:
        durations = [r.duration for _, r in self.results if r.duration is not None]
        return statistics.median(durations) if durations else None


def fewest_launches_left(trial: Trial) -> int:
    """Launches still needed when each one halves the mods in question, this one included."""
    if trial.purpose in ("confirm", "others"):
        return 1
    halvings = math.ceil(math.log2(max(trial.suspects, 1)))
    return halvings + {"all": 3, "none": 2, "search": 1}[trial.purpose]


def describe_result(
    result: SearchResult,
    *,
    names: Mapping[str, str],
    problem: str,
    keep: Iterable[str] = (),
    results: Iterable[tuple[Trial, TrialResult]] = (),
) -> list[str]:
    """Plain sentences for the end of a search. They never say that a mod is faulty."""
    results, keep = list(results), set(keep)
    last = {trial.purpose: answer for trial, answer in results}

    def why(purpose: str) -> str:
        answer = last.get(purpose)
        if answer is None:
            return ""
        return f": {answer.reason}" + (f" (logs in {answer.folder})" if answer.folder else "")

    base = "with only the mods given to --always-load" if keep else "without any mod"
    if result.status == "not-reproduced":
        return [f"No problem with the full list: {problem} did not happen. Nothing to look for."]
    if result.status == "without-mods":
        return [f"The problem also happens {base}: it does not come from the other mods."]
    if result.status == "unclear":
        which = "with the full list" if result.stopped_by == "all" else base
        return [f"The search cannot start, no clear answer {which}{why(result.stopped_by or '')}."]

    count = len(result.mods)
    which = "this mod" if count == 1 else f"these {count} mods"
    lines = []
    if result.status == "not-confirmed":
        again = last.get("confirm")
        seen = "no clear answer" if again and again.outcome == "unknown" else "not"
        lines += [
            f"No sure answer. The problem happened once with {which}, but {seen} when tried "
            f"again{why('confirm')}.",
            "It may not happen at every launch. Do not draw a conclusion about these mods.",
        ]
    elif count == 1:
        lines.append("The problem happens with this mod alone (seen twice):")
    else:
        lines.append(f"The problem happens with {which} loaded together (seen twice):")
    lines += [
        f"  - {names.get(mod, mod)} ({mod})" + (" [--always-load]" if mod in keep else "")
        for mod in result.mods
    ]
    if not result.smallest:
        lines.append("Some launches gave no answer: a smaller group may be enough.")
    if result.status == "not-confirmed":
        return lines

    if result.others == "good":
        lines.append("It does not happen with the rest of the list.")
    elif result.others == "bad":
        lines.append(
            "It also happens with the rest of the list: at least one other cause is left. To look "
            "for it, run the command again with --without for each mod found."
        )
    elif result.others == "unknown":
        lines.append(f"With the rest of the list, no clear answer{why('others')}.")
    codes = [last[key].exit_code for key in ("all", "confirm") if key in last]
    if len(set(codes)) > 1:
        lines.append(
            f"The game did not stop with the same exit code ({codes[0]} with the full list, "
            f"{codes[1]} with this group): these may be two different problems."
        )
    lines += [
        "",
        "This shows where the problem appears, not whose fault it is: an outdated version, the "
        "load order, or a missing mod can also be the cause. Before writing to an author, update "
        "the mod and the game, and try once more with this group only.",
    ]
    return lines
