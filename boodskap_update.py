# SPDX-License-Identifier: Apache-2.0
# Boodskap for MicroPython: taking a new program your Space sends. Copy this file next to boodskap.py
# on a board that should take updates (an ESP32 with a MicroPython build that has two program
# partitions); boodskap.py loads it only when you call `thing.on_update(...)`.
#
# An update comes as the command "update". Its value is one line of four parts:
#   <firmware id> <version> <sha256 of the file, hex> <signature, base64>
# The signature is Ed25519, by your Space's firmware key, over
#   "boodskap-firmware-v1\n<space key>\n<version>\n<sha256>\n"
# It is checked first, with the public key you gave `on_update`, before anything is fetched. Then the
# file is fetched as this Thing and written to the other partition; only when its SHA-256 is the
# signed one does it become the program to start.
#
# The arithmetic is plain Python integers: small and correct, not fast (see the README).
#
# Apache-2.0.
try:
    import uhashlib as hashlib
except ImportError:
    import hashlib
try:
    import ubinascii as binascii
except ImportError:
    import binascii

import boodskap

# ---------- SHA-512, for ports whose hashlib has none ----------

_K = (
    0x428a2f98d728ae22, 0x7137449123ef65cd, 0xb5c0fbcfec4d3b2f, 0xe9b5dba58189dbbc, 0x3956c25bf348b538, 0x59f111f1b605d019, 0x923f82a4af194f9b, 0xab1c5ed5da6d8118,
    0xd807aa98a3030242, 0x12835b0145706fbe, 0x243185be4ee4b28c, 0x550c7dc3d5ffb4e2, 0x72be5d74f27b896f, 0x80deb1fe3b1696b1, 0x9bdc06a725c71235, 0xc19bf174cf692694,
    0xe49b69c19ef14ad2, 0xefbe4786384f25e3, 0x0fc19dc68b8cd5b5, 0x240ca1cc77ac9c65, 0x2de92c6f592b0275, 0x4a7484aa6ea6e483, 0x5cb0a9dcbd41fbd4, 0x76f988da831153b5,
    0x983e5152ee66dfab, 0xa831c66d2db43210, 0xb00327c898fb213f, 0xbf597fc7beef0ee4, 0xc6e00bf33da88fc2, 0xd5a79147930aa725, 0x06ca6351e003826f, 0x142929670a0e6e70,
    0x27b70a8546d22ffc, 0x2e1b21385c26c926, 0x4d2c6dfc5ac42aed, 0x53380d139d95b3df, 0x650a73548baf63de, 0x766a0abb3c77b2a8, 0x81c2c92e47edaee6, 0x92722c851482353b,
    0xa2bfe8a14cf10364, 0xa81a664bbc423001, 0xc24b8b70d0f89791, 0xc76c51a30654be30, 0xd192e819d6ef5218, 0xd69906245565a910, 0xf40e35855771202a, 0x106aa07032bbd1b8,
    0x19a4c116b8d2d0c8, 0x1e376c085141ab53, 0x2748774cdf8eeb99, 0x34b0bcb5e19b48a8, 0x391c0cb3c5c95a63, 0x4ed8aa4ae3418acb, 0x5b9cca4f7763e373, 0x682e6ff3d6b2b8a3,
    0x748f82ee5defb2fc, 0x78a5636f43172f60, 0x84c87814a1f0ab72, 0x8cc702081a6439ec, 0x90befffa23631e28, 0xa4506cebde82bde9, 0xbef9a3f7b2c67915, 0xc67178f2e372532b,
    0xca273eceea26619c, 0xd186b8c721c0c207, 0xeada7dd6cde0eb1e, 0xf57d4f7fee6ed178, 0x06f067aa72176fba, 0x0a637dc5a2c898a6, 0x113f9804bef90dae, 0x1b710b35131c471b,
    0x28db77f523047d84, 0x32caab7b40c72493, 0x3c9ebe0a15c9bebc, 0x431d67c49c100d4c, 0x4cc5d4becb3e42b6, 0x597f299cfc657e2a, 0x5fcb6fab3ad6faec, 0x6c44198c4a475817,
)
_M64 = 0xFFFFFFFFFFFFFFFF


def _turn(x, n):
    return ((x >> n) | (x << (64 - n))) & _M64


def _sha512_plain(data):
    h = [0x6a09e667f3bcc908, 0xbb67ae8584caa73b, 0x3c6ef372fe94f82b, 0xa54ff53a5f1d36f1, 0x510e527fade682d1, 0x9b05688c2b3e6c1f, 0x1f83d9abfb41bd6b, 0x5be0cd19137e2179]
    data = bytes(data) + b"\x80" + bytes((111 - len(data)) % 128) + (len(data) * 8).to_bytes(16, "big")
    for start in range(0, len(data), 128):
        w = [int.from_bytes(data[start + 8 * i:start + 8 * i + 8], "big") for i in range(16)]
        a, b, c, d, e, f, g, hh = h
        for i in range(80):
            if i >= 16:
                x, y = w[(i + 1) & 15], w[(i + 14) & 15]
                w[i & 15] = (w[i & 15] + (_turn(x, 1) ^ _turn(x, 8) ^ (x >> 7)) + w[(i + 9) & 15] + (_turn(y, 19) ^ _turn(y, 61) ^ (y >> 6))) & _M64
            t1 = (hh + (_turn(e, 14) ^ _turn(e, 18) ^ _turn(e, 41)) + ((e & f) ^ ((e ^ _M64) & g)) + _K[i] + w[i & 15]) & _M64
            t2 = ((_turn(a, 28) ^ _turn(a, 34) ^ _turn(a, 39)) + ((a & b) ^ (a & c) ^ (b & c))) & _M64
            a, b, c, d, e, f, g, hh = (t1 + t2) & _M64, a, b, c, (d + t1) & _M64, e, f, g
        h = [(x + y) & _M64 for x, y in zip(h, (a, b, c, d, e, f, g, hh))]
    return b"".join(x.to_bytes(8, "big") for x in h)


def sha512(data):
    try:
        return hashlib.sha512(data).digest()
    except AttributeError:
        return _sha512_plain(data)


# ---------- Ed25519 (RFC 8032): is this signature by the holder of this public key? ----------
# Checking only: a board never signs and holds no secret key, so nothing here needs to hide its timing.

_P = 2 ** 255 - 19
_L = 2 ** 252 + 27742317777372353535851937790883648493
_D = 37095705934669439343138083508754565189542113879843219016388785533085940283555
_I = 19681161376707505956807079304988542015446066515923890162744021073123829784752  # the square root of -1
_BASE_X = 15112221349535400772501151409588531511454012693041857206046113283949847762202
_BASE_Y = 46316835694926478169428394003475163141307993866256225615783033603165251855960


def _power(base, exponent):
    try:
        return pow(base, exponent, _P)
    except (TypeError, ValueError, NotImplementedError):
        # A port without the three-number pow.
        result = 1
        while exponent:
            if exponent & 1:
                result = result * base % _P
            base = base * base % _P
            exponent >>= 1
        return result


def _add(p, q):
    # Two points (x, y, z, x*y/z), added. The same formula doubles a point.
    a = (p[1] - p[0]) * (q[1] - q[0]) % _P
    b = (p[1] + p[0]) * (q[1] + q[0]) % _P
    c = 2 * p[3] * q[3] * _D % _P
    d = 2 * p[2] * q[2] % _P
    e, f, g, h = b - a, d - c, d + c, b + a
    return (e * f % _P, g * h % _P, f * g % _P, e * h % _P)


def _point(raw):
    # The point 32 bytes name, or None when they name none.
    y = int.from_bytes(raw, "little")
    sign = y >> 255
    y &= (1 << 255) - 1
    if y >= _P:
        return None
    u = (y * y - 1) % _P
    v = (_D * y * y + 1) % _P
    x2 = u * _power(v, _P - 2) % _P
    x = _power(x2, (_P + 3) // 8)
    if (x * x - x2) % _P:
        x = x * _I % _P
    if (x * x - x2) % _P or (x == 0 and sign):
        return None
    if x & 1 != sign:
        x = _P - x
    return (x, y, 1, x * y % _P)


def ed25519_verify(public_key, message, signature):
    """True when `signature` (64 bytes) is the Ed25519 signature of `message` by the holder of
    `public_key` (32 bytes)."""
    public_key, signature = bytes(public_key), bytes(signature)
    if len(public_key) != 32 or len(signature) != 64:
        return False
    key = _point(public_key)
    s = int.from_bytes(signature[32:], "little")
    if key is None or s >= _L:
        return False
    h = int.from_bytes(sha512(signature[:32] + public_key + bytes(message)), "little") % _L
    # s times the base point, less h times the key's point, must be the point the signature names.
    turned = ((_P - key[0]) % _P, key[1], 1, (_P - key[3]) % _P)
    base = (_BASE_X, _BASE_Y, 1, _BASE_X * _BASE_Y % _P)
    step = (None, base, turned, _add(base, turned))
    q = (0, 1, 1, 0)
    for bit in range(252, -1, -1):
        q = _add(q, q)
        which = ((s >> bit) & 1) | (((h >> bit) & 1) << 1)
        if which:
            q = _add(q, step[which])
    over = _power(q[2], _P - 2)
    x, y = q[0] * over % _P, q[1] * over % _P
    return (y | ((x & 1) << 255)).to_bytes(32, "little") == signature[:32]


# ---------- The "update" command ----------

_NAME = "ABCDEFGHIJKLMNOPQRSTUVWXYZabcdefghijklmnopqrstuvwxyz0123456789_-"
_BASE64 = "ABCDEFGHIJKLMNOPQRSTUVWXYZabcdefghijklmnopqrstuvwxyz0123456789+/"


def _made_of(text, letters, least, most):
    if not least <= len(text) <= most:
        return False
    for sign in text:
        if sign not in letters:
            return False
    return True


def _base64(text, size):
    # `size` bytes from base64 (the standard alphabet, with its padding), or None.
    if not isinstance(text, str) or len(text) != (size + 2) // 3 * 4:
        return None
    padding = (3 - size % 3) % 3
    if not _made_of(text[:len(text) - padding], _BASE64, 0, len(text)) or text[len(text) - padding:] != "=" * padding:
        return None
    try:
        raw = binascii.a2b_base64(text)
    except ValueError:
        return None
    return raw if len(raw) == size else None


def read_key(public_key_base64):
    """A Space's public key for updates (44 signs of base64) as its 32 bytes, or None."""
    return _base64(public_key_base64, 32)


class Update:
    def __init__(self, id, version, sha256, signature):
        self.id = id
        self.version = version
        self.sha256 = sha256
        self.signature = signature


def read_update(value):
    """What an "update" command's value says, or None when it is not exactly four parts of the right shapes."""
    if not isinstance(value, str):
        return None
    parts = value.split(" ")
    if len(parts) != 4:
        return None
    id, version, sha256, signature = parts
    signature = _base64(signature, 64)
    # The id becomes part of an address: no dot and no slash, so it cannot lead anywhere else.
    if not _made_of(id, _NAME, 1, 64) or not _made_of(version, _NAME + ".", 1, 24) or not _made_of(sha256, "0123456789abcdef", 64, 64) or signature is None:
        return None
    return Update(id, version, sha256, signature)


def update_text(space, version, sha256):
    """The text a Space's firmware key signs."""
    return ("boodskap-firmware-v1\n%s\n%s\n%s\n" % (space, version, sha256)).encode()


def update_signed(update, space, public_key):
    """Did the Space with this key sign this update, for the Space `space`? Asked before anything is fetched."""
    if update is None or not space or public_key is None:
        return False
    return ed25519_verify(public_key, update_text(space, update.version, update.sha256), update.signature)


# ---------- On the board ----------

_BLOCK = 4096
# A file that says "the program that runs now is new, and the Space has not yet accepted a message from it".
MARK = "boodskap-update"


def _other_partition():
    # Where a new program goes: the program partition that is not running. Only an ESP32 has one.
    try:
        from esp32 import Partition
    except ImportError:
        raise boodskap.BoodskapError("this board cannot take updates: it has no second place for a program")
    try:
        return Partition(Partition.RUNNING).get_next_update()
    except OSError:
        raise boodskap.BoodskapError("this board cannot take updates: its MicroPython has one place for a program")


def _restart():
    import machine

    machine.reset()


def _fetch(url, headers):
    # The file, a piece at a time: (status, read(size), close).
    if boodskap.requests is None:
        raise OSError("no HTTP library: install urequests")
    answer = boodskap.requests.get(url, headers=headers, stream=True)
    return answer.status_code, answer.raw.read, answer.close


class Updater:
    def __init__(self, address, auth, space, public_key, fetch=None):
        self._address = address
        self._auth = auth
        self._space = space
        # A key that cannot be read is no key: every update is then refused.
        self._key = read_key(public_key) if isinstance(public_key, str) else (bytes(public_key) if public_key and len(public_key) == 32 else None)
        self._fetch = fetch or _fetch

    def take(self, value):
        """Take the update a command's value names. Returns when the new program is the one to start;
        raises BoodskapError saying why when it was not taken. The order matters: nothing is fetched
        before the signature was checked, and nothing is started before the file was seen to be the
        one that was signed."""
        update = read_update(value)
        if update is None:
            raise boodskap.BoodskapError("the update could not be read")
        if self._key is None:
            raise boodskap.BoodskapError("this board has no update key, so it takes no update")
        if not update_signed(update, self._space, self._key):
            raise boodskap.BoodskapError("the update is not signed by this Space's key")
        partition = _other_partition()
        room = partition.info()[3]
        try:
            status, read, close = self._fetch("%s/firmware/%s/content" % (self._address, update.id), {"Authorization": self._auth})
        except OSError:
            raise boodskap.BoodskapError("the network is away")
        try:
            if status != 200:
                raise boodskap.BoodskapError("the Space did not hand over the file (%d)" % status, status)
            seen = hashlib.sha256()
            block = bytearray(_BLOCK)
            filled = number = size = 0
            while True:
                try:
                    piece = read(_BLOCK - filled)
                except OSError:
                    raise boodskap.BoodskapError("the file did not arrive whole")
                if not piece:
                    break
                size += len(piece)
                if size > room:
                    raise boodskap.BoodskapError("the board has no room for the new program")
                seen.update(piece)
                block[filled:filled + len(piece)] = piece
                filled += len(piece)
                if filled == _BLOCK:
                    partition.writeblocks(number, block)
                    number += 1
                    filled = 0
            if filled:
                # The last block is filled up with what empty flash holds.
                for at in range(filled, _BLOCK):
                    block[at] = 0xFF
                partition.writeblocks(number, block)
        finally:
            close()
        # Written, but not the program to start: that it becomes only when it is the file that was signed.
        if binascii.hexlify(seen.digest()).decode() != update.sha256:
            raise boodskap.BoodskapError("the file is not the one that was signed")
        partition.set_boot()
        try:
            with open(MARK, "w") as mark:
                mark.write(update.version)
        except OSError:
            pass

    def restart(self):
        _restart()

    def on_trial(self):
        """Is the program that runs now a new one the Space has not yet accepted a message from?"""
        try:
            open(MARK).close()
            return True
        except OSError:
            return False

    def end_trial(self, good):
        """good: the Space accepted a message, so the new program stays. Not good: five minutes went by
        without one, so the board starts again without calling the program good, which is what makes
        the boot loader go back to the one before (when it was built to)."""
        try:
            try:
                import os
            except ImportError:
                import uos as os
            os.remove(MARK)
        except (ImportError, OSError):
            pass
        if not good:
            return _restart()
        try:
            from esp32 import Partition

            Partition.mark_app_valid_cancel_rollback()
        except (ImportError, OSError, AttributeError):
            pass
