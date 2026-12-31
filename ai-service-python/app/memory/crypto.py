import hashlib
import os

from cryptography.hazmat.primitives.ciphers.aead import AESGCM

_AAD = b"shopmind-memory"
_NONCE_SIZE = 12


class MemoryCipher:
    """敏感记忆字段 AES-GCM 加解密；密钥来自环境变量（MEMORY_ENCRYPTION_KEY）。"""

    def __init__(self, secret: str) -> None:
        if not secret:
            raise ValueError("记忆加密密钥未配置")
        # 允许任意长度密钥字符串，统一派生为 256-bit AES key
        self._key = hashlib.sha256(secret.encode("utf-8")).digest()

    def encrypt(self, plaintext: str) -> bytes:
        nonce = os.urandom(_NONCE_SIZE)
        ciphertext = AESGCM(self._key).encrypt(nonce, plaintext.encode("utf-8"), _AAD)
        return nonce + ciphertext

    def decrypt(self, blob: bytes) -> str:
        if not blob or len(blob) <= _NONCE_SIZE:
            raise ValueError("密文格式非法")
        nonce, ciphertext = blob[:_NONCE_SIZE], blob[_NONCE_SIZE:]
        plaintext = AESGCM(self._key).decrypt(nonce, ciphertext, _AAD)
        return plaintext.decode("utf-8")
