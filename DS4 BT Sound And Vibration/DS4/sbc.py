"""DualShock 4 için SBC kodlayıcı: 32 kHz, 16 blok, 8 alt bant, joint stereo, SNR, bitpool 48.
Her kare: 128 örnek (4 ms) -> 109 bayt.

Bluetooth A2DP şartnamesi (Ek B) esas alınmıştır. Tablo ve akış, abh1shekbana/DS4-Sound-Link
(MIT lisansı, bkz. LICENSE-DS4-Sound-Link.txt) projesinden Python'a uyarlanmıştır.
"""
import numpy as np

PROTO = np.array([
    0.00000000E+00, 1.56575398E-04, 3.43256425E-04, 5.54620202E-04,
    8.23919506E-04, 1.13992507E-03, 1.47640169E-03, 1.78371725E-03,
    2.01182542E-03, 2.10371989E-03, 1.99454554E-03, 1.61656283E-03,
    9.02154502E-04, -1.78805361E-04, -1.64973098E-03, -3.49717454E-03,
    5.65949473E-03, 8.02941163E-03, 1.04584443E-02, 1.27472335E-02,
    1.46525263E-02, 1.59045603E-02, 1.62208471E-02, 1.53184106E-02,
    1.29371806E-02, 8.85757540E-03, 2.92408442E-03, -4.91578024E-03,
    -1.46404076E-02, -2.61098752E-02, -3.90751381E-02, -5.31873032E-02,
    6.79989431E-02, 8.29847578E-02, 9.75753918E-02, 1.11196689E-01,
    1.23264548E-01, 1.33264415E-01, 1.40753505E-01, 1.45389847E-01,
    1.46955068E-01, 1.45389847E-01, 1.40753505E-01, 1.33264415E-01,
    1.23264548E-01, 1.11196689E-01, 9.75753918E-02, 8.29847578E-02,
    -6.79989431E-02, -5.31873032E-02, -3.90751381E-02, -2.61098752E-02,
    -1.46404076E-02, -4.91578024E-03, 2.92408442E-03, 8.85757540E-03,
    1.29371806E-02, 1.53184106E-02, 1.62208471E-02, 1.59045603E-02,
    1.46525263E-02, 1.27472335E-02, 1.04584443E-02, 8.02941163E-03,
    -5.65949473E-03, -3.49717454E-03, -1.64973098E-03, -1.78805361E-04,
    9.02154502E-04, 1.61656283E-03, 1.99454554E-03, 2.10371989E-03,
    2.01182542E-03, 1.78371725E-03, 1.47640169E-03, 1.13992507E-03,
    8.23919506E-04, 5.54620202E-04, 3.43256425E-04, 1.56575398E-04,
])

_tap = np.arange(80)
_win = PROTO * np.where((_tap // 16) % 2 == 0, 1.0, -1.0)
MATRIX = np.array([_win * np.cos((b + 0.5) * (_tap - 4) * np.pi / 8) for b in range(8)])

SAMPLES = 128
FRAME_LEN = 109
BITPOOL = 48


def _scale_factors(peak):
    """2^(sf+1) > tepe değeri olan en küçük sf (0..15)."""
    return np.clip(np.frexp(np.maximum(peak, 1.0))[1] - 1, 0, 15)


def _allocate(need):
    """SNR bit dağıtımı. need: [sol0..sol7, sağ0..sağ7] ölçek katsayıları."""
    top = max(need)
    count, slices, bitslice = 0, 0, top + 1
    while True:
        bitslice -= 1
        count += slices
        slices = 0
        for n in need:
            if bitslice + 1 < n < bitslice + 16:
                slices += 1
            elif n == bitslice + 1:
                slices += 2
        if count + slices >= BITPOOL:
            break
    if count + slices == BITPOOL:
        count += slices
        bitslice -= 1
    bits = [0 if n < bitslice + 2 else min(n - bitslice, 16) for n in need]
    order = [ch * 8 + band for band in range(8) for ch in range(2)]
    for i in order:
        if count >= BITPOOL:
            break
        if 2 <= bits[i] < 16:
            bits[i] += 1
            count += 1
        elif need[i] == bitslice + 1 and count + 1 < BITPOOL:
            bits[i] = 2
            count += 2
    for i in order:
        if count >= BITPOOL:
            break
        if bits[i] < 16:
            bits[i] += 1
            count += 1
    return bits


def _crc8(data, crc=0x0F):
    for byte in data:
        for shift in range(7, -1, -1):
            high = ((byte >> shift) ^ (crc >> 7)) & 1
            crc = (crc << 1) & 0xFF
            if high:
                crc ^= 0x1D
    return crc


class SbcEncoder:
    def __init__(self):
        self._history = np.zeros((2, 72))

    def encode(self, pcm):
        """pcm: (128, 2) boyutlu, int16 aralığında dizi -> 109 baytlık SBC karesi."""
        sub = np.empty((2, 16, 8))
        for ch in range(2):
            x = np.concatenate((self._history[ch], pcm[:, ch]))
            self._history[ch] = x[-72:]
            # Her blok için en yeni örnek başta olacak şekilde 80 örneklik pencere
            windows = np.lib.stride_tricks.sliding_window_view(x, 80)[::8, ::-1]
            sub[ch] = windows @ MATRIX.T

        left, right = sub[0].copy(), sub[1].copy()
        mid, side = (left + right) * 0.5, (left - right) * 0.5
        joined = (_scale_factors(np.abs(mid).max(0)) + _scale_factors(np.abs(side).max(0))
                  < _scale_factors(np.abs(left).max(0)) + _scale_factors(np.abs(right).max(0)))
        joined[7] = False
        sub[0][:, joined] = mid[:, joined]
        sub[1][:, joined] = side[:, joined]

        sf = _scale_factors(np.abs(sub).max(1))          # (2, 8)
        need = [int(v) for v in sf.ravel()]
        bits = _allocate(need)

        levels = (1 << np.array(bits, dtype=np.int64)) - 1
        flat = sub.transpose(1, 0, 2).reshape(16, 16)     # blok, (kanal, bant)
        limit = np.exp2(sf.ravel() + 1)
        q = np.clip(np.floor((flat / limit + 1.0) * levels * 0.5), 0, levels).astype(np.int64)

        acc, nbits = 0, 0
        for band in range(8):                             # join bayrakları
            acc = (acc << 1) | int(joined[band])
        nbits = 8
        for n in need:
            acc = (acc << 4) | n
            nbits += 4
        used = [(i, b) for i, b in enumerate(bits) if b]
        for row in q.tolist():
            for i, b in used:
                acc = (acc << b) | row[i]
                nbits += b
        size = FRAME_LEN - 4
        body = (acc << (size * 8 - nbits)).to_bytes(size, "big")
        # 0x7F: 32 kHz / 16 blok / joint stereo / SNR / 8 alt bant
        head = bytes((0x9C, 0x7F, BITPOOL))
        crc = _crc8(head[1:] + body[:9])
        return head + bytes((crc,)) + body
