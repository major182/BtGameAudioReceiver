# ゲーム機の Bluetooth オーディオ受信ツール（BtGameAudioReceiver）

## はじめに

- 本リポジトリは、個人の開発として major182 が作っている Windows 用のツール「BtGameAudioReceiver」に関するものです
- 配布版（1.0.0）を [Releases](https://github.com/major182/BtGameAudioReceiver/releases) で配っています（[利用方法](#利用方法)）
- Nintendo Switch は任天堂の商標です。本ツールは任天堂とは関係のない、非公式のツールです

## コンセプト

- ゲーム機（Nintendo Switch 2）の音を、Bluetooth で Windows の PC に送り、PC のスピーカーやヘッドホンから流したい
- 初代の Switch で使えた既存のアプリが、Switch 2 ではうまく動かないため、これを解決します
- キャプチャーボード・ライン入力・受信機の買い足しをせず、**PC に内蔵の Bluetooth とソフト1本**で実現します

## アプリ概要

![起動した直後の窓（停止中。出し先と音量を選べる）](docs/images/main-window.png)

- PC を Bluetooth のヘッドホンとして振る舞わせ、ゲーム機の音を受け取って流すツールです
- 使う間だけ、PC に内蔵の Bluetooth の部品のドライバーを WinUSB に切り替え、ツールが直接動かします。終わったら Windows に戻します
- 主な機能は次のとおりです
  - 「開始」を押すだけで、ゲーム機から見つけられる状態になる
  - 今の状態と、失敗したときの「何が起きたか・次にやること」を、いつも窓に出す
  - 音の出し先（PC のスピーカー・ヘッドホン、Bluetooth のイヤホン）を窓の中で切り替える
  - 窓の中で音量を変えられる（出し先ごとに覚える）
  - 遅れを小さく抑える。小さな窓1枚のシンプルなツール
- 詳しくは [要件定義書](docs/01_requirements.md) をご覧ください

## 環境

- 開発言語：Python 3.14
- 対象の OS：Windows 11
- 対象の PC：Bluetooth 搭載の PC
- 使う技術の詳細は [技術選定書](docs/02_tech-stack.md) をご覧ください

## 利用方法

- [Releases](https://github.com/major182/BtGameAudioReceiver/releases) から `BtGameAudioReceiver-<版>.zip` を受け取り、好きな場所に展開して、中の `BtGameAudioReceiver.exe` を起動します（インストールは要りません）。同じフォルダーの `README.txt` に使い方をまとめています
- 証明書で署名していないため、初めて起動するときに Windows の「PC を保護しました」が出ることがあります。「詳細情報」→「実行」で起動できます
- 「開始」を押すと管理者の確認（プログラム名「BtGameAudioReceiver」）が出ます。そのあと Switch 2 の Bluetooth の設定から `BtGameAudioReceiver` を登録してください
- 使い終わったら「停止」か窓の × で、Bluetooth が Windows に戻ります
- 窓の「音量」で、ツールの中の音量を変えられます。音量は出し先ごとに覚え、次に起動したときも同じ出し先なら前の音量になります

### 開発環境から動かす・配布版を作る

[uv](https://docs.astral.sh/uv/) 0.12.21 で動かします。開発版は Switch 2 に `BtGameAudioReceiver-dev` の名前で出て、設定も配布版と別に保存します。

```powershell
uv sync
uv run python -m bt_game_audio_receiver          # 開発版を起動する
powershell -ExecutionPolicy Bypass -File tools/build.ps1   # 配布版を作る（dist\BtGameAudioReceiver-<版>.zip）
```

### Bluetooth のイヤホン・ヘッドホンで聞く

- 窓の「出し先」で Bluetooth のイヤホン・ヘッドホンを選んで「開始」を押すと、ツールが受けた音をそのイヤホンへ送ります（中継）
- 前もって、Windows の Bluetooth の設定でイヤホンをペアリングし、つないでおいてください（出し先の一覧に出ているもの）
  - ツールは Windows に登録されたイヤホンの鍵を使ってつなぎます。開始のときに管理者の確認が出るのはこのためでもあります
- イヤホンにつながらない・途中で切れたときは、PC の既定の出し先で鳴らし続け、窓に理由を出します。停止してから「開始」を押し直すと、もう一度つなぎます
- 停止すると、イヤホンは Windows の Bluetooth に戻ります

### うまく Windows に戻らないとき

ツールが動いている間は、PC の Bluetooth の部品は Windows のものではなくなります。
「停止」や「Windows に戻す」で戻らなかったときは、次の順に試してください。

1. ツールの「Windows に戻す」をもう一度押す
2. PC を再起動する（再起動だけで戻ることがあります）
3. それでも Bluetooth が使えなければ、手で戻す
   1. スタートボタンを右クリックし、「デバイス マネージャー」を開く
   2. 「ユニバーサル シリアル バス デバイス」の下にある、Bluetooth の部品（例：RTL8822C の名前や、`USB\VID_0BDA&PID_B00C` を含む機器）を右クリックし、「デバイスのアンインストール」を選ぶ
      - 「このデバイスのドライバーを削除しようとしました」には**チェックを入れない**
   3. メニューの「操作」→「ハードウェア変更のスキャン」を押す。Windows が元の Realtek のドライバーを入れ直し、「Bluetooth」の下に戻ります
4. Windows の設定の「Bluetooth とデバイス」で、Bluetooth をオンにする（ツールは開始のときにオフにします）

## ご注意

- **個人の開発のツールです。ストアなどでは配りません。** 仕組みを理解したうえで、自己責任でお使いください
- このツールは PC の Bluetooth のドライバーを切り替えます。使っている間は、Windows でほかの Bluetooth 機器（マウス・キーボードなど）を使えません
- 万一に備え、使う前に Windows の復元ポイントを作っておくことをおすすめします

### 動作を確かめた環境

| 項目 | 内容 |
|---|---|
| OS | Windows 11 Pro |
| Bluetooth の部品 | Realtek RTL8822C（マザーボードに内蔵） |
| セキュアブート | **無効**（有効な PC では確かめていません） |
| テストモード | 使っていない（ドライバーの署名の確認は有効） |

## おわりに

- 要件定義書・設計書・テスト仕様書は [docs](docs/) にまとめています
