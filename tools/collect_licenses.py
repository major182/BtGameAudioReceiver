"""配布版の License.txt を作る（06 基本設計書の4.1。Issue #75）。

使い方：uv run python tools/collect_licenses.py <出力のファイル> <版>

本体が使う部品（開発の道具を除く）を `uv export` で取り出し、それぞれの版・ライセンスの種類・
ライセンスの文を、入っている dist-info から集める。部品の名前や版を手で書かないので、
uv.lock の版が上がってもそのまま動く。ライセンスの文が見つからない部品があれば止まる
（載せ漏れに気づくため）。

dist-info に文がない・足りない部品は、packaging/licenses/ の原本で補う（EXTRA_FILES）。
配布物に入っていても使っていないもの（PyAV に同梱の動画のエンコーダーなど）は
載せない（利用者の決定）。
"""

import importlib.metadata as metadata
import re
import subprocess
import sys
from dataclasses import dataclass
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
LICENSES = ROOT / "packaging" / "licenses"

# Qt（PySide6）の dist-info には商用版の案内しか入っていないので、LGPL 3 の全文を添える。
# LGPL 3 は GPL 3 に許可を足す形の文なので、GPL 3 の全文も一緒に要る
_QT = [LICENSES / "LGPL-3.0.txt", LICENSES / "GPL-3.0.txt"]
EXTRA_FILES: dict[str, list[Path]] = {
    "pyside6": _QT,
    "pyside6-addons": _QT,
    "pyside6-essentials": _QT,
    "pyside6-pdf": _QT,
    "pyside6-webengine": _QT,
    "shiboken6": _QT,
    "pyserial": [LICENSES / "pyserial.txt"],  # dist-info に文が入っていない
}
# dist-info の中の、商用版の案内など載せないファイル
SKIP_FILES = {"LicenseRef-Qt-Commercial.txt"}
# 部品の dist-info のほかに、配布物に入っていて使っているもの
OTHERS: list[tuple[str, str, list[Path]]] = [
    ("FFmpeg（PyAV に同梱。SBC の変換に使う）", "LGPL-3.0-or-later", _QT),
    ("PortAudio（sounddevice に同梱。音の出力に使う）", "MIT", [LICENSES / "PortAudio.txt"]),
    (
        "libusb（libusb-package に同梱。USB の通信に使う）",
        "LGPL-2.1-or-later（全文は libusb1 の項）",
        [],
    ),
]
_LICENSE_NAME = re.compile(r"^(LICEN[CS]E|COPYING|NOTICE)", re.IGNORECASE)


@dataclass(frozen=True)
class Part:
    """License.txt の1項目。"""

    name: str
    kind: str
    files: list[Path]


def runtime_names(exported: str) -> list[str]:
    """`uv export` の出力（requirements の形式）から、部品の名前を取り出す。"""
    names = []
    for line in exported.splitlines():
        m = re.match(r"^([A-Za-z0-9._-]+)==", line)
        if m:
            names.append(m.group(1).lower())
    return names


def is_license_file(relpath: str) -> bool:
    """dist-info の中のライセンスの文のファイルかどうか（作者の一覧などは除く）。"""
    name = relpath.replace("\\", "/").split("/")[-1]
    if name in SKIP_FILES:
        return False
    in_licenses = "/licenses/" in relpath.replace("\\", "/")
    return (in_licenses and not name.upper().startswith("AUTHORS")) or bool(
        _LICENSE_NAME.match(name)
    )


def kind_of(meta: metadata.PackageMetadata) -> str:
    """ライセンスの種類。新しい書き方（License-Expression）を先に見る。"""
    expression = meta.get("License-Expression")
    if expression:
        return str(expression)
    old = (meta.get("License") or "").strip()
    return old if old and "\n" not in old and len(old) <= 40 else "本文を参照"


def part_of(name: str) -> Part:
    dist = metadata.distribution(name)
    files = [
        Path(str(dist.locate_file(f)))
        for f in (dist.files or [])
        if ".dist-info" in str(f) and is_license_file(str(f))
    ]
    files += EXTRA_FILES.get(name, [])
    if not files:
        raise SystemExit(
            f"失敗：ライセンスの文が見つかりません：{name}（EXTRA_FILES で補ってください）"
        )
    return Part(f"{dist.metadata['Name']} {dist.version}", kind_of(dist.metadata), files)


def render(version: str, parts: list[Part]) -> str:
    lines = [f"BtGameAudioReceiver {version} が使っているソフトのライセンス", ""]
    lines += [f"- {p.name}：{p.kind}" for p in parts]
    shown: dict[Path, str] = {}
    for p in parts:
        for f in p.files:
            # Qt の各部品と FFmpeg は同じ LGPL 3・GPL 3 を使う。同じ文は最初の1回だけ載せる
            if f in shown:
                lines += ["", f"{p.name}（{f.name}）：全文は「{shown[f]}」の項と同じ"]
                continue
            shown[f] = p.name
            lines += ["", "=" * 72, f"{p.name}（{f.name}）", "=" * 72]
            lines.append(f.read_text(encoding="utf-8", errors="replace").rstrip())
    return "\n".join(lines) + "\n"


def collect() -> list[Part]:
    exported = subprocess.run(
        ["uv", "export", "--no-dev", "--no-hashes", "--no-emit-project", "-q"],
        capture_output=True,
        text=True,
        check=True,
        cwd=ROOT,
    ).stdout
    python = Path(sys.base_prefix) / "LICENSE.txt"
    parts = [Part(f"Python {sys.version.split()[0]}", "PSF-2.0", [python])]
    parts += [part_of(n) for n in runtime_names(exported)]
    parts += [Part(n, k, fs) for n, k, fs in OTHERS]
    for p in parts:
        for f in p.files:
            if not f.is_file():
                raise SystemExit(f"失敗：ライセンスの文がありません：{f}")
    return parts


def main(argv: list[str]) -> int:  # pragma: no cover  配布版を作るときに動かす
    out, version = Path(argv[0]), argv[1]
    text = render(version, collect()).replace("\n", "\r\n")  # メモ帳で読みやすいよう CRLF
    out.write_text(text, encoding="utf-8-sig", newline="")  # BOM つき
    return 0


if __name__ == "__main__":  # pragma: no cover
    sys.exit(main(sys.argv[1:]))
