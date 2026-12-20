from __future__ import annotations


class BuaaRecError(Exception):
    """所有应用错误的基类。"""


class ConfigError(BuaaRecError):
    """配置缺失或非法。"""


class SessionError(BuaaRecError):
    """会话文件无法读取或格式错误。"""


class SchemaError(BuaaRecError):
    """JSON 结构或版本不符。"""


class PackageError(BuaaRecError):
    """Lecture Package 路径或结构非法。"""


class ResolverError(BuaaRecError):
    """无法解析出媒体地址。"""


class NotConfigured(BuaaRecError):
    """所需适配器/端点尚未配置。"""


class DownloadError(BuaaRecError):
    """下载失败或校验不通过。"""


class DownloadCancelled(DownloadError):
    """用户主动取消下载。"""


class VerificationError(BuaaRecError):
    """产物与 manifest 不一致。"""
