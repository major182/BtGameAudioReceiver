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

部品の初期化には Realtek のファームウェアが要ります。Linux で公開されている最新の版は新しい形式（v2）で、Bumble 0.0.236 では読めません。PC にある Windows の Realtek のドライバーに同梱のファイル（古い形式）を、Bumble が探す名前で作業用のフォルダーに写して使います（[02 技術選定書](../docs/02_tech-stack.md) 6章の結果）。

```powershell
# ドライバーの控えを取る（管理者の PowerShell。保存先のフォルダーは先に作る）
$dir = Join-Path ([Environment]::GetFolderPath('Desktop')) 'rtk_bt_backup'
New-Item -ItemType Directory -Force $dir
pnputil /export-driver <Realtek の Bluetooth のドライバーの oemNN.inf> $dir

# ファームウェアを作業用のフォルダーへ写し、そこを読ませる
$fw = Join-Path $env:TEMP 'rtkfw'
New-Item -ItemType Directory -Force $fw
Copy-Item (Get-ChildItem -Recurse $dir -Filter 'rtl8822c_mp_chip_new.dat')[0].FullName "$fw\rtl8822cu_fw.bin"
$env:BUMBLE_RTK_FIRMWARE_DIR = $fw
uv run --no-project --python 3.14 --with bumble==0.0.236 python scripts/s5_open_controller.py
```

`oemNN.inf` は `pnputil /enum-devices /class Bluetooth /connected /drivers` の「Driver Name」で分かります。

### スマホの音を受けて鳴らす（S-5 の2）

| ファイル | 内容 |
|---|---|
| `s5_inquiry.py` | 周りの機器を探す。引数の名前の機器のアドレスを `phone_addr.txt` に書く（画面には出さない。`.gitignore` 済み） |
| `s5_live_speaker.py` | Bumble の見本のアプリ（speaker）で `phone_addr.txt` の相手へつなぎ、受けた SBC をその場で戻して流す。ため込み量・遅れ・届く間隔を1秒ごとに出す |
| `s5_scan_probe.py` | 見つけられる状態にした後、探索まわりの設定を部品から読み返し、そのまま待つ |

```powershell
# 上の「S-5 の試作」と同じく BUMBLE_RTK_FIRMWARE_DIR を設定してから
$with = '--with','bumble==0.0.236','--with','av==19.0.2','--with','sounddevice==0.5.6','--with','numpy'
uv run --no-project --python 3.14 @with python scripts/s5_inquiry.py <スマホの名前>
uv run --no-project --python 3.14 @with python scripts/s5_live_speaker.py <出力機器の番号> phone_addr.txt
# Switch 2 から選んでつなぐとき（待ち受け・音の高さを変えて詰める処理なし）
$env:TRIM = 'off'
uv run --no-project --python 3.14 @with python scripts/s5_live_speaker.py <出力機器の番号>
```

- 出力機器の番号は `python -c "import sounddevice; print(sounddevice.query_devices())"` で分かります
- 起動して1回目の接続は時間切れになることが多いです。もう一度起動するとつながります

## Q-07：ドライバーの切り替えの短縮

`q07_switch_driver.py` は、Windows に最初から入っている Microsoft の署名つきの WinUSB（`winusb.inf`）を、SetupAPI（デバイス マネージャーと同じ仕組み）で内蔵の Bluetooth の部品に割り当て、また元に戻します。Zadig と違い、自前の証明書を PC に入れません（[04 調査・試作の計画](../docs/04_investigation-plan.md) 8章の結果）。

```powershell
# 候補の確認（権限不要。ドライバーは変えない）
python3.14 -X utf8 scripts/q07_switch_driver.py list
# 切り替え・戻し（管理者の確認が出る）
Start-Process (Get-Command python3.14).Source -ArgumentList '-X','utf8','scripts/q07_switch_driver.py','winusb' -Verb RunAs -Wait
Start-Process (Get-Command python3.14).Source -ArgumentList '-X','utf8','scripts/q07_switch_driver.py','revert' -Verb RunAs -Wait
```

かかった時間は、同じフォルダーの `result.txt`（`.gitignore` 済み）に追記されます。

## IT-06-01・IT-07-01：本体の部品で音を受ける

`it_receive.py` は、本体の取りまとめ（Session）を通して、ゲーム機の音を受けて鳴らします。画面の代わりにスクリプトが「開始」「停止」を押します（[03 テスト仕様書](../docs/03_test-spec.md) の IT-06-01・IT-07-01）。管理者の確認が1回出ます。決めた秒がたつと、Windows のドライバーに戻します。

```powershell
uv run python -X utf8 scripts/it_receive.py 180 <出力機器の番号>
```

## S-6：イヤホンへの中継の試作

どちらも管理者として動かします（Windows がイヤホンと結んだ鍵をレジストリから読むのと、ドライバーの切り替えのため）。イヤホンは先に Windows でペアリングしておきます。鍵はメモリーの中だけで使い、表示・保存しません（有無と長さだけを記録します）。終わったら、失敗しても Windows のドライバーに戻します。

- `s6_source.py`：イヤホンへ試験の音（左 440 Hz・右 660 Hz）を送る（S-6a・Q-08）
- `s6_relay.py`：Switch 2 から受けながら、イヤホン向けの SBC に変換し直して送る（S-6c・Q-09）。遅れが小さいのは `--late-start --prebuffer 80 --max 200` の組み合わせ（Issue #44）
- `s6_source.py --clicks --ref <機器の番号>`：1秒ごとの「ピッ」を、イヤホンと PC の出力機器から同時に鳴らし、ずれでイヤホンの遅れを耳で比べる
- 始める前に、Windows の設定でイヤホンを切断しておく（つながり直した直後に切り替えると、Windows の機器の管理が詰まることがあった）

```powershell
$py = (Resolve-Path .venv\Scripts\python.exe).Path
Start-Process -Verb RunAs -Wait -FilePath $py -WorkingDirectory (Get-Location) -ArgumentList '-X','utf8','scripts\s6_relay.py','"<イヤホンの名前の一部>"','"<記録のファイル>"','180'
```

- 記録のアドレスは伏せ字にしていますが、記録のファイルはリポジトリ・Issue・PR に貼らないでください
