"""
security.crypto — primitives, stdlib only.

DESIGN DECISIONS (and what was rejected)

1. Password hashing: PBKDF2-HMAC-SHA256, 600_000 iterations, 16-byte salt,
   32-byte derived key.
   REJECTED argon2id and bcrypt: both require a native third-party package in
   BOTH stacks (Python here, .NET in Pulse). The kiosk Python environment is a
   hand-vendored folder with no update mechanism (vendor/ holds only requests,
   urllib3, idna, certifi, charset_normalizer) and adding a compiled dependency
   to ~130 laptops' server is an availability risk out of proportion to three
   supervisor accounts that also carry TOTP. PBKDF2-HMAC-SHA256 is native in
   `hashlib` and in .NET's Rfc2898DeriveBytes, and 600k iterations is the OWASP
   2023 recommendation for PBKDF2-SHA256. Honest limitation: PBKDF2 is weaker
   than argon2id against GPU cracking. It is not the only factor — TOTP is
   mandatory and lockout is enforced.

2. TOTP: RFC 6238, HMAC-SHA1, 6 digits, 30 s step, +/-1 step drift window.
   SHA1 is what every authenticator app implements; this is the RFC default and
   HMAC-SHA1 is not affected by SHA1 collision attacks.

3. Secret-at-rest wrapping: Windows DPAPI, machine scope, via ctypes.
   REJECTED AES-GCM from `cryptography`: new dependency (see 1). REJECTED
   user-scope DPAPI: the server runs under a service account and the admin CLI
   runs as an interactive admin; machine scope is the only scope both can open.
   CONSEQUENCE, documented in the deploy note: DPAPI machine-scope blobs do not
   travel between machines. Moving the server to the real host requires
   `admin_cli.py rewrap-export` / `rewrap-import` (provided) or re-enrolling TOTP.
"""

from __future__ import annotations

import base64
import hashlib
import hmac
import os
import struct
import time

# --------------------------------------------------------------------------
# Random
# --------------------------------------------------------------------------

def random_token(n_bytes: int = 32) -> str:
    """URL-safe random token. Used for device tokens and session ids."""
    return base64.urlsafe_b64encode(os.urandom(n_bytes)).rstrip(b"=").decode("ascii")


def sha256_hex(value: str) -> str:
    """Hex SHA-256 of a string. Device tokens, session ids and recovery codes are
    stored only as this digest, never in clear."""
    return hashlib.sha256(value.encode("utf-8")).hexdigest()


def const_eq(a: str, b: str) -> bool:
    """Constant-time string comparison.

    The existing server compares the API key with `==` (server.py:960) while the
    session-token path right below it already uses hmac.compare_digest
    (server.py:65). Everything new uses this.
    """
    return hmac.compare_digest(a or "", b or "")


# --------------------------------------------------------------------------
# Passwords — PBKDF2-HMAC-SHA256
# --------------------------------------------------------------------------

PBKDF2_ITERATIONS = 600_000
PBKDF2_SALT_BYTES = 16
PBKDF2_KEY_BYTES = 32
MIN_PASSWORD_LEN = 12


def hash_password(password: str, *, iterations: int = PBKDF2_ITERATIONS,
                  salt: bytes | None = None) -> tuple[bytes, bytes, int]:
    """Return (salt, hash, iterations)."""
    if salt is None:
        salt = os.urandom(PBKDF2_SALT_BYTES)
    dk = hashlib.pbkdf2_hmac("sha256", password.encode("utf-8"), salt,
                             iterations, dklen=PBKDF2_KEY_BYTES)
    return salt, dk, iterations


def verify_password(password: str, salt: bytes, expected: bytes, iterations: int) -> bool:
    dk = hashlib.pbkdf2_hmac("sha256", password.encode("utf-8"), bytes(salt),
                             int(iterations), dklen=len(expected))
    return hmac.compare_digest(dk, bytes(expected))


def password_problems(password: str) -> list[str]:
    """Minimum policy. Deliberately short: length is the control that matters,
    and TOTP is mandatory on top."""
    out = []
    if len(password or "") < MIN_PASSWORD_LEN:
        out.append(f"must be at least {MIN_PASSWORD_LEN} characters")
    if password and password.strip() != password:
        out.append("must not start or end with whitespace")
    return out


# --------------------------------------------------------------------------
# TOTP — RFC 6238
# --------------------------------------------------------------------------

TOTP_STEP = 30
TOTP_DIGITS = 6
TOTP_DRIFT_STEPS = 1


def totp_new_secret(n_bytes: int = 20) -> str:
    """Base32 secret, 160 bits — the RFC 4226 recommended size for HMAC-SHA1."""
    return base64.b32encode(os.urandom(n_bytes)).decode("ascii").rstrip("=")


def _totp_at(secret_b32: str, counter: int, digits: int = TOTP_DIGITS) -> str:
    pad = "=" * (-len(secret_b32) % 8)
    key = base64.b32decode(secret_b32 + pad, casefold=True)
    msg = struct.pack(">Q", counter)
    digest = hmac.new(key, msg, hashlib.sha1).digest()
    offset = digest[-1] & 0x0F
    code = struct.unpack(">I", digest[offset:offset + 4])[0] & 0x7FFFFFFF
    return str(code % (10 ** digits)).zfill(digits)


def totp_now(secret_b32: str, at: float | None = None) -> str:
    return _totp_at(secret_b32, int((at if at is not None else time.time()) // TOTP_STEP))


def totp_verify(secret_b32: str, code: str, at: float | None = None) -> bool:
    """Constant-time check across the drift window.

    Does NOT implement replay prevention (a code stays valid for its whole
    30 s step). Accepted: the second factor is combined with a password and with
    per-account lockout. Stated plainly rather than overclaimed.
    """
    if not secret_b32 or not code:
        return False
    code = code.strip().replace(" ", "")
    if not code.isdigit() or len(code) != TOTP_DIGITS:
        return False
    now = int((at if at is not None else time.time()) // TOTP_STEP)
    ok = False
    for drift in range(-TOTP_DRIFT_STEPS, TOTP_DRIFT_STEPS + 1):
        # no early exit: keep the comparison count constant
        ok |= hmac.compare_digest(_totp_at(secret_b32, now + drift), code)
    return bool(ok)


def totp_provisioning_uri(secret_b32: str, account: str, issuer: str = "ShiftKiosk") -> str:
    from urllib.parse import quote
    label = quote(f"{issuer}:{account}")
    return (f"otpauth://totp/{label}?secret={secret_b32}&issuer={quote(issuer)}"
            f"&algorithm=SHA1&digits={TOTP_DIGITS}&period={TOTP_STEP}")


def qr_ascii(data: str) -> str:
    """Best-effort ASCII QR for the enrollment screen.

    `qrcode` is not a dependency, so when it is absent we return the URI and the
    secret as text — the admin can type the secret into the authenticator app.
    Never fails the enrollment.
    """
    try:
        import qrcode  # type: ignore
    except Exception:
        return ""
    try:
        qr = qrcode.QRCode(border=1)
        qr.add_data(data)
        qr.make(fit=True)
        rows = qr.get_matrix()
        out = []
        for y in range(0, len(rows), 2):
            line = ""
            for x in range(len(rows[y])):
                top = rows[y][x]
                bot = rows[y + 1][x] if y + 1 < len(rows) else False
                line += "█" if top and bot else "▀" if top else "▄" if bot else " "
            out.append(line)
        return "\n".join(out)
    except Exception:
        return ""


# --------------------------------------------------------------------------
# Recovery codes
# --------------------------------------------------------------------------

def new_recovery_codes(count: int = 10) -> list[str]:
    """Single-use codes, shown once, stored hashed."""
    codes = []
    for _ in range(count):
        raw = base64.b32encode(os.urandom(10)).decode("ascii").rstrip("=").lower()
        codes.append(f"{raw[:5]}-{raw[5:10]}-{raw[10:15]}")
    return codes


def normalise_recovery_code(code: str) -> str:
    return (code or "").strip().lower().replace(" ", "")


# --------------------------------------------------------------------------
# DPAPI machine scope (ctypes, no dependency)
# --------------------------------------------------------------------------

_CRYPTPROTECT_LOCAL_MACHINE = 0x04
_CRYPTPROTECT_UI_FORBIDDEN = 0x01


class _DpapiUnavailable(RuntimeError):
    pass


def _dpapi_blobs():
    import ctypes
    from ctypes import wintypes

    class DATA_BLOB(ctypes.Structure):
        _fields_ = [("cbData", wintypes.DWORD),
                    ("pbData", ctypes.POINTER(ctypes.c_char))]

    crypt32 = ctypes.windll.crypt32
    kernel32 = ctypes.windll.kernel32
    return ctypes, DATA_BLOB, crypt32, kernel32


def dpapi_protect(plaintext: bytes, entropy: bytes = b"ShiftKiosk.sec.v1") -> bytes:
    """Wrap with DPAPI machine scope. Raises _DpapiUnavailable off Windows."""
    try:
        ctypes, DATA_BLOB, crypt32, kernel32 = _dpapi_blobs()
    except Exception as exc:  # pragma: no cover - non-Windows
        raise _DpapiUnavailable(str(exc))

    src = DATA_BLOB(len(plaintext), ctypes.cast(ctypes.create_string_buffer(plaintext),
                                                ctypes.POINTER(ctypes.c_char)))
    ent = DATA_BLOB(len(entropy), ctypes.cast(ctypes.create_string_buffer(entropy),
                                              ctypes.POINTER(ctypes.c_char)))
    out = DATA_BLOB()
    ok = crypt32.CryptProtectData(ctypes.byref(src), None, ctypes.byref(ent), None, None,
                                  _CRYPTPROTECT_LOCAL_MACHINE | _CRYPTPROTECT_UI_FORBIDDEN,
                                  ctypes.byref(out))
    if not ok:
        raise _DpapiUnavailable(f"CryptProtectData failed: {ctypes.GetLastError()}")
    try:
        return ctypes.string_at(out.pbData, out.cbData)
    finally:
        kernel32.LocalFree(out.pbData)


def dpapi_unprotect(blob: bytes, entropy: bytes = b"ShiftKiosk.sec.v1") -> bytes:
    try:
        ctypes, DATA_BLOB, crypt32, kernel32 = _dpapi_blobs()
    except Exception as exc:  # pragma: no cover - non-Windows
        raise _DpapiUnavailable(str(exc))

    src = DATA_BLOB(len(blob), ctypes.cast(ctypes.create_string_buffer(bytes(blob)),
                                           ctypes.POINTER(ctypes.c_char)))
    ent = DATA_BLOB(len(entropy), ctypes.cast(ctypes.create_string_buffer(entropy),
                                              ctypes.POINTER(ctypes.c_char)))
    out = DATA_BLOB()
    ok = crypt32.CryptUnprotectData(ctypes.byref(src), None, ctypes.byref(ent), None, None,
                                    _CRYPTPROTECT_UI_FORBIDDEN, ctypes.byref(out))
    if not ok:
        raise _DpapiUnavailable(f"CryptUnprotectData failed: {ctypes.GetLastError()}")
    try:
        return ctypes.string_at(out.pbData, out.cbData)
    finally:
        kernel32.LocalFree(out.pbData)


def dpapi_available() -> bool:
    try:
        return dpapi_unprotect(dpapi_protect(b"probe")) == b"probe"
    except Exception:
        return False
