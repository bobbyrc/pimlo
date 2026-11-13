"""Prompt registry: every fixed text the models get, with per-id overrides stored on disk.

Data (the notebook, memory diffs, operator messages, screen contents) is not a prompt and lives
elsewhere. An override is a file at <data_dir>/prompts/<id>.txt and applies to every run. A bad
override is never fatal: the default is used and the problem is reported.
Validation feedback (the problems strings from parse and Notebook.apply) and data formatting such as
the notebook's own headings are generated, not prompts, and are not in the registry.
"""

import os
import re
import tempfile
from dataclasses import dataclass
from pathlib import Path

from pimlo.brief import PLAYER

PROMPTS_DIR = "prompts"


@dataclass(frozen=True)
class _Spec:
    id: str
    title: str
    description: str
    placeholders: tuple[str, ...]
    default: str


@dataclass(frozen=True)
class Prompt:
    id: str
    title: str
    description: str
    placeholders: tuple[str, ...]
    default: str
    text: str  # effective text: the override if one is in effect, else default
    overridden: bool  # True when an override file exists (see error)
    error: str | None = None  # set when that file cannot be used; then text is the default


REGISTRY: tuple[_Spec, ...] = (
    _Spec("player_brief", "Player brief", "System prompt of every slow turn: the rules and controls.",
          ("buttons", "fps", "memory", "grid_px", "tap", "max_hold", "max_wait", "settle_frames", "repeat_settle",
           "hex_digits", "hex_address", "example_button"), PLAYER),
    _Spec("turn_operator_latest", "Operator's latest instruction",
          "Shown first on turns with no new operator message, for 50 turns after the turn that delivered it.",
          ("message", "turns"),
          "Your operator's latest instruction, shown here for {turns} more turns after this one:\n{message}"),
    _Spec("turn_operator_new", "New operator message",
          "Shown first on turns that carry new operator messages.",
          ("messages",),
          'New message from your operator (the person running this stream). Read it, follow it, '
          'and answer it in "reply":\n{messages}'),
    _Spec("turn_operator_history", "Operator conversation history",
          "Earlier operator messages and the bot's replies, oldest first.",
          ("history",),
          "Earlier conversation with your operator (oldest first):\n{history}"),
    _Spec("turn_now", "Previous screen read", "Shown once, above the notebook, when the screen_now switch is on: the one-line now field of the previous reply.",
          ("now",), "Your read of the previous screen, before your last presses: {now}"),
    _Spec("turn_notebook", "Notebook section", "Heading above the bot's notebook.",
          ("notebook",), "Your notebook:\n{notebook}"),
    _Spec("turn_removed", "Recently removed", "Shown under the notebook when the show_removed switch is on: the last 5 "
          "entries that left the notebook, newest first, with how and when.",
          ("removed",), "Recently removed from your notebook (newest first; these entries are gone):\n{removed}"),
    _Spec("turn_recent", "Recent turns section", "Heading above the recent turn lines.",
          ("turns",), "Your recent turns (oldest first; they show earlier screens, not this one):\n{turns}"),
    _Spec("turn_line", "One recent turn",
          "One line per recent turn: what the bot pressed, expected and saw.",
          ("pressed", "expected", "changed", "notebook"),
          "- pressed: {pressed} | expected: {expected} | screen changed after: {changed} "
          "| notebook: {notebook}"),
    _Spec("turn_presses", "Press counts",
          "How often each button was pressed over the recent turns, and how long the goal has been held.",
          ("turns", "counts", "goal_turns"),
          "In your last {turns} turns you pressed: {counts}. Your goal has stayed the same for the last "
          "{goal_turns} of them."),
    _Spec("turn_actions", "Last actions section", "Heading above the last button presses.",
          ("actions",), "Your last actions:\n{actions}"),
    _Spec("turn_screen_changed", "Screen changed line", "Whether the screen changed since the last turn.",
          ("changed",), "Screen changed since your last turn: {changed}"),
    _Spec("turn_screen_seen", "Screen seen before",
          "Shown when this turn's screen matches one seen before: how often, how recently, and how many new screens lately.",
          ("seen", "ago", "new", "turns"),
          "This screen: you have seen it {seen} times before, last {ago} turns ago "
          "(nearly identical screens count as one). New screens in your last {turns} turns: {new}."),
    _Spec("turn_screen_new", "New screen",
          "Shown when this turn's screen has not been seen before, with how many new screens lately.",
          ("new", "turns"),
          "This screen is new: you have not seen it before. New screens in your last {turns} turns: {new}."),
    _Spec("turn_game_facts", "Game facts",
          "Facts read from the game's memory, each shown while its run setting facts_<key> is on. The harness writes "
          "every line from values the game supplies; names appear only while facts_names is on.",
          ("facts",), "Game facts (read from the game's memory):\n{facts}"),
    _Spec("turn_fact_location", "Fact: location",
          "Game-facts line for the area and position (run setting facts_location).",
          ("area", "x", "y"), "- Location: {area}, x {x}, y {y}"),
    _Spec("turn_fact_player_marker", "Fact: which figure is the player",
          "Game-facts line for the grid cell of the figure the player controls (run setting facts_player_marker).",
          ("col", "row", "facing"), "- You in the picture: the figure in grid column {col}, row {row}{facing}"),
    _Spec("turn_fact_entities", "Fact: entities",
          "Game-facts line for the entities the game lists and their stats (run setting facts_entities).",
          ("entities",), "- Entities: {entities}"),
    _Spec("turn_fact_counter", "Fact: counter",
          "One game-facts line per counter the game keeps (run setting facts_counters).",
          ("name", "value"), "- {name}: {value}"),
    _Spec("turn_fact_dwell", "Time in this area",
          "The game-facts line for how long the bot has been in the current area (since the game's area id last "
          "changed) and how many different positions it was at (run setting facts_dwell).",
          ("time", "turns", "window", "positions", "x", "y", "count"),
          "- Time in this area: {time} ({turns} turns); in the last {window} turns you were at {positions} "
          "different positions, most often x {x}, y {y} ({count} turns)"),
    _Spec("turn_motion", "View movement",
          "How far the view scrolled over the recent turns, measured from the screen in grid cells (movement_summary switch).",
          ("turns", "net", "walked"),
          "Your view moved over your last {turns}: {net}, {walked} walked."),
    _Spec("turn_motion_cut", "View movement after a complete change",
          "Replaces the view movement line when the whole screen changed at once within the recent turns.",
          ("ago", "net", "walked"),
          "The screen changed completely {ago} ago. Since then your view moved: {net}, {walked} walked."),
    _Spec("turn_motion_goal", "View movement since the goal",
          "Added to the view movement line: movement since the goal was set, when that was longer ago than the recent turns.",
          ("ago", "net", "walked"),
          "Since you set your goal {ago} ago: {net}, {walked} walked."),
    _Spec("turn_motion_since_cut", "View movement since a complete change",
          "Added to the view movement line when the whole screen last changed at once after the goal was set and before the recent turns.",
          ("ago", "net", "walked"),
          "Since the screen last changed completely {ago} ago: {net}, {walked} walked."),
    _Spec("turn_fixed_region", "Fixed region line",
          "Shown while run setting fixed_region is on and recent turns scrolled the picture: the grid cells that stayed in place, measured from the settled screens at the start of consecutive turns.",
          ("n", "where"),
          "After your last {n} turns in which the picture scrolled, the grid cells at {where} stayed in place while the rest of the picture moved."),
    _Spec("turn_affordances", "On this screen before",
          "Shown when this turn's screen has recorded press sets: what each led to here earlier in the run, "
          "and the buttons not pressed on their own here yet.",
          ("actions", "untried"),
          "On this screen before (what each set of presses you sent from here led to, this run): {actions}. "
          "Buttons not pressed on their own on this screen yet: {untried}."),
    _Spec("turn_stuck", "Stuck line", "Shown when the stuck flag is set: which condition set it ({why}, one of the four lines below).",
          ("why",), "You are flagged as stuck: {why} An entry at [1] is deleted by a single -1."),
    _Spec("turn_stuck_repeat", "Stuck reason: repeated press", "The stuck line's {why} when the same press was sent too many times in a row.",
          ("count",), "you sent the same press {count} times in a row."),
    _Spec("turn_stuck_unchanged", "Stuck reason: no progress",
          "The stuck line's {why} when too many presses in a row went by with no turn starting on a new screen and no named-byte change.",
          ("count",), "in your last {count} presses, no turn started on a screen you had not seen before and no named byte changed."),
    _Spec("turn_stuck_goal", "Stuck reason: long goal", "The stuck line's {why} when one goal topic held for too many turns.",
          ("count",), "your goal has been on one topic for {count} turns in a row (rewordings count as the same goal)."),
    _Spec("turn_stuck_generic", "Stuck reason: unknown", "The stuck line's {why} when the reason is not known.",
          (), "your recent presses repeated, reached no new screen, or stayed under one goal for many turns."),
    _Spec("turn_goal_stale", "Stale goal",
          "Shown on every turn once the bot has been stuck several times under one goal (rewordings count as the same goal): "
          "how long the goal has held and how often the bot was stuck under it.",
          ("goal", "turns", "trips"),
          'Your goal "{goal}" has been the same for {turns} turns, and you have been stuck {trips} times under it.'),
    _Spec("turn_memory", "Memory changes section",
          "Memory bytes that changed since the last turn (noise already hidden).",
          ("changes",),
          "Memory bytes that changed since your last turn (old → new; bytes that change on "
          "their own are hidden):\n{changes}"),
    _Spec("turn_reads", "Memory reads section", "Results of the memory reads the bot asked for.",
          ("reads",), "Bytes you asked to read:\n{reads}"),
    _Spec("turn_problems", "Problems section", "Problems found in the bot's last answer.",
          ("problems",), "Problems with your last answer:\n{problems}"),
    _Spec("turn_closing", "Closing request", "The last line of every slow turn: what to answer.",
          ("grid_px",),
          "Choose up to 12 button presses (or run a saved routine), update your notebook, and optionally ask to read memory next time. Vote on an entry only when this screen shows whether what you expected happened. The image is the current screen with a faint grid every {grid_px} pixels. Base your \"thought\" on this screen: what it shows now, not what your recent turns saw."),
    _Spec("turn_closing_pair", "Closing request (two images)",
          "The last line of a slow turn that carries two images (run setting before_after).",
          ("grid_px",),
          "Choose up to 12 button presses (or run a saved routine), update your notebook, and optionally ask to read memory next time. Vote on an entry only when this screen shows whether what you expected happened. There are two images, each with a faint grid every {grid_px} pixels: the first is the screen as you saw it on your previous turn, the second is the current screen. Compare them to see what your last presses did. Base your \"thought\" on the second image: what it shows now, not what your recent turns saw."),
    _Spec("turn_reflect", "Review turn request", "The last line of a review turn (run setting reflect): notebook operations only, no presses.",
          ("turns",),
          "This is a review turn: you send no presses now. Your recent turns above list your last {turns} turns: what you pressed, what you expected, and whether the screen changed afterwards. Check your notebook against them. Add what they showed that your notebook does not hold yet, edit or vote down entries they contradict, merge entries that say the same thing, and set your goal again if those turns show you are not reaching it. Write only what those turns and this screen show. Reply with \"thought\" (one short sentence) and \"notebook\"."),
)
_BY_ID = {s.id: s for s in REGISTRY}


def defaults() -> dict[str, str]:
    return {s.id: s.default for s in REGISTRY}


def fill(text: str, values: dict[str, str]) -> str:
    """Replace only the named placeholders, in one pass, so inserted values are never re-scanned."""
    if not values:
        return text
    pattern = re.compile(r"\{(" + "|".join(re.escape(v) for v in values) + r")\}")
    return pattern.sub(lambda m: values[m.group(1)], text)


def _spec(prompt_id: str) -> _Spec:
    if prompt_id not in _BY_ID:
        raise ValueError(f"unknown prompt {prompt_id!r}")
    return _BY_ID[prompt_id]


def _path(data_dir: Path, prompt_id: str) -> Path:
    return data_dir / PROMPTS_DIR / f"{prompt_id}.txt"


def _check(spec: _Spec, text: str) -> None:
    if not text.strip():
        raise ValueError("prompt text is empty")
    missing = [f"{{{p}}}" for p in spec.placeholders if f"{{{p}}}" not in text]
    if missing:
        raise ValueError("missing placeholders: " + ", ".join(missing))


def _load(data_dir: Path, spec: _Spec) -> tuple[str, bool]:
    """(text, overridden). Raises ValueError for an override that exists but cannot be used."""
    try:
        raw = _path(data_dir, spec.id).read_bytes()
    except FileNotFoundError:
        return spec.default, False
    except OSError as e:
        raise ValueError(f"override file unreadable: {e}") from e
    try:
        text = raw.decode("utf-8")
    except UnicodeDecodeError as e:
        raise ValueError(f"override file unreadable: {e}") from e
    _check(spec, text)
    return text, True


def get_text(data_dir: Path, prompt_id: str) -> str:
    return _load(data_dir, _spec(prompt_id))[0]


def set_prompt(data_dir: Path, prompt_id: str, text: str) -> None:
    spec = _spec(prompt_id)
    _check(spec, text)
    path = _path(data_dir, prompt_id)
    path.parent.mkdir(parents=True, exist_ok=True)
    data = text.encode("utf-8")  # before mkstemp, so a bad encode leaves no temp file behind
    fd, tmp = tempfile.mkstemp(dir=path.parent, prefix=path.name + ".", suffix=".tmp")
    try:
        with os.fdopen(fd, "wb") as f:
            f.write(data)
        os.replace(tmp, path)
    except BaseException:
        Path(tmp).unlink(missing_ok=True)
        raise


def reset_prompt(data_dir: Path, prompt_id: str) -> None:
    _spec(prompt_id)
    _path(data_dir, prompt_id).unlink(missing_ok=True)


def list_prompts(data_dir: Path) -> list[Prompt]:
    out = []
    for s in REGISTRY:
        error = None
        try:
            text, overridden = _load(data_dir, s)
        except ValueError as e:
            text, overridden, error = s.default, True, str(e)
        out.append(Prompt(s.id, s.title, s.description, s.placeholders, s.default, text, overridden, error))
    return out


def effective_texts(data_dir: Path | None) -> tuple[dict[str, str], list[str]]:
    if data_dir is None:
        return defaults(), []
    texts, problems = {}, []
    for s in REGISTRY:
        try:
            texts[s.id] = _load(data_dir, s)[0]
        except ValueError as e:
            texts[s.id] = s.default
            problems.append(f"prompt override {s.id!r} not used ({e}); used the default text")
    return texts, problems
