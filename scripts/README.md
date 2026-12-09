# 調査用のスクリプト

[05 調査報告書](../docs/05_investigation-report.md) の試験（T-8〜T-13）で使ったスクリプトです。
方式1（Windows の標準の受信の仕組み）は不採用になったため、本体では使いません。
報告書の結果を再現・確認するための記録として残しています。

| ファイル | 試験 | 内容 |
|---|---|---|
| `diag_watch.py` | T-8 | 周りの Bluetooth の機器と、その状態の変化を記録する |
| `diag_enable_service.py` | T-10 | 機器の機能（A2DP ソース）を有効にする Windows の関数を呼ぶ |
| `diag_sdp_lookup.py` | T-12・T-13 | 機器の機能の一覧（SDP）を問い合わせ、レジストリの形式（.reg）に直す |
| `diag_pair.py` | T-9・T-11・T-13 | ゲーム機がつないできた間に、PC からペアリングと機能の登録を進める |

## 動かし方

本体の依存（技術選定書）には含めていないため、実行のときに Windows の機能を呼ぶ部品（winrt）を足します。

```powershell
uv run --with winrt-runtime==4.2.1 `
  --with "winrt-Windows.Foundation==4!10.0.28000.2957" `
  --with "winrt-Windows.Foundation.Collections==4!10.0.28000.2957" `
  --with "winrt-Windows.Media.Audio==4!10.0.28000.2957" `
  --with "winrt-Windows.Devices.Enumeration==4!10.0.28000.2957" `
  --with "winrt-windows-devices-bluetooth==4!10.0.28000.2957" `
  python scripts/diag_watch.py <秒数> <出力のファイル>
```

## 注意

- 出力（記録・.reg・.hex）と `diag_watch.py` の画面の表示には、機器の Bluetooth のアドレスが入ります。リポジトリ・Issue・PR に貼らないでください（.reg・.hex は `.gitignore` 済み）
- 方式1の試作の画面は、タグ `archive/method1-prototype` に残しています

## S-5 の試作

`s5_open_controller.py` は、WinUSB に切り替えた内蔵の Bluetooth の部品を Bumble で開き、初期化と部品の版の読み取りまでを行います（[04 調査・試作の計画](../docs/04_investigation-plan.md) の 6章の1）。

先に Realtek のファームウェアを取得しておきます（Bumble 0.0.236 の `bumble-rtk-fw-download` は読み込みの不具合で動かないため、次のように呼びます）。

```powershell
uv run --no-project --python 3.14 --with bumble==0.0.236 python -c "import bumble,os,sys; sys.path.append(os.path.dirname(bumble.__file__)); sys.argv=['x']; from bumble.tools.rtk_fw_download import main; main()"
uv run --no-project --python 3.14 --with bumble==0.0.236 python scripts/s5_open_controller.py
```
