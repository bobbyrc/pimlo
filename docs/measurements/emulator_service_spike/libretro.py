"""ctypes frontend for a libretro core. Runs inside the worker process only."""
import ctypes
import struct
from ctypes import (CFUNCTYPE, POINTER, byref, c_bool, c_char_p, c_double, c_float, c_int,
                    c_int16, c_size_t, c_uint, c_uint64, c_void_p, cast, pointer)
from pathlib import Path

import numpy as np


class retro_system_info(ctypes.Structure):
    _fields_ = [("library_name", c_char_p), ("library_version", c_char_p),
                ("valid_extensions", c_char_p), ("need_fullpath", c_bool),
                ("block_extract", c_bool)]


class retro_game_info(ctypes.Structure):
    _fields_ = [("path", c_char_p), ("data", c_void_p), ("size", c_size_t), ("meta", c_char_p)]


class retro_game_geometry(ctypes.Structure):
    _fields_ = [("base_width", c_uint), ("base_height", c_uint), ("max_width", c_uint),
                ("max_height", c_uint), ("aspect_ratio", c_float)]


class retro_system_timing(ctypes.Structure):
    _fields_ = [("fps", c_double), ("sample_rate", c_double)]


class retro_system_av_info(ctypes.Structure):
    _fields_ = [("geometry", retro_game_geometry), ("timing", retro_system_timing)]


class retro_variable(ctypes.Structure):
    _fields_ = [("key", c_char_p), ("value", c_char_p)]


class retro_input_descriptor(ctypes.Structure):
    _fields_ = [("port", c_uint), ("device", c_uint), ("index", c_uint), ("id", c_uint),
                ("description", c_char_p)]


class retro_memory_descriptor(ctypes.Structure):
    _fields_ = [("flags", c_uint64), ("ptr", c_void_p), ("offset", c_size_t),
                ("start", c_size_t), ("select", c_size_t), ("disconnect", c_size_t),
                ("len", c_size_t), ("addrspace", c_char_p)]


class retro_memory_map(ctypes.Structure):
    _fields_ = [("descriptors", POINTER(retro_memory_descriptor)), ("num_descriptors", c_uint)]


ENV = CFUNCTYPE(c_bool, c_uint, c_void_p)
VIDEO = CFUNCTYPE(None, c_void_p, c_uint, c_uint, c_size_t)
AUDIO = CFUNCTYPE(None, c_int16, c_int16)
AUDIO_BATCH = CFUNCTYPE(c_size_t, POINTER(c_int16), c_size_t)
POLL = CFUNCTYPE(None)
STATE = CFUNCTYPE(c_int16, c_uint, c_uint, c_uint, c_uint)

BUTTONS = ["B", "Y", "SELECT", "START", "UP", "DOWN", "LEFT", "RIGHT",
           "A", "X", "L", "R", "L2", "R2", "L3", "R3"]
RETRO_DEVICE_JOYPAD = 1
JOYPAD_MASK_ID = 256
REGIONS = {"save_ram": 0, "rtc": 1, "system_ram": 2, "video_ram": 3}
AUDIO_CAP = 8 << 20  # shortcut: keeps at most 8 MiB of unread sound (oldest dropped); a real service would size this from the sample rate

_SIGS = {
    "retro_api_version": (None, c_uint),
    "retro_init": (None, None),
    "retro_deinit": (None, None),
    "retro_get_system_info": ([POINTER(retro_system_info)], None),
    "retro_get_system_av_info": ([POINTER(retro_system_av_info)], None),
    "retro_set_environment": ([ENV], None),
    "retro_set_video_refresh": ([VIDEO], None),
    "retro_set_audio_sample": ([AUDIO], None),
    "retro_set_audio_sample_batch": ([AUDIO_BATCH], None),
    "retro_set_input_poll": ([POLL], None),
    "retro_set_input_state": ([STATE], None),
    "retro_set_controller_port_device": ([c_uint, c_uint], None),
    "retro_load_game": ([POINTER(retro_game_info)], c_bool),
    "retro_unload_game": (None, None),
    "retro_run": (None, None),
    "retro_reset": (None, None),
    "retro_serialize_size": (None, c_size_t),
    "retro_serialize": ([c_void_p, c_size_t], c_bool),
    "retro_unserialize": ([c_void_p, c_size_t], c_bool),
    "retro_get_memory_data": ([c_uint], c_void_p),
    "retro_get_memory_size": ([c_uint], c_size_t),
}


class Core:
    def __init__(self, path: str, options: dict[str, str] | None = None, system_dir: str = "."):
        # Set before the core runs: it calls back into us during retro_init.
        self.frame_no = 0
        self.video_frames = 0
        self.pixel_format = 0
        self.descriptors = []
        self.memory_map = []
        self.options = {}
        self.overrides = options or {}
        self.unhandled_env = set()
        self._held = 0
        self._audio = bytearray()
        self._raw = None
        self.info = None
        self.av = None
        self._sysdir = system_dir.encode()
        self._optval = {}
        self._rom_bytes = None
        self._rom_buf = None
        self._rom_path = None
        self._game_info = None

        self.lib = ctypes.CDLL(path)
        for name, (argtypes, restype) in _SIGS.items():
            fn = getattr(self.lib, name)
            fn.restype = restype
            if argtypes is not None:
                fn.argtypes = argtypes

        # Keep every callback object referenced on self, or the core calls freed code.
        self._env_cb = ENV(self._env)
        self._video_cb = VIDEO(self._video)
        self._audio_cb = AUDIO(self._audio_one)
        self._audio_batch_cb = AUDIO_BATCH(self._audio_batch)
        self._poll_cb = POLL(lambda: None)
        self._state_cb = STATE(self._state)

        # Order matters: environment must be set before init.
        self.lib.retro_set_environment(self._env_cb)
        self.lib.retro_set_video_refresh(self._video_cb)
        self.lib.retro_set_audio_sample(self._audio_cb)
        self.lib.retro_set_audio_sample_batch(self._audio_batch_cb)
        self.lib.retro_set_input_poll(self._poll_cb)
        self.lib.retro_set_input_state(self._state_cb)
        self.lib.retro_init()

        si = retro_system_info()
        self.lib.retro_get_system_info(pointer(si))
        self.info = {
            "library_name": (si.library_name or b"").decode("utf-8", errors="replace"),
            "library_version": (si.library_version or b"").decode("utf-8", errors="replace"),
            "valid_extensions": (si.valid_extensions or b"").decode("utf-8", errors="replace"),
            "need_fullpath": bool(si.need_fullpath),
        }

    # ---- environment, video, audio, input callbacks (must never raise) ----

    def _env(self, cmd, data):
        try:
            c = cmd & 0xFFFF  # strip EXPERIMENTAL and PRIVATE bits
            if c == 3:  # GET_CAN_DUPE
                cast(data, POINTER(c_bool))[0] = True
                return True
            if c in (9, 31):  # GET_SYSTEM_DIRECTORY, GET_SAVE_DIRECTORY
                cast(data, POINTER(c_char_p))[0] = self._sysdir
                return True
            if c == 10:  # SET_PIXEL_FORMAT
                fmt = cast(data, POINTER(c_int))[0]
                if fmt in (0, 1, 2):
                    self.pixel_format = fmt
                    return True
                return False
            if c == 11:  # SET_INPUT_DESCRIPTORS
                arr = cast(data, POINTER(retro_input_descriptor))
                i = 0
                while arr[i].description is not None:
                    d = arr[i]
                    name = BUTTONS[d.id] if d.device == 1 and d.id < 16 else str(d.id)
                    self.descriptors.append({
                        "port": d.port, "device": d.device, "index": d.index, "id": d.id,
                        "name": name,
                        "description": d.description.decode("utf-8", errors="replace"),
                    })
                    i += 1
                return True
            if c == 15:  # GET_VARIABLE
                v = cast(data, POINTER(retro_variable))[0]
                key = v.key.decode("utf-8", errors="replace")
                if key in self.options:
                    self._optval[key] = self.options[key]["value"].encode()
                    v.value = self._optval[key]
                    return True
                return False
            if c == 16:  # SET_VARIABLES
                arr = cast(data, POINTER(retro_variable))
                i = 0
                while arr[i].key is not None:
                    key = arr[i].key.decode("utf-8", errors="replace")
                    spec = (arr[i].value or b"").decode("utf-8", errors="replace")
                    desc, _, rest = spec.partition("; ")
                    values = rest.split("|")
                    cur = self.overrides.get(key)
                    value = cur if cur in values else values[0]
                    self.options[key] = {"desc": desc, "values": values, "value": value}
                    i += 1
                return True
            if c == 17:  # GET_VARIABLE_UPDATE
                cast(data, POINTER(c_bool))[0] = False
                return True
            if c == 36:  # SET_MEMORY_MAPS
                m = cast(data, POINTER(retro_memory_map))[0]
                self.memory_map = []
                for i in range(m.num_descriptors):
                    d = m.descriptors[i]
                    self.memory_map.append({
                        "start": d.start, "len": d.len, "offset": d.offset, "flags": d.flags,
                        "select": d.select,
                        "addrspace": (d.addrspace or b"").decode("utf-8", errors="replace"),
                        "ptr": d.ptr or 0,
                    })
                return True
            if c == 51:  # GET_INPUT_BITMASKS
                return True
            if c == 52:  # GET_CORE_OPTIONS_VERSION: 0 makes the core use SET_VARIABLES
                if data:
                    cast(data, POINTER(c_uint))[0] = 0
                return True
            self.unhandled_env.add(c)
            return False
        except Exception:
            return False

    def _video(self, data, width, height, pitch):
        if not data:  # duplicate frame: keep the last one
            return
        self._raw = (ctypes.string_at(data, pitch * height), width, height, pitch,
                     self.pixel_format)
        self.video_frames += 1

    def _audio_batch(self, data, frames):
        self._audio += ctypes.string_at(data, frames * 4)
        if len(self._audio) > AUDIO_CAP:
            drop = len(self._audio) - AUDIO_CAP
            drop += (-drop) % 4
            del self._audio[:drop]
        return frames

    def _audio_one(self, l, r):
        self._audio += struct.pack("<hh", l, r)
        if len(self._audio) > AUDIO_CAP:
            drop = len(self._audio) - AUDIO_CAP
            drop += (-drop) % 4
            del self._audio[:drop]

    def _state(self, port, device, index, id):
        if port != 0 or device != RETRO_DEVICE_JOYPAD:
            return 0
        if id == JOYPAD_MASK_ID:
            return self._held
        return (self._held >> id) & 1

    # ---- public methods ----

    def load_game(self, rom_path: str, save_ram: bytes | None = None) -> dict:
        info = retro_game_info()
        self._rom_path = rom_path.encode()
        info.path = self._rom_path
        if self.info["need_fullpath"]:
            info.data = None
            info.size = 0
        else:
            self._rom_bytes = Path(rom_path).read_bytes()
            self._rom_buf = c_char_p(self._rom_bytes)
            info.data = cast(self._rom_buf, c_void_p)
            info.size = len(self._rom_bytes)
        self._game_info = info
        if not self.lib.retro_load_game(pointer(info)):
            raise RuntimeError("retro_load_game failed")
        self.lib.retro_set_controller_port_device(0, RETRO_DEVICE_JOYPAD)
        if save_ram is not None:
            ptr = self.lib.retro_get_memory_data(0)
            size = self.lib.retro_get_memory_size(0)
            if not ptr or size != len(save_ram):
                raise ValueError(f"save RAM mismatch: core has {size} bytes at {ptr}, "
                                 f"file has {len(save_ram)}")
            # battery file loaded at power-on, as RetroArch loads a .srm; nothing writes core memory after load
            ctypes.memmove(ptr, save_ram, size)
        av = retro_system_av_info()
        self.lib.retro_get_system_av_info(pointer(av))
        self.av = {
            "fps": av.timing.fps, "sample_rate": av.timing.sample_rate,
            "base_width": av.geometry.base_width, "base_height": av.geometry.base_height,
            "max_width": av.geometry.max_width, "max_height": av.geometry.max_height,
            "aspect_ratio": av.geometry.aspect_ratio,
        }
        self.frame_no = 0
        self.video_frames = 0
        self._audio = bytearray()
        return self.describe()

    def describe(self) -> dict:
        names = [d["name"] for d in self.descriptors
                 if d["port"] == 0 and d["device"] == RETRO_DEVICE_JOYPAD and d["index"] == 0]
        buttons = list(dict.fromkeys(names)) or list(BUTTONS)
        return {
            "info": self.info,
            "av": self.av,
            "buttons": buttons,
            "descriptors": self.descriptors,
            "regions": {n: self.lib.retro_get_memory_size(i) for n, i in REGIONS.items()},
            "memory_map": [{k: v for k, v in d.items() if k != "ptr"} for d in self.memory_map],
            "options": self.options,
            "pixel_format": self.pixel_format,
            "unhandled_env": sorted(self.unhandled_env),
        }

    def run(self, frames: int, buttons: list[str] = ()) -> None:
        for b in buttons:
            if b not in BUTTONS:
                raise ValueError(f"unknown button {b!r}; valid: {BUTTONS}")
        self._held = sum(1 << BUTTONS.index(b) for b in set(buttons))
        for _ in range(frames):
            self.lib.retro_run()
            self.frame_no += 1
        self._held = 0

    def screen(self) -> tuple[int, int, bytes]:
        if self._raw is None:
            return 0, 0, b""
        raw, width, height, pitch, fmt = self._raw
        if fmt == 1:  # XRGB8888, bytes B, G, R, X
            bpp = 4
            a = np.frombuffer(raw, np.uint8).reshape(height, pitch)[:, :width * bpp]
            rgb = a.reshape(height, width, 4)[..., [2, 1, 0]]
        elif fmt == 2:  # RGB565
            bpp = 2
            a = np.frombuffer(raw, np.uint8).reshape(height, pitch)[:, :width * bpp]
            v = a.copy().view("<u2").reshape(height, width)
            r = (v >> 11) & 0x1F
            g = (v >> 5) & 0x3F
            b = v & 0x1F
            rgb = np.stack([(r << 3) | (r >> 2), (g << 2) | (g >> 4), (b << 3) | (b >> 2)], axis=-1)
            return width, height, np.ascontiguousarray(rgb.astype(np.uint8)).tobytes()
        else:  # 0RGB1555
            bpp = 2
            a = np.frombuffer(raw, np.uint8).reshape(height, pitch)[:, :width * bpp]
            v = a.copy().view("<u2").reshape(height, width)
            r = (v >> 10) & 0x1F
            g = (v >> 5) & 0x1F
            b = v & 0x1F
            rgb = np.stack([(r << 3) | (r >> 2), (g << 3) | (g >> 2), (b << 3) | (b >> 2)], axis=-1)
            return width, height, np.ascontiguousarray(rgb.astype(np.uint8)).tobytes()
        return width, height, np.ascontiguousarray(rgb.astype(np.uint8)).tobytes()

    def take_audio(self) -> bytes:
        out = bytes(self._audio)
        self._audio = bytearray()
        return out

    def read(self, region: str, offset: int, length: int) -> bytes:
        if region not in REGIONS:
            raise ValueError(f"unknown region {region!r}")
        rid = REGIONS[region]
        ptr = self.lib.retro_get_memory_data(rid)
        size = self.lib.retro_get_memory_size(rid)
        if not ptr or offset < 0 or length < 0 or offset + length > size:
            raise ValueError(f"read {region} offset={offset} length={length} size={size} invalid")
        return ctypes.string_at(ptr + offset, length)

    # shortcut: a banked descriptor (select != 0) is read only within the window its select mask implies, at its first bank; a real service must decode select/disconnect and the current bank
    def _descriptor_for(self, pos: int):
        # linear descriptors (select == 0) win; banked ones (select != 0) are a fallback
        for d in self.memory_map:
            if d["ptr"] and not d["select"] and d["start"] <= pos < d["start"] + d["len"]:
                return d, d["start"] + d["len"]
        for d in self.memory_map:
            if d["ptr"] and d["select"]:
                window = min(d["len"], ((~d["select"]) & 0xFFFFFFFF) + 1)
                if d["start"] <= pos < d["start"] + window:
                    return d, d["start"] + window
        return None, 0

    def read_address(self, address: int, length: int) -> bytes:
        out, pos, end = bytearray(), address, address + length
        while pos < end:
            d, hi = self._descriptor_for(pos)
            if d is None:
                raise ValueError(f"address {pos:#x} (range {address:#x}+{length}) is not in the core's memory map")
            n = min(end, hi) - pos
            out += ctypes.string_at(d["ptr"] + d["offset"] + (pos - d["start"]), n)
            pos += n
        return bytes(out)

    def reset(self) -> None:
        self.lib.retro_reset()

    def serialize(self) -> bytes:
        size = self.lib.retro_serialize_size()
        buf = ctypes.create_string_buffer(size)
        if not self.lib.retro_serialize(buf, size):
            raise RuntimeError("retro_serialize failed")
        return buf.raw

    def unserialize(self, blob: bytes) -> None:
        if not self.lib.retro_unserialize(blob, len(blob)):
            raise RuntimeError("retro_unserialize failed")

    def unload_game(self) -> None:
        self.lib.retro_unload_game()
        self._raw = None
