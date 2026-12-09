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
