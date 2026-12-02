"""编码探测与解码。

修复 D-07：原实现末尾写作 ``float(best.percent_chaos or 0) and 0.5``，
结果是 chaos 为 0 时返回 0.0、非 0 时返回 0.5，置信度与实际情况反相关。
现在返回 ``1 - chaos`` 并夹在 [0.3, 0.7]，因为走到这条分支说明
utf-8 / gb18030 / big5 都已失败，不该给高置信度。
"""

from __future__ import annotations

from ..exceptions import EncodingError

BOM_UTF8 = b"\xef\xbb\xbf"

# 顺序即优先级。gb18030 覆盖 GBK/GB2312，放在 utf-8 之后。
_CANDIDATES: tuple[tuple[str, float], ...] = (
    ("utf-8", 1.0),
    ("gb18030", 0.75),
    ("big5", 0.6),
)


def detect_encoding(raw: bytes) -> tuple[str, float]:
    """返回 ``(encoding, confidence)``。空输入按 utf-8 处理。"""
    if not raw:
        return "utf-8", 1.0
    if raw.startswith(BOM_UTF8):
        return "utf-8-sig", 1.0

    for enc, conf in _CANDIDATES:
        try:
            raw.decode(enc)
            return enc, conf
        except UnicodeDecodeError:
            continue

    try:
        from charset_normalizer import from_bytes

        best = from_bytes(raw).best()
        if best and best.encoding:
            chaos = float(best.percent_chaos or 1.0)
            # chaos 越低越可信；这段兜底只给中等置信度
            return best.encoding, round(max(0.3, min(0.7, 1.0 - chaos)), 2)
    except ImportError:
        pass
    except Exception:  # noqa: BLE001 - 探测失败不应让整批任务崩掉
        pass

    # 最后的兜底：latin-1 不会解码失败，但几乎肯定是错的
    return "latin-1", 0.2


def decode_bytes(raw: bytes, encoding: str | None = None) -> tuple[str, str, float]:
    """解码。``encoding`` 为空时自动探测。返回 ``(text, encoding, confidence)``。"""
    if encoding:
        try:
            return raw.decode(encoding), encoding, 1.0
        except (UnicodeDecodeError, LookupError) as exc:
            raise EncodingError(
                f"按指定编码 {encoding} 解码失败",
                hint="去掉 --encoding 让工具自动探测，或改用 gb18030 / utf-8-sig",
            ) from exc

    enc, conf = detect_encoding(raw)
    try:
        return raw.decode(enc), enc, conf
    except UnicodeDecodeError:
        return raw.decode("latin-1", errors="replace"), "latin-1", 0.2


__all__ = ["BOM_UTF8", "detect_encoding", "decode_bytes"]
