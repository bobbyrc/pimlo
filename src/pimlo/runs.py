"""Runs: one folder per game session, holding its saves and everything the bot learned.

Also the catalog of games found on disk. Knows nothing about any game: the roots are paths,
and integration folders are read as data (a folder containing `rom.sha`), never imported.
"""

from __future__ import annotations

import json
import os
import re
import time
from dataclasses import dataclass
from pathlib import Path

from pimlo.emulator import core_system, rom_sha1

ROM_MAX_BYTES = 64 * 1024 * 1024  # shortcut: skips larger ROMs unhashed, upgrade if a big console is added
_ID_RE = re.compile(r"[a-z0-9][a-z0-9-]*")
# Missing file (OSError), bad UTF-8 or JSON (ValueError), missing key or wrong type.
_BAD_RUN_JSON = (OSError, ValueError, KeyError, TypeError)


@dataclass(frozen=True)
class Game:
    id: str  # integration folder name, e.g. "Name-System"
    integration_dir: Path  # folder containing rom.sha
    rom_path: Path | None  # matching ROM in roms_dir, None if absent
    supported: bool  # this stable-retro build has an emulator core for the game's system


@dataclass(frozen=True)
class Run:
    id: str
    name: str
    game: str
    created: float
    dir: Path


def list_games(roms_dir: Path, roots: list[Path]) -> list[Game]:
    """Games from integration folders under `roots`; the first root wins a duplicate id.

    Playable (a ROM in roms_dir matches the SHA-1) sorts first, then by id.
    """
    found: dict[str, tuple[Path, str]] = {}
    for root in roots:
        for sha_file in root.rglob("rom.sha"):
            game_id = sha_file.parent.name
            if game_id in found:
                continue
            try:
                tokens = sha_file.read_text().split()
            except (OSError, UnicodeDecodeError):
                continue
            if tokens:
                found[game_id] = (sha_file.parent, tokens[0].lower())

    roms: dict[str, Path] = {}  # sha -> first ROM with that hash
    if found and roms_dir.is_dir():
        for p in sorted(roms_dir.iterdir()):
            try:
                if p.is_file() and p.stat().st_size <= ROM_MAX_BYTES:
                    roms.setdefault(rom_sha1(p), p)
            except (OSError, ValueError):
                continue  # an unreadable file (or one too big for stable-retro) is not a ROM; it must not hide the others

    games = [
        Game(game_id, dir_, roms.get(sha), core_system(game_id) is not None)
        for game_id, (dir_, sha) in found.items()
    ]
    return sorted(games, key=lambda g: (g.rom_path is None, g.id))


def game_roots() -> list[Path]:
    """Where integration folders are looked for: pimlo's own game plug-ins first, then stable-retro's bundled data."""
    import stable_retro

    return [Path(__file__).parent / "games", Path(stable_retro.__file__).parent / "data"]


def find_game(game_id: str, roms_dir: Path) -> Game | None:
    """The game with this id from the integration roots, or None when no integration folder has that name."""
    return next((g for g in list_games(roms_dir, game_roots()) if g.id == game_id), None)


def _check_name(name: str) -> None:
    if not (1 <= len(name) <= 60 and name.isprintable()):
        raise ValueError("run name must be 1-60 printable characters")


def _write_atomic(path: Path, text: str) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_name(path.name + ".tmp")
    tmp.write_text(text)
    os.replace(tmp, path)


def _write_run_json(folder: Path, run: Run) -> None:
    data = {"id": run.id, "name": run.name, "game": run.game, "created": run.created}
    _write_atomic(folder / "run.json", json.dumps(data))


class RunStore:
    """Runs live in data_dir/runs/<id>/; the current run id is in data_dir/runs/current.

    Archived runs move to data_dir/runs/.archive/<id>/ and keep their ids.
    """

    def __init__(self, data_dir: Path) -> None:
        self.runs_dir = data_dir / "runs"
        self._pointer = self.runs_dir / "current"
        self._archive = self.runs_dir / ".archive"

    def _read(self, folder: Path) -> Run:
        data = json.loads((folder / "run.json").read_text())
        return Run(data["id"], data["name"], data["game"], float(data["created"]), folder)

    def list(self) -> list[Run]:
        if not self.runs_dir.is_dir():
            return []
        runs = []
        for d in self.runs_dir.iterdir():
            if not (d.is_dir() and _ID_RE.fullmatch(d.name)):
                continue
            try:
                runs.append(self._read(d))
            except _BAD_RUN_JSON:
                continue  # one bad folder must not break the admin Runs panel
        return sorted(runs, key=lambda r: (r.created, r.id))

    def get(self, run_id: str) -> Run:
        if not _ID_RE.fullmatch(run_id):
            raise KeyError(run_id)
        try:
            return self._read(self.runs_dir / run_id)
        except _BAD_RUN_JSON:
            raise KeyError(run_id) from None

    def create(self, game: str, name: str) -> Run:
        _check_name(name)
        run_id = self._new_id(name)
        run = Run(run_id, name, game, time.time(), self.runs_dir / run_id)
        run.dir.mkdir(parents=True)
        _write_run_json(run.dir, run)
        return run

    def current(self) -> Run | None:
        try:
            run_id = self._pointer.read_text().strip()
        except FileNotFoundError:
            return None
        try:
            return self.get(run_id)
        except KeyError:
            return None

    def set_current(self, run_id: str) -> None:
        _write_atomic(self._pointer, self.get(run_id).id)

    def rename(self, run_id: str, name: str) -> Run:
        run = self.get(run_id)
        _check_name(name)
        renamed = Run(run.id, name, run.game, run.created, run.dir)
        _write_run_json(run.dir, renamed)
        return renamed

    def archive(self, run_id: str) -> None:
        run = self.get(run_id)
        current = self.current()
        if current is not None and current.id == run.id:
            raise ValueError("cannot archive the current run")
        self._archive.mkdir(parents=True, exist_ok=True)
        os.rename(run.dir, self._archive / run.id)

    def migrate_legacy(self, legacy_dir: Path, game: str) -> Run | None:
        """Adopt a pre-runs save folder as the first run. No-op once runs exist."""
        if not legacy_dir.exists() or self.list():
            return None
        run_id = self._new_id("First run")
        run = Run(run_id, "First run", game, time.time(), self.runs_dir / run_id)
        _write_run_json(legacy_dir, run)  # written before the move, so a crash leaves no bare folder
        self.runs_dir.mkdir(parents=True, exist_ok=True)
        os.rename(legacy_dir, run.dir)
        self.set_current(run_id)
        return run

    def _new_id(self, name: str) -> str:
        slug = re.sub(r"[^a-z0-9]+", "-", name.lower()).strip("-") or "run"
        base = f"{slug[:24]}-{time.strftime('%Y%m%d-%H%M%S')}"
        candidate, n = base, 2
        while (self.runs_dir / candidate).exists() or (self._archive / candidate).exists():
            candidate = f"{base}-{n}"  # same name in the same second; archived ids are never reused
            n += 1
        return candidate
