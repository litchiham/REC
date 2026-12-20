"""智学北航（spoc.buaa.edu.cn）请求参数加解密。

前端实现位于 `/spocnew/js/app.df84480e.js`：AES-128-CBC + ZeroPadding，
key/iv 为前端硬编码常量。这里只复现协议，不涉及任何用户凭据。
"""

from __future__ import annotations

import base64

from cryptography.hazmat.primitives.ciphers import Cipher, algorithms, modes

_KEY = b"inco12345678ocni"
_IV = b"ocni12345678inco"
_BLOCK = 16


def _pad_zero(data: bytes) -> bytes:
    remainder = len(data) % _BLOCK
    if remainder == 0:
        return data
    return data + b"\x00" * (_BLOCK - remainder)


def aes_encrypt(text: str) -> str:
    """加密成 SPOC 接口要求的 Base64 `param`。空字符串返回空字符串。"""
    if not text:
        return ""
    data = _pad_zero(text.encode("utf-8"))
    encryptor = Cipher(algorithms.AES(_KEY), modes.CBC(_IV)).encryptor()
    ciphertext = encryptor.update(data) + encryptor.finalize()
    return base64.b64encode(ciphertext).decode("ascii")


def aes_decrypt(value: str) -> str:
    """解密 SPOC 的 Base64 `param`；仅用于诊断与测试。"""
    if not value:
        return ""
    raw = base64.b64decode(value, validate=True)
    if not raw or len(raw) % _BLOCK:
        raise ValueError("SPOC param 长度不是 AES 块大小的整数倍")
    decryptor = Cipher(algorithms.AES(_KEY), modes.CBC(_IV)).decryptor()
    plain = decryptor.update(raw) + decryptor.finalize()
    return plain.rstrip(b"\x00").decode("utf-8")
