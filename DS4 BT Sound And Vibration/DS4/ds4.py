"""DualShock 4 Bluetooth HID raporları, ses yakalama ve gönderim döngüsü."""
import ctypes
import sys
import threading
import time
import zlib

import numpy as np

from sbc import SAMPLES, SbcEncoder

SONY = 0x054C
PIDS = {0x05C4: "DualShock 4 v1", 0x09CC: "DualShock 4 v2", 0x0BA0: "Sony USB kablosuz adaptör"}
RATE = 32000
CHUNK = SAMPLES * 4          # bir 0x17 raporu: 4 kare = 512 örnek = 16 ms
PERIOD = CHUNK / RATE

OUT_SPEAKER = 0x02
OUT_JACK = 0x24

# Farklı açık kaynak projelerde doğrulanmış bayt kombinasyonları.
# (0x11 raporu 2. bayt, 0x11 raporu 25. bayt, ses raporu 2. bayt)
MODES = {
    "Mod A (DS4-Sound-Link)": (0xA0, 0x85, 0xA0),
    "Mod B (DS4AudioStreamer)": (0xA2, 0x00, 0xA2),
    "Mod C (ds4-speaker-test)": (0x20, 0x85, 0xA0),
}


def _seal(report):
    """Son 4 bayta CRC32 yazar (0xA2 ön eki dahil)."""
    crc = zlib.crc32(report[:-4], zlib.crc32(b"\xa2"))
    report[-4:] = crc.to_bytes(4, "little")
    return bytes(report)


REFRESH = 0.25     # DS4Windows modunda ses yolunu yeniden açma aralığı (saniye)


def control_report(volume, mode, shared=False, rumble=None, led=(0, 0, 64)):
    """0x11: ses yolunu açar ve donanım ses seviyesini ayarlar. volume: 0..100

    shared=True: yalnızca ses alanları geçerli işaretlenir; titreşim ve ışık
    Steam / DS4Windows'a bırakılır.
    rumble=(küçük_motor, büyük_motor) verilirse titreşim alanı da geçerli olur.
    """
    ctrl2, ctrl25, _ = MODES[mode]
    level = round(max(0, min(100, volume)) * 0x50 / 100)
    r = bytearray(78)
    r[0], r[1], r[2], r[3] = 0x11, 0xC0, ctrl2, 0xF0 if shared else 0xF3
    if not shared:
        r[8:11] = bytes(led)
    if rumble is not None:
        r[3] |= 0x01
        r[6], r[7] = rumble
    r[21] = r[22] = r[24] = level      # sol kulaklık, sağ kulaklık, hoparlör
    r[25] = ctrl25
    return _seal(r)


class BassRumble:
    """16 ms'lik ses parçasındaki bas (yaklaşık 60-250 Hz) seviyesini motor gücüne çevirir."""

    def __init__(self):
        self._window = np.hanning(CHUNK)
        self._level = 0.0

    def process(self, pcm, strength, threshold):
        """strength, threshold: 0..1 -> (küçük_motor, büyük_motor), her biri 0..255"""
        spectrum = np.abs(np.fft.rfft(pcm.mean(axis=1) * self._window))
        amplitude = np.sqrt(np.sum(spectrum[1:5] ** 2) / 1.5) / (CHUNK / 4)
        full = max(0.5, threshold + 0.1)
        level = float(np.clip((amplitude - threshold) / (full - threshold), 0.0, 1.0))
        self._level = max(level, self._level * 0.75)      # hızlı yüksel, yumuşak sön
        if self._level < 0.08:
            self._level = 0.0
        big = round(255 * self._level * strength)
        small = round(160 * self._level * strength) if self._level > 0.5 else 0
        return small, big


def audio_report(counter, frames, target, mode):
    """0x17 (4 kare, 462 bayt)."""
    r = bytearray(462)
    r[0], r[1], r[2] = 0x17, 0x40, MODES[mode][2]
    r[3:5] = (counter & 0xFFFF).to_bytes(2, "little")
    r[5] = target
    data = b"".join(frames)
    assert len(frames) == 4 and len(data) == 436
    r[6:6 + len(data)] = data
    return _seal(r)


def find_controllers():
    import hid
    found = []
    for d in hid.enumerate(SONY, 0):
        pid = d["product_id"]
        if pid not in PIDS:
            continue
        path = d["path"].decode(errors="ignore").lower()
        bluetooth = d.get("bus_type") == 2 or "00001124" in path
        if bluetooth or pid == 0x0BA0:
            found.append((PIDS[pid], d["path"]))
    return found


def list_loopbacks():
    """(varsayılan_indeks, [(indeks, ad)]) döndürür."""
    import pyaudiowpatch as pyaudio
    p = pyaudio.PyAudio()
    try:
        items = [(d["index"], d["name"]) for d in p.get_loopback_device_info_generator()]
        try:
            default = p.get_default_wasapi_loopback()["index"]
        except (LookupError, OSError):
            default = None
        return default, items
    finally:
        p.terminate()


def to_stereo(x):
    """(n, kanal) float -> (n, 2). Çok kanallı seste merkez ve arka kanalları da karıştırır."""
    ch = x.shape[1]
    if ch == 1:
        return np.repeat(x, 2, axis=1)
    out = x[:, :2].copy()
    if ch >= 6:                      # FL FR FC LFE BL BR ...
        out += 0.707 * x[:, 2:3]
        out += 0.707 * x[:, 4:6]
        out /= 2.414
    return out


class PcmBuffer:
    """Yakalama ile gönderim arasındaki tampon. Gecikme birikirse eski sesi atar."""

    def __init__(self, prime=CHUNK * 4, limit=CHUNK * 10):
        self.prime, self.limit = prime, limit
        self._data = np.zeros((0, 2), np.float32)
        self._primed = False
        self._lock = threading.Lock()

    def push(self, x):
        with self._lock:
            self._data = np.concatenate((self._data, x))
            if len(self._data) > self.limit:
                self._data = self._data[-self.prime:]

    def pop(self):
        with self._lock:
            if not self._primed and len(self._data) >= self.prime:
                self._primed = True
            if self._primed and len(self._data) >= CHUNK:
                out, self._data = self._data[:CHUNK], self._data[CHUNK:]
                return out
            self._primed = False
            return np.zeros((CHUNK, 2), np.float32)   # ses yoksa sessizlik gönder


class Streamer:
    def __init__(self, path, loopback_index, on_error):
        self.path = path
        self.loopback_index = loopback_index     # None => test sesi
        self.on_error = on_error
        self.volume = 70                          # donanım sesi 0..100
        self.gain = 1.0                           # yazılımsal kazanç
        self.target = OUT_SPEAKER
        self.mode = next(iter(MODES))
        self.shared = True                        # Steam / DS4Windows ile birlikte
        self.rumble_on = False                    # sese duyarlı titreşim
        self.rumble_strength = 0.6
        self.rumble_threshold = 0.1
        self._stop = threading.Event()
        self._thread = threading.Thread(target=self._run, daemon=True)

    def start(self):
        self._thread.start()

    def stop(self):
        self._stop.set()
        self._thread.join(timeout=3)

    @property
    def running(self):
        return self._thread.is_alive()

    def _open_capture(self, buf):
        import pyaudiowpatch as pyaudio
        import soxr
        pa = pyaudio.PyAudio()
        try:
            info = pa.get_device_info_by_index(self.loopback_index)
            channels = int(info["maxInputChannels"])
            rate = int(info["defaultSampleRate"])
            resampler = soxr.ResampleStream(rate, RATE, 2, dtype="float32")

            def callback(data, frame_count, time_info, status):
                x = np.frombuffer(data, np.float32).reshape(-1, channels)
                y = resampler.resample_chunk(to_stereo(x).astype(np.float32))
                if len(y):
                    buf.push(y)
                return None, pyaudio.paContinue

            stream = pa.open(format=pyaudio.paFloat32, channels=channels, rate=rate,
                             input=True, input_device_index=self.loopback_index,
                             frames_per_buffer=rate // 100, stream_callback=callback)
        except Exception:
            pa.terminate()
            raise
        return pa, stream

    def _run(self):
        pa = stream = dev = None
        timer = False
        try:
            import hid
            dev = hid.device()
            dev.open_path(self.path)

            def write(report):
                if dev.write(report) < 0:
                    raise OSError(f"Kola yazılamadı: {dev.error()}")

            buf = PcmBuffer()
            if self.loopback_index is not None:
                pa, stream = self._open_capture(buf)
            if sys.platform == "win32":
                ctypes.WinDLL("winmm").timeBeginPeriod(1)
                timer = True

            encoder = SbcEncoder()
            counter, phase, sent_state, sent_at = 0, 0, None, 0.0
            bass, sent_motors = BassRumble(), (0, 0)
            due = time.perf_counter()
            while not self._stop.is_set():
                if self.loopback_index is None:      # test: 1 sn'de bir kesilen 660 Hz ton
                    n = np.arange(phase, phase + CHUNK)
                    tone = 0.35 * np.sin(2 * np.pi * 660 * n / RATE) * ((n % RATE) < RATE * 0.6)
                    pcm = np.column_stack((tone, tone))
                    phase += CHUNK
                else:
                    pcm = buf.pop()

                motors = (0, 0)
                if self.rumble_on:
                    if self.loopback_index is None:  # testte motorlar bip ile birlikte çalışır
                        if np.abs(pcm).max() > 0.1:
                            motors = (round(120 * self.rumble_strength),) * 2
                    else:
                        motors = bass.process(pcm, self.rumble_strength, self.rumble_threshold)

                state = (self.volume, self.mode, self.shared)
                now = time.perf_counter()
                # Titreşim yalnızca biz çalıştırırken (ve bir kez durdururken) yazılır;
                # diğer zamanlarda oyunun titreşimine dokunulmaz.
                ours = motors != (0, 0) or sent_motors != (0, 0)
                released = motors == (0, 0) and sent_motors != (0, 0)
                if (state != sent_state or released
                        or (motors != sent_motors and now - sent_at >= 0.045)
                        or ((self.shared or ours) and now - sent_at >= REFRESH)):
                    write(control_report(*state, rumble=motors if ours else None))
                    sent_state, sent_at, sent_motors = state, now, motors

                target = self.target
                if target == OUT_SPEAKER:            # koldaki hoparlör mono
                    pcm = np.repeat(pcm.mean(axis=1, keepdims=True), 2, axis=1)
                pcm = np.clip(pcm * self.gain, -1.0, 1.0) * 32767.0
                frames = [encoder.encode(pcm[i:i + SAMPLES]) for i in range(0, CHUNK, SAMPLES)]
                write(audio_report(counter, frames, target, self.mode))
                counter = (counter + 4) & 0xFFFF

                due += PERIOD
                wait = due - time.perf_counter()
                if wait > 0:
                    time.sleep(wait)
                elif wait < -0.1:                    # çok geride kaldıysa saati sıfırla
                    due = time.perf_counter()
            write(control_report(0, self.mode, self.shared,
                                 rumble=(0, 0) if sent_motors != (0, 0) else None))
        except Exception as exc:                     # arayüze bildir
            self.on_error(str(exc))
        finally:
            if timer:
                ctypes.WinDLL("winmm").timeEndPeriod(1)
            if stream is not None:
                stream.stop_stream()
                stream.close()
            if pa is not None:
                pa.terminate()
            if dev is not None:
                dev.close()
