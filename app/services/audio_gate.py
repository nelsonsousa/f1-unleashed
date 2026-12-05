"""Audio gate."""

import logging
import subprocess
import threading
import time
from pathlib import Path
from typing import Callable, Optional

import numpy as np

from app.services.audio_pdt_tracker import SAMPLE_RATES

logger = logging.getLogger(__name__)

THRESHOLD_DB = -60.0
SUSTAIN_S = 10.0
GAP_S = 3.0
END_SILENCE_S = 60.0
_CHUNK_FRAMES = 47
_WINDOWS = 10
_DECODE_RATE = 8000


def _split_frames(buf: bytearray):
    frames = []
    i, n = 0, len(buf)
    while i + 7 <= n:
        if buf[i] != 0xFF or (buf[i + 1] & 0xF0) != 0xF0:
            j = buf.find(0xFF, i + 1)
            i = n if j == -1 else j
            continue
        length = ((buf[i + 3] & 0x03) << 11) | (buf[i + 4] << 3) | (buf[i + 5] >> 5)
        if length < 7:
            i += 1
            continue
        if i + length > n:
            break
        frames.append(bytes(buf[i:i + length]))
        i += length
    del buf[:i]
    return frames


def _sound_windows(data: bytes) -> list:
    pcm = subprocess.run(
        ["ffmpeg", "-loglevel", "quiet", "-f", "aac", "-i", "pipe:0",
         "-ac", "1", "-ar", str(_DECODE_RATE), "-f", "s16le", "pipe:1"],
        input=data, capture_output=True, timeout=30).stdout
    samples = np.frombuffer(pcm[:len(pcm) // 2 * 2], dtype=np.int16).astype(np.float64) / 32768
    if len(samples) < _WINDOWS:
        return [True] * _WINDOWS
    limit = 10 ** (THRESHOLD_DB / 20)
    return [bool(np.sqrt(np.mean(w * w)) > limit) for w in np.array_split(samples, _WINDOWS)]


class AudioGate:
    def __init__(self, out_path: Path, finalised_fn: Callable[[], bool],
                 on_onset: Callable[[float], None], heard_before: bool = False):
        self.out_path = Path(out_path)
        self._finalised_fn = finalised_fn
        self._on_onset = on_onset
        self._heard_before = heard_before
        self.onset_s: Optional[float] = None
        self.recorded_s = 0.0
        self.end_s = 0.0
        self.ended = False
        self.bytes_received = 0
        self._last_data = time.monotonic()
        self._buf = bytearray()
        self._held: list[bytes] = []
        self._held_from = 0
        self._chunk: list[bytes] = []
        self._frames = 0
        self._frame_s = 0.0
        self._run_start: Optional[float] = None
        self._last_sound = 0.0
        self._silent_s = 0.0
        self._file = None
        self._thread: Optional[threading.Thread] = None

    def start(self, stream) -> None:
        self._thread = threading.Thread(
            target=self._read, args=(stream,), daemon=True, name="AudioGate")
        self._thread.start()

    def join(self, timeout: float = 5.0) -> None:
        if self._thread is not None:
            self._thread.join(timeout)

    def idle_s(self) -> float:
        return time.monotonic() - self._last_data

    def _read(self, stream) -> None:
        try:
            while True:
                data = stream.read1(65536)
                if not isinstance(data, bytes) or not data:
                    break
                self.feed(data)
        except Exception:
            logger.exception("Audio gate stopped reading the stream")
        finally:
            self.close()

    def feed(self, data: bytes) -> None:
        self.bytes_received += len(data)
        self._last_data = time.monotonic()
        self._buf.extend(data)
        for frame in _split_frames(self._buf):
            if self.ended:
                return
            if not self._frame_s:
                idx = (frame[2] >> 2) & 0x0F
                rate = SAMPLE_RATES[idx] if idx < len(SAMPLE_RATES) else 0
                if not rate:
                    continue
                self._frame_s = 1024 / rate
            if self.onset_s is None and self._heard_before:
                self._begin(0)
            if self.onset_s is None:
                self._held.append(frame)
            else:
                self._write([frame])
            self._chunk.append(frame)
            self._frames += 1
            if len(self._chunk) >= _CHUNK_FRAMES:
                self._classify()

    def close(self) -> None:
        if self._chunk and not self.ended:
            self._classify()
        if self._file is not None:
            self._file.close()
            self._file = None

    def _write(self, frames: list) -> None:
        if self._file is None:
            self._file = open(self.out_path, "wb")
        self._file.write(b"".join(frames))
        self._file.flush()
        self.recorded_s += len(frames) * self._frame_s

    def _begin(self, frame: int) -> None:
        held = self._held[frame - self._held_from:]
        self._held = []
        self._on_onset(len(held) * self._frame_s)
        if held:
            self._write(held)
        self.onset_s = frame * self._frame_s
        logger.info(f"Audio recording starts {self.onset_s:.1f}s into the stream")

    def _classify(self) -> None:
        chunk, self._chunk = self._chunk, []
        start = (self._frames - len(chunk)) * self._frame_s
        width = len(chunk) * self._frame_s / _WINDOWS
        for i, sound in enumerate(_sound_windows(b"".join(chunk))):
            t = start + i * width
            if sound:
                self._silent_s = 0.0
                if self._run_start is None or t - self._last_sound >= GAP_S:
                    self._run_start = t
                self._last_sound = t + width
                if self.onset_s is None and self._last_sound - self._run_start >= SUSTAIN_S:
                    self._begin(int(self._run_start / self._frame_s))
                if self.onset_s is not None:
                    self.end_s = max(0.0, self._last_sound - self.onset_s)
            elif self._finalised_fn():
                self._silent_s += width
                if self._silent_s >= END_SILENCE_S - 1e-6:
                    self.ended = True
                    logger.info("Audio ended: one minute of silence after Finalised")
                    return
        if self.onset_s is None:
            self._trim_held(start + len(chunk) * self._frame_s)

    def _trim_held(self, now_s: float) -> None:
        if self._run_start is not None and now_s - self._last_sound < GAP_S:
            keep = int(self._run_start / self._frame_s)
        else:
            keep = self._frames
        drop = keep - self._held_from
        if drop > 0:
            del self._held[:drop]
            self._held_from = keep
