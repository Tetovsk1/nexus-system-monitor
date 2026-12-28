"""Assinatura Ed25519 (RFC 8032) para o manifesto de atualizações do Nexus.

Implementação em Python puro (sem dependências externas) para a app poder
verificar a assinatura do manifesto/update.zip antes de pedir elevação ao
helper de atualização. O mesmo ficheiro tem uma CLI para gerar chaves e
assinar manifestos no PC de publicação.

Formato assinado (texto UTF-8):
    nexus-update-v1
    <version>
    <sha256-do-zip-em-minúsculas>

Uso CLI:
    python nexus_update_crypto.py generate-key
    python nexus_update_crypto.py public-key <seed-hex>
    python nexus_update_crypto.py sign <seed-hex> <version> <sha256>
    python nexus_update_crypto.py verify <public-key-hex> <signature-hex> <version> <sha256>
"""
from __future__ import annotations

import hashlib
import sys

P = 2 ** 255 - 19
L = 2 ** 252 + 27742317777372353535851937790883648493
D = (-121665 * pow(121666, P - 2, P)) % P
I = pow(2, (P - 1) // 4, P)


def update_signing_payload(version, sha256):
    """Mensagem canónica assinada no manifesto de update."""
    version = str(version or "").strip()
    digest = str(sha256 or "").strip().lower()
    return f"nexus-update-v1\n{version}\n{digest}".encode("utf-8")


def _xrecover(y):
    xx = (y * y - 1) * pow(D * y * y + 1, P - 2, P) % P
    x = pow(xx, (P + 3) // 8, P)
    if (x * x - xx) % P != 0:
        x = (x * I) % P
    if x % 2 != 0:
        x = P - x
    return x


_BY = 4 * pow(5, P - 2, P) % P
_BX = _xrecover(_BY)
_B = (_BX, _BY)
_IDENTITY = (0, 1)


def _edwards(p1, p2):
    x1, y1 = p1
    x2, y2 = p2
    k = D * x1 * x2 * y1 * y2 % P
    x3 = (x1 * y2 + x2 * y1) * pow(1 + k, P - 2, P) % P
    y3 = (y1 * y2 + x1 * x2) * pow(1 - k, P - 2, P) % P
    return (x3, y3)


def _scalarmult(point, exponent):
    if exponent == 0:
        return _IDENTITY
    half = _scalarmult(point, exponent >> 1)
    result = _edwards(half, half)
    if exponent & 1:
        result = _edwards(result, point)
    return result


def _encodepoint(point):
    x, y = point
    value = y | ((x & 1) << 255)
    return value.to_bytes(32, "little")


def _decodepoint(raw):
    if len(raw) != 32:
        raise ValueError("ponto Ed25519 inválido")
    value = int.from_bytes(raw, "little")
    y = value & ((1 << 255) - 1)
    if y >= P:
        raise ValueError("ponto Ed25519 fora do corpo")
    x = _xrecover(y)
    if (x & 1) != (value >> 255):
        x = P - x
    if (x * x - (y * y - 1) * pow(D * y * y + 1, P - 2, P)) % P != 0:
        raise ValueError("ponto Ed25519 não pertence à curva")
    return (x, y)


def _clamped_scalar(seed):
    digest = bytearray(hashlib.sha512(seed).digest())
    digest[0] &= 248
    digest[31] &= 127
    digest[31] |= 64
    return int.from_bytes(digest[:32], "little"), bytes(digest[32:])


def public_key_from_seed(seed):
    """Devolve a chave pública (32 bytes) a partir da seed privada (32 bytes)."""
    if len(seed) != 32:
        raise ValueError("a seed Ed25519 tem de ter 32 bytes")
    scalar, _prefix = _clamped_scalar(seed)
    return _encodepoint(_scalarmult(_B, scalar))


def sign(message, seed):
    """Assina `message` (bytes) e devolve a assinatura de 64 bytes."""
    if len(seed) != 32:
        raise ValueError("a seed Ed25519 tem de ter 32 bytes")
    scalar, prefix = _clamped_scalar(seed)
    public = _encodepoint(_scalarmult(_B, scalar))
    r = int.from_bytes(hashlib.sha512(prefix + message).digest(), "little") % L
    encoded_r = _encodepoint(_scalarmult(_B, r))
    k = int.from_bytes(hashlib.sha512(encoded_r + public + message).digest(), "little") % L
    s = (r + k * scalar) % L
    return encoded_r + s.to_bytes(32, "little")


def verify(message, signature, public_key):
    """True se a assinatura (64 bytes) corresponder à mensagem e chave pública."""
    if len(signature) != 64 or len(public_key) != 32:
        return False
    try:
        r_point = _decodepoint(signature[:32])
        a_point = _decodepoint(public_key)
    except ValueError:
        return False
    s = int.from_bytes(signature[32:], "little")
    if s >= L:
        return False
    k = int.from_bytes(hashlib.sha512(signature[:32] + public_key + message).digest(), "little") % L
    left = _scalarmult(_B, s)
    right = _edwards(r_point, _scalarmult(a_point, k))
    return hashlib.sha256(_encodepoint(left)).digest() == hashlib.sha256(_encodepoint(right)).digest()


def verify_hex(message, signature_hex, public_key_hex):
    try:
        signature = bytes.fromhex(str(signature_hex or "").strip())
        public_key = bytes.fromhex(str(public_key_hex or "").strip())
    except ValueError:
        return False
    return verify(message, signature, public_key)


def generate_keypair():
    """Gera (seed_hex, public_key_hex) usando aleatoriedade do sistema."""
    import secrets
    seed = secrets.token_bytes(32)
    return seed.hex(), public_key_from_seed(seed).hex()


def _main(argv):
    if len(argv) >= 2 and argv[1] == "generate-key":
        seed, public = generate_keypair()
        print(f"seed={seed}")
        print(f"public={public}")
        return 0
    if len(argv) == 3 and argv[1] == "public-key":
        seed = bytes.fromhex(argv[2])
        print(public_key_from_seed(seed).hex())
        return 0
    if len(argv) == 5 and argv[1] == "sign":
        seed = bytes.fromhex(argv[2])
        message = update_signing_payload(argv[3], argv[4])
        print(sign(message, seed).hex())
        return 0
    if len(argv) == 6 and argv[1] == "verify":
        ok = verify_hex(update_signing_payload(argv[4], argv[5]), argv[3], argv[2])
        print("ok" if ok else "invalid")
        return 0 if ok else 1
    print(__doc__)
    return 2


if __name__ == "__main__":
    raise SystemExit(_main(sys.argv))
