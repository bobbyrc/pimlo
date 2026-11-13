"""ctypes frontend for a libretro core. Runs inside the worker process only.

Behaves like stable-retro's own frontend, so pixels and RAM match what pimlo gets from stable-retro.
"""
import ctypes
import struct
from ctypes import (CFUNCTYPE, POINTER, c_bool, c_char_p, c_double, c_float, c_int, c_int16,
                    c_size_t, c_uint, c_uint64, c_void_p, cast, pointer)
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


LOG = CFUNCTYPE(None, c_uint, c_char_p)


class retro_log_callback(ctypes.Structure):
    _fields_ = [("log", LOG)]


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
    def __init__(self, path: str, options: dict[str, str] | None = None, system_dir: str = ".",
                 screen: tuple[int, int] | None = None, ram_base: int | None = None):
        # Set before the core runs: it calls back into us during retro_init.
        self.frame_no = 0
        self.video_frames = 0
        self.pixel_format = 0
        self.serialization_quirks = 0
        self.descriptors = []
        self.memory_map = []
        self.options = {}
        self.overrides = options or {}
        self.unhandled_env = set()
        self.loaded = False
        self._screen_size = tuple(screen) if screen else None  # not "screen": that name is the conversion method
        self.ram_base = ram_base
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
        self._log_cb = LOG(lambda level, msg: None)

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
            if c == 1:  # SET_ROTATION
                return True
            if c == 3:  # GET_CAN_DUPE
                cast(data, POINTER(c_bool))[0] = True
                return True
            if c == 9:  # GET_SYSTEM_DIRECTORY
                cast(data, POINTER(c_char_p))[0] = self._sysdir
                return True
            if c == 10:  # SET_PIXEL_FORMAT
                self.pixel_format = cast(data, POINTER(c_int))[0]
                return True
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
            if c == 15:  # GET_VARIABLE: answer only overrides; the core keeps its own default
                v = cast(data, POINTER(retro_variable))[0]
                key = v.key.decode("utf-8", errors="replace")
                if key in self.overrides:
                    if key not in self._optval:  # encode once: the core may keep the pointer it was given
                        self._optval[key] = self.overrides[key].encode()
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
                    value = self.overrides[key] if key in self.overrides else values[0]
                    self.options[key] = {"desc": desc, "values": values, "value": value}
                    i += 1
                return True
            if c == 17:  # GET_VARIABLE_UPDATE
                cast(data, POINTER(c_bool))[0] = False
                return True
            if c == 27:  # GET_LOG_INTERFACE: a no-op sink
                cast(data, POINTER(retro_log_callback))[0].log = self._log_cb
                return True
            if c == 35:  # SET_CONTROLLER_INFO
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
            if c == 44:  # SET_SERIALIZATION_QUIRKS
                self.serialization_quirks = cast(data, POINTER(c_uint64))[0]
                return True
            if c == 51:  # GET_INPUT_BITMASKS
                return True
            if c == 52:  # GET_CORE_OPTIONS_VERSION: not supported, so the core uses SET_VARIABLES
                return False
            self.unhandled_env.add(c)
            return False
        except Exception:
            return False

    def _video(self, data, width, height, pitch):
        if not data:  # duplicate frame: keep the last one
            return
        if self._screen_size:
            W, H = self._screen_size
        elif self.av:
            W, H = self.av["base_width"], self.av["base_height"]
        else:
            W, H = width, height
        bpp = 4 if self.pixel_format == 1 else 2
        need = max(0, pitch * (H - 1) + W * bpp)
        have = pitch * height
        # shortcut: stable-retro reads past a short frame; we pad with zeros instead of reading outside the buffer
        raw = ctypes.string_at(data, min(need, have))
        raw += bytes(need - len(raw))
        self._raw = (raw, W, H, pitch, self.pixel_format)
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
        # Like stable-retro: always pass the path and the file bytes, whatever need_fullpath says.
        self._rom_bytes = Path(rom_path).read_bytes()
        self._rom_buf = ctypes.create_string_buffer(self._rom_bytes, len(self._rom_bytes))
        info.data = ctypes.addressof(self._rom_buf)
        info.size = len(self._rom_bytes)
        self._game_info = info
        if not self.lib.retro_load_game(pointer(info)):
            raise RuntimeError("retro_load_game failed")
        av_info = retro_system_av_info()
        self.lib.retro_get_system_av_info(pointer(av_info))
        av = {
            "fps": av_info.timing.fps, "sample_rate": av_info.timing.sample_rate,
            "base_width": av_info.geometry.base_width, "base_height": av_info.geometry.base_height,
            "max_width": av_info.geometry.max_width, "max_height": av_info.geometry.max_height,
            "aspect_ratio": av_info.geometry.aspect_ratio,
        }
        if save_ram is not None:
            ptr = self.lib.retro_get_memory_data(0)
            size = self.lib.retro_get_memory_size(0)
            if not ptr or size != len(save_ram):
                self.lib.retro_unload_game()
                raise ValueError(f"battery file has {len(save_ram)} bytes, the core's save RAM "
                                 f"has {size}")
            # battery file loaded at power-on (owner ruling D3, 2026-11-12); nothing else writes core memory
            ctypes.memmove(ptr, save_ram, size)
        self.av = av
        self.frame_no = 0
        self.video_frames = 0
        self._audio = bytearray()
        self.loaded = True
        return self.describe()

    def unload_game(self) -> None:
        if self.loaded:
            self.lib.retro_unload_game()
        self.loaded = False
        self._raw = None

    def describe(self) -> dict:
        names = [d["name"] for d in self.descriptors
                 if d["port"] == 0 and d["device"] == RETRO_DEVICE_JOYPAD and d["index"] == 0]
        buttons = list(dict.fromkeys(names)) or list(BUTTONS)
        W, H = self._geometry()
        return {
            "info": self.info,
            "av": self.av,
            "screen": [W, H],
            "buttons": buttons,
            "descriptors": self.descriptors,
            "regions": {n: self.lib.retro_get_memory_size(i) for n, i in REGIONS.items()},
            "memory_map": [{k: v for k, v in d.items() if k != "ptr"} for d in self.memory_map],
            "options": self.options,
            "pixel_format": self.pixel_format,
            "serialization_quirks": self.serialization_quirks,
            "unhandled_env": sorted(self.unhandled_env),
        }

    def _geometry(self) -> tuple[int, int]:
        if self._screen_size:
            return self._screen_size
        return self.av["base_width"], self.av["base_height"]

    def run(self, frames: int, buttons: list[str] = ()) -> None:
        if not self.loaded:
            raise RuntimeError("no game loaded")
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
        raw, W, H, pitch, fmt = self._raw
        if fmt == 1:
            bpp = 4
        elif fmt in (0, 2):
            bpp = 2
        else:
            raise ValueError(f"unknown pixel format {fmt}")
        buf = np.frombuffer(raw, np.uint8)
        rows = np.lib.stride_tricks.as_strided(buf, shape=(H, W * bpp), strides=(pitch, 1),
                                               writeable=False)
        if fmt == 1:  # XRGB8888: bytes B, G, R, X
            px = rows.reshape(H, W, 4)
            rgb = px[..., [2, 1, 0]]
        else:
            v = rows.reshape(H, W, 2).astype(np.uint32)
            val = v[..., 0] | (v[..., 1] << 8)
            if fmt == 2:  # RGB565
                r = (val & 0xF800) >> 8
                g = (val & 0x07E0) >> 3
                b = (val & 0x001F) << 3
            else:  # 0RGB1555
                r = (val >> 7) & 0xF8
                g = (val >> 2) & 0xF8
                b = (val << 3) & 0xF8
            rgb = np.stack([r, g, b], axis=-1)
        return W, H, rgb.astype(np.uint8).tobytes()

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
        if not self.memory_map and self.ram_base is not None:
            # no map published: system RAM sits linearly at ram_base, as stable-retro maps it
            ptr = self.lib.retro_get_memory_data(REGIONS["system_ram"])
            size = self.lib.retro_get_memory_size(REGIONS["system_ram"])
            if ptr and self.ram_base <= pos < self.ram_base + size:
                return {"ptr": ptr, "offset": 0, "start": self.ram_base, "len": size}, \
                    self.ram_base + size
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
        if not self.loaded:
            raise RuntimeError("no game loaded")
        self.lib.retro_reset()

    def serialize(self) -> bytes:
        if not self.loaded:
            raise RuntimeError("no game loaded")
        size = self.lib.retro_serialize_size()
        buf = ctypes.create_string_buffer(size)
        if not self.lib.retro_serialize(buf, size):
            raise RuntimeError("retro_serialize failed")
        return buf.raw

    def unserialize(self, blob: bytes, frame_no: int | None = None) -> None:
        if not self.loaded:
            raise RuntimeError("no game loaded")
        if not self.lib.retro_unserialize(blob, len(blob)):
            raise RuntimeError("retro_unserialize failed")
        if frame_no is not None:
            self.frame_no = frame_no
