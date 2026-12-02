"""压缩包安全检查（针对 xlsx/xlsm 这类 ZIP 容器）。

不检查的后果：一个 100 KB 的 xlsx 可以解压出几十 GB，把进程内存打满。
这里在打开工作簿**之前**读 ZIP 中央目录，拒绝异常体积与异常压缩比。

阈值可以调，但默认值按"正常 Excel 文件"的分布设定：
- 单个 xlsx 解压后很少超过 200 MB
- 正常压缩比在 2~20 之间，超过 100 基本可判定为炸弹
"""

from __future__ import annotations

import zipfile
from pathlib import Path

from ..exceptions import UnsafeArchiveError

MAX_UNCOMPRESSED_BYTES = 200 * 1024 * 1024  # 200 MB
MAX_SINGLE_ENTRY_BYTES = 100 * 1024 * 1024  # 100 MB
MAX_COMPRESSION_RATIO = 100
MAX_ENTRIES = 2000


def check_zip_archive(
    path: str | Path,
    *,
    max_uncompressed: int = MAX_UNCOMPRESSED_BYTES,
    max_entry: int = MAX_SINGLE_ENTRY_BYTES,
    max_ratio: int = MAX_COMPRESSION_RATIO,
    max_entries: int = MAX_ENTRIES,
) -> dict[str, int]:
    """检查 ZIP 容器。通过则返回统计，不通过抛 ``UnsafeArchiveError``。"""
    p = Path(path)
    try:
        with zipfile.ZipFile(p) as zf:
            infos = zf.infolist()
    except zipfile.BadZipFile as exc:
        raise UnsafeArchiveError(
            f"文件不是合法的 ZIP 容器（{p.name}）",
            hint="确认扩展名与实际格式一致；损坏的文件请用 Excel 重新另存",
        ) from exc

    if len(infos) > max_entries:
        raise UnsafeArchiveError(
            f"ZIP 条目数 {len(infos)} 超过上限 {max_entries}",
            hint="正常 Excel 文件条目数远小于此值，该文件可能是构造的压缩炸弹",
        )

    total_uncompressed = 0
    total_compressed = 0
    for info in infos:
        if info.file_size > max_entry:
            raise UnsafeArchiveError(
                f"压缩包内单个条目解压后 {info.file_size} 字节，超过上限 {max_entry}",
                details={"entry": info.filename, "size": info.file_size},
            )
        total_uncompressed += info.file_size
        total_compressed += info.compress_size

    if total_uncompressed > max_uncompressed:
        raise UnsafeArchiveError(
            f"解压后总大小 {total_uncompressed} 字节，超过上限 {max_uncompressed}",
            hint="拆分文件或先用 Excel 另存为 CSV",
        )

    compressed = max(total_compressed, 1)
    ratio = total_uncompressed / compressed
    if ratio > max_ratio:
        raise UnsafeArchiveError(
            f"压缩比 {ratio:.0f}:1 超过上限 {max_ratio}:1，疑似压缩炸弹",
            details={"uncompressed": total_uncompressed, "compressed": total_compressed},
        )

    return {
        "entries": len(infos),
        "uncompressed_bytes": total_uncompressed,
        "compressed_bytes": total_compressed,
        "ratio": int(ratio),
    }


__all__ = [
    "MAX_UNCOMPRESSED_BYTES",
    "MAX_SINGLE_ENTRY_BYTES",
    "MAX_COMPRESSION_RATIO",
    "MAX_ENTRIES",
    "check_zip_archive",
]
