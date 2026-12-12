"""性能テスト：動いているツールの CPU の使用率を測る（NF-PF-05・03 の PT-01）。

本体には手を入れず、外からプロセスの CPU 時間を読む。ツールは別に起動しておく
（uv run python -m bt_game_audio_receiver）。管理者で動く切り替え係も、あれば合わせて数える。

使い方：uv run --with psutil==7.2.2 python -X utf8 scripts/perf_cpu.py [秒（既定 60）] [間隔（既定 5）]

使用率は「PC 全体に対する割合」（タスク マネージャーの「詳細」と同じ。論理プロセッサーの数で割る）。
"""

import sys
import time

import psutil


def find_targets() -> list[psutil.Process]:
    """ツールの本体（python -m bt_game_audio_receiver）と、その子（切り替え係など）。"""
    found: list[psutil.Process] = []
    for p in psutil.process_iter(["name", "cmdline"]):
        cmd = " ".join(p.info["cmdline"] or [])
        # python だけ（起動に使った uv・シェルの記録の文字列にも同じ名前が出るため）
        is_python = (p.info["name"] or "").lower().startswith("python")
        if is_python and "bt_game_audio_receiver" in cmd and "perf_cpu" not in cmd:
            found.append(p)
    return found


def cpu_seconds(procs: list[psutil.Process]) -> float:
    total = 0.0
    for p in procs:
        try:
            t = p.cpu_times()
            total += t.user + t.system
        except psutil.NoSuchProcess, psutil.AccessDenied:
            pass  # 終わった・管理者のプロセスで読めない
    return total


def main() -> None:
    seconds = float(sys.argv[1]) if len(sys.argv) > 1 else 60.0
    interval = float(sys.argv[2]) if len(sys.argv) > 2 else 5.0
    cores = psutil.cpu_count() or 1
    procs = find_targets()
    if not procs:
        sys.exit("ツールのプロセスが見つかりません。先に起動してください")
    print(f"対象：{[(p.pid, p.name()) for p in procs]}・論理プロセッサー {cores}", flush=True)
    samples: list[float] = []
    start = last_t = time.monotonic()
    last_c = cpu_seconds(procs)
    while time.monotonic() - start < seconds:
        time.sleep(interval)
        now, c = time.monotonic(), cpu_seconds(procs)
        pct = (c - last_c) / (now - last_t) / cores * 100
        samples.append(pct)
        print(f"{time.strftime('%H:%M:%S')}  {pct:6.2f}%", flush=True)
        last_t, last_c = now, c
    avg = sum(samples) / len(samples)
    print(f"平均 {avg:.2f}%・最大 {max(samples):.2f}%（{len(samples)} 回）", flush=True)


if __name__ == "__main__":
    main()
