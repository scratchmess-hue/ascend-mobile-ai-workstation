"""Authorized Key-Supplied Cryptography & CyberChef-Style Defensive DFIR Decoder Workbench.

Leverages ARMv8 hardware AES/PMULL/SHA2 instructions via cryptography 50.0.2 for authorized
encrypt/decrypt (AES-256-GCM, ChaCha20-Poly1305), plus read-only JWT & X.509 PEM inspection,
password-supplied PDF decryption, and standard encoding/compression decoders.
"""

from __future__ import annotations

import base64
import gzip
import hashlib
import io
import json
import os
import time
import urllib.parse
import zlib
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from cryptography import x509
from cryptography.hazmat.primitives import hashes
from cryptography.hazmat.primitives.ciphers.aead import AESGCM, ChaCha20Poly1305
from cryptography.hazmat.primitives.kdf.pbkdf2 import PBKDF2HMAC
from pypdf import PdfReader, PdfWriter

from dfir_studio.editor import DERIVED_DIR, _resolve_allowed_path, record_audit_entry


ENVELOPE_MAGIC = b"PDFIR1"  # 6B magic | 1B alg (1=AES-256-GCM, 2=ChaCha20) | 16B salt | 12B nonce | ciphertext+tag


def _derive_key(passphrase: str, salt: bytes) -> bytes:
    kdf = PBKDF2HMAC(algorithm=hashes.SHA256(), length=32, salt=salt, iterations=200_000)
    return kdf.derive(passphrase.encode("utf-8"))


def encrypt_bytes(plaintext: bytes, passphrase: str, algorithm: str = "aes-256-gcm") -> dict[str, Any]:
    """Encrypt bytes with user-supplied passphrase using hardware-accelerated AES-256-GCM or ChaCha20-Poly1305."""
    if not passphrase:
        raise ValueError("Passphrase is required")
    t0 = time.perf_counter()
    salt = os.urandom(16)
    nonce = os.urandom(12)
    key = _derive_key(passphrase, salt)
    alg_low = algorithm.lower()
    if alg_low in ("aes-256-gcm", "aes"):
        alg_id = 1
        ct = AESGCM(key).encrypt(nonce, plaintext, ENVELOPE_MAGIC)
        alg_label = "AES-256-GCM (ARMv8 Hardware AES)"
    elif alg_low in ("chacha20-poly1305", "chacha20"):
        alg_id = 2
        ct = ChaCha20Poly1305(key).encrypt(nonce, plaintext, ENVELOPE_MAGIC)
        alg_label = "ChaCha20-Poly1305"
    else:
        raise ValueError(f"Unsupported algorithm: {algorithm}")

    blob = ENVELOPE_MAGIC + bytes([alg_id]) + salt + nonce + ct
    elapsed_ms = round((time.perf_counter() - t0) * 1000.0, 2)
    return {
        "algorithm": alg_label,
        "plaintext_bytes": len(plaintext),
        "ciphertext_bytes": len(blob),
        "envelope_b64": base64.b64encode(blob).decode("ascii"),
        "envelope_bytes": blob,
        "elapsed_ms": elapsed_ms,
    }


def decrypt_bytes(envelope: bytes, passphrase: str) -> dict[str, Any]:
    """Decrypt a PDFIR1 authenticated envelope with the authorized passphrase."""
    if not passphrase:
        raise ValueError("Passphrase is required")
    if len(envelope) < 6 + 1 + 16 + 12 + 16 or not envelope.startswith(ENVELOPE_MAGIC):
        raise ValueError("Not a valid PDFIR1 encrypted envelope")
    t0 = time.perf_counter()
    alg_id = envelope[6]
    salt = envelope[7:23]
    nonce = envelope[23:35]
    ct = envelope[35:]
    key = _derive_key(passphrase, salt)

    if alg_id == 1:
        pt = AESGCM(key).decrypt(nonce, ct, ENVELOPE_MAGIC)
        alg_label = "AES-256-GCM"
    elif alg_id == 2:
        pt = ChaCha20Poly1305(key).decrypt(nonce, ct, ENVELOPE_MAGIC)
        alg_label = "ChaCha20-Poly1305"
    else:
        raise ValueError(f"Unknown algorithm id: {alg_id}")

    elapsed_ms = round((time.perf_counter() - t0) * 1000.0, 2)
    return {
        "algorithm": alg_label,
        "plaintext_bytes": len(pt),
        "plaintext_utf8": pt.decode("utf-8", errors="replace"),
        "plaintext_raw": pt,
        "sha256": hashlib.sha256(pt).hexdigest(),
        "elapsed_ms": elapsed_ms,
    }


def run_decoder_transform(operation: str, text_input: str, key: str = "") -> dict[str, Any]:
    """CyberChef-style defensive encoding, compression, known-key XOR, and multi-hash utility."""
    op = operation.lower().strip()
    raw = text_input.encode("utf-8")

    if op == "b64_encode":
        out = base64.b64encode(raw).decode("ascii")
    elif op == "b64_decode":
        cleaned = "".join(text_input.split())
        padded = cleaned + "=" * (-len(cleaned) % 4)
        dec = base64.b64decode(padded, validate=False)
        out = dec.decode("utf-8", errors="replace")
    elif op == "hex_encode":
        out = raw.hex()
    elif op == "hex_decode":
        dec = bytes.fromhex("".join(text_input.split()))
        out = dec.decode("utf-8", errors="replace")
    elif op == "url_encode":
        out = urllib.parse.quote(text_input, safe="")
    elif op == "url_decode":
        out = urllib.parse.unquote(text_input)
    elif op == "zlib_decompress_hex":
        dec = zlib.decompress(bytes.fromhex("".join(text_input.split())))
        out = dec.decode("utf-8", errors="replace")
    elif op == "gzip_decompress_b64":
        dec = gzip.decompress(base64.b64decode("".join(text_input.split())))
        out = dec.decode("utf-8", errors="replace")
    elif op == "xor_known_key":
        if not key:
            raise ValueError("Provide a known XOR key (ASCII or 0x.. hex)")
        kb = bytes.fromhex(key[2:]) if key.startswith(("0x", "0X")) else key.encode("utf-8")
        # Accept hex input if prefixed with 0x, else UTF-8 bytes
        src_b = bytes.fromhex("".join(text_input[2:].split())) if text_input.startswith(("0x", "0X")) else raw
        xored = bytes(b ^ kb[i % len(kb)] for i, b in enumerate(src_b))
        return {
            "operation": op,
            "output_text": xored.decode("utf-8", errors="replace"),
            "output_hex": xored.hex(),
            "length": len(xored),
        }
    elif op == "multi_hash":
        return {
            "operation": op,
            "hashes": {
                "sha256": hashlib.sha256(raw).hexdigest(),
                "sha512": hashlib.sha512(raw).hexdigest(),
                "blake2b": hashlib.blake2b(raw).hexdigest(),
                "md5": hashlib.md5(raw).hexdigest(),
                "crc32": f"{zlib.crc32(raw) & 0xFFFFFFFF:08x}",
            },
            "length": len(raw),
        }
    else:
        raise ValueError(f"Unsupported transform: {operation}")

    return {"operation": op, "output_text": out, "length": len(out)}


def inspect_jwt(token: str) -> dict[str, Any]:
    """Read-only JWT header/payload decoder with expiration & algorithm hygiene checks."""
    parts = token.strip().split(".")
    if len(parts) < 2:
        raise ValueError("Invalid JWT (expected header.payload[.signature])")

    def _b64u_json(seg: str) -> Any:
        padded = seg + "=" * (-len(seg) % 4)
        return json.loads(base64.urlsafe_b64decode(padded).decode("utf-8"))

    header = _b64u_json(parts[0])
    payload = _b64u_json(parts[1])
    now = time.time()
    warnings: list[str] = []
    if str(header.get("alg", "")).lower() == "none":
        warnings.append("Insecure JWT algorithm: alg=none (unsigned token!)")

    timestamps: dict[str, str] = {}
    for k in ("iat", "nbf", "exp"):
        if isinstance(payload.get(k), (int, float)):
            ts = float(payload[k])
            timestamps[k] = datetime.fromtimestamp(ts, tz=timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
            if k == "exp" and ts < now:
                warnings.append(f"Token is EXPIRED (exp={timestamps[k]})")

    return {
        "header": header,
        "payload": payload,
        "has_signature": len(parts) >= 3 and bool(parts[2]),
        "timestamps_utc": timestamps,
        "warnings": warnings,
    }


def inspect_x509_pem(pem_text: str) -> dict[str, Any]:
    """Parse an X.509 PEM certificate and report subject, issuer, SANs, validity, key size, and SHA-256 fingerprint."""
    cert = x509.load_pem_x509_certificate(pem_text.strip().encode("utf-8"))
    pub = cert.public_key()
    key_size = getattr(pub, "key_size", None)
    sans: list[str] = []
    try:
        ext = cert.extensions.get_extension_for_class(x509.SubjectAlternativeName)
        sans = [str(v) for v in ext.value.get_values_for_type(x509.DNSName)]
    except x509.ExtensionNotFound:
        pass

    return {
        "subject": cert.subject.rfc4514_string(),
        "issuer": cert.issuer.rfc4514_string(),
        "serial_hex": hex(cert.serial_number),
        "not_valid_before_utc": cert.not_valid_before_utc.strftime("%Y-%m-%dT%H:%M:%SZ"),
        "not_valid_after_utc": cert.not_valid_after_utc.strftime("%Y-%m-%dT%H:%M:%SZ"),
        "public_key_type": type(pub).__name__,
        "public_key_bits": key_size,
        "san_dns": sans[:30],
        "sha256_fingerprint": cert.fingerprint(hashes.SHA256()).hex(),
    }


def decrypt_pdf_authorized(file_path: str | Path, password: str) -> dict[str, Any]:
    """Decrypt a password-protected PDF using the user-supplied authorized password into a derived copy."""
    src = _resolve_allowed_path(file_path)
    src_sha = hashlib.sha256(src.read_bytes()).hexdigest()
    reader = PdfReader(str(src))
    if reader.is_encrypted:
        ok = reader.decrypt(password)
        if not ok:
            raise ValueError("Incorrect PDF password")

    writer = PdfWriter()
    for page in reader.pages:
        writer.add_page(page)
    buf = io.BytesIO()
    writer.write(buf)
    out_bytes = buf.getvalue()

    ts = int(time.time() * 1000) % 1_000_000
    dest = DERIVED_DIR / f"{src.stem}_decrypted_{ts}.pdf"
    dest.write_bytes(out_bytes)
    dest_sha = hashlib.sha256(out_bytes).hexdigest()

    audit = record_audit_entry(
        action="pdf_authorized_decrypt",
        source_path=src,
        source_sha256=src_sha,
        derived_path=dest,
        derived_sha256=dest_sha,
        details={"pages": len(reader.pages)},
    )
    return {
        "derived_file": str(dest),
        "derived_filename": dest.name,
        "download_url": f"/api/editor/download/{dest.name}",
        "pages": len(reader.pages),
        "source_sha256": src_sha,
        "derived_sha256": dest_sha,
        "audit": audit,
    }
