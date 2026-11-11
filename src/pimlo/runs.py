"""Runs: one folder per game session, holding its saves and everything the bot learned.

Also the catalog of games found on disk. Knows nothing about any game: the roots are paths,
and integration folders are read as data (a folder containing `rom.sha`), never imported.
"""

from __future__ import annotations

import json
import os
import re
import time
import unicodedata
from collections.abc import Iterable
from dataclasses import dataclass
from pathlib import Path

from pimlo.config import load_settings
from pimlo.emulator import core_system, rom_extensions, rom_sha1

ROM_MAX_BYTES = 64 * 1024 * 1024  # shortcut: skips larger ROMs unhashed, upgrade if a big console is added
_ID_RE = re.compile(r"[a-z0-9][a-z0-9-]*")
# Missing file (OSError), bad UTF-8 or JSON (ValueError), missing key or wrong type.
_BAD_RUN_JSON = (OSError, ValueError, KeyError, TypeError)
_ARCHIVES = {".zip", ".7z", ".rar", ".gz", ".tar", ".tgz", ".bz2", ".xz"}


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
    When `roots` include `generated_root()`, every ROM no integration matches first gets a generated one there (`make_integrations`).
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
    if roms_dir.is_dir():
        for p in sorted(roms_dir.iterdir()):
            try:
                if p.is_file() and p.stat().st_size <= ROM_MAX_BYTES:
                    roms.setdefault(rom_sha1(p), p)
            except (OSError, ValueError):
                continue  # an unreadable file (or one too big for stable-retro) is not a ROM; it must not hide the others

    if generated_root() in roots:
        make_integrations(roms, found, generated_root())  # refusals are not shown anywhere yet

    games = [
        Game(game_id, dir_, roms.get(sha), core_system(game_id) is not None)
        for game_id, (dir_, sha) in found.items()
    ]
    return sorted(games, key=lambda g: (g.rom_path is None, g.id))


def generated_root() -> Path:
    """Where pimlo writes integrations for ROMs no integration matches: the data dir, never the repo or stable-retro."""
    return load_settings().data_dir / "integrations"


def clean_name(stem: str) -> str:
    """A game id name from a ROM file name: bracketed tags dropped, accents stripped, words joined
    ("Phantasy Star II (USA, Europe) (Rev A)" -> "PhantasyStarII"). Shown in the admin only; never reaches the model.
    Cut at 64 characters so the folder name stays within file-system limits."""
    plain = unicodedata.normalize("NFKD", re.sub(r"\([^)]*\)|\[[^\]]*\]", " ", stem)).encode("ascii", "ignore").decode()
    return "".join(w[0].upper() + w[1:] for w in re.findall(r"[A-Za-z0-9]+", plain))[:64] or "Game"


def make_integrations(roms: dict[str, Path], found: dict[str, tuple[Path, str]], out_dir: Path) -> dict[str, str]:
    """Write a data-only integration in out_dir for each ROM (sha -> path) whose sha no integration in `found`
    (id -> (folder, sha)) has; each new one is added to `found`. Holds no game knowledge: the hash and empty files.

    Returns {file name: reason} for the files it refused. Archives are never unpacked (untrusted data).
    """
    known = {sha for _, sha in found.values()}
    refused: dict[str, str] = {}
    exts = rom_extensions()
    for sha, path in roms.items():
        if sha in known or path.name.startswith("."):
            continue
        ext = path.suffix.lower()
        system = exts.get(ext)
        if system is None:
            if ext in _ARCHIVES:
                refused[path.name] = f"{ext} is an archive; pimlo does not unpack archives: extract the ROM into the ROM folder"
            else:
                refused[path.name] = (f"{ext or 'no extension'} is not an extension this emulator build has a core for"
                                      f" (.bin and other shared extensions fit several consoles); rename the file to"
                                      f" its console's extension, one of {', '.join(sorted(exts))}")
            continue
        name = clean_name(path.stem)
        game_id = f"{name}-{system}-v0"
        if game_id.lower() in {i.lower() for i in found}:  # taken by a different ROM; macOS folder names ignore case
            game_id = f"{name}{sha[:7]}-{system}-v0"
        folder = out_dir / game_id
        try:
            for file, text in (("data.json", '{"info": {}}'), ("metadata.json", "{}"), ("scenario.json", '{"reward": {}, "done": {}}')):
                _write_atomic(folder / file, text + "\n")
            _write_atomic(folder / "rom.sha", sha + "\n")  # last: a folder without rom.sha is not an integration
        except OSError as e:  # one ROM that cannot be written must not hide the other games
            refused[path.name] = f"could not write its integration: {e}"
            continue
        found[game_id] = (folder, sha)
        known.add(sha)
    return refused


def game_roots() -> list[Path]:
    """Where integration folders are looked for: pimlo's own game plug-ins first, then stable-retro's bundled data,
    then the integrations pimlo generated for unmatched ROMs (last, so an existing integration always wins)."""
    import stable_retro

    return [Path(__file__).parent / "games", Path(stable_retro.__file__).parent / "data", generated_root()]


def match_game(games: Iterable[Game], game_id: str) -> Game | None:
    """The game with this id, else the one whose id differs only in case. A generated integration's id comes from
    the ROM file name, so a run made under an integration folder that was later deleted keeps its game when the
    generated one differs only in case; run.json is never rewritten. The generator never makes two ids that differ
    only in case, so the fallback is unambiguous among generated ones."""
    games = list(games)
    return (next((g for g in games if g.id == game_id), None)
            or next((g for g in games if g.id.lower() == game_id.lower()), None))


def find_game(game_id: str, roms_dir: Path) -> Game | None:
    """The game with this id (else one whose id differs only in case, `match_game`) from the integration roots, or None."""
    return match_game(list_games(roms_dir, game_roots()), game_id)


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
