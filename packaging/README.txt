BtGameAudioReceiver {VERSION}
ゲーム機（Nintendo Switch 2）の Bluetooth の音を、PC で受けて流すツール

詳しい説明・最新版：https://github.com/major182/BtGameAudioReceiver

Nintendo Switch は任天堂の商標です。本ツールは任天堂とは関係のない、非公式のツールです。
個人の開発のツールです。仕組みを理解したうえで、自己責任でお使いください。


■ 使える PC
- Windows 11
- 内蔵の Bluetooth が USB でつながっている PC
  （確かめた部品：Realtek RTL8822C。セキュアブートが有効な PC では確かめていません）


■ 使い方
1. このフォルダーを好きな場所に置き、BtGameAudioReceiver.exe を起動する
   （インストールは要りません。フォルダーの中のファイルは消さないでください）
   - 初めて起動するときに「PC を保護しました」が出たら、「詳細情報」→「実行」を押す
     （証明書で署名していないため出ます）
2. 窓の「出し先」で、音を流す先（PC のスピーカー・ヘッドホン・Bluetooth のイヤホン）を選ぶ
3. 「開始」を押す。管理者の確認（BtGameAudioReceiver）が出たら「はい」を押す
4. Switch 2 の Bluetooth の設定から「BtGameAudioReceiver」を登録する
5. 使い終わったら「停止」か窓の × を押す。Bluetooth が Windows に戻ります

- 窓の「音量」で、ツールの中の音量を変えられます。出し先ごとに覚えます
- 使っている間は、Windows でほかの Bluetooth 機器（マウス・キーボード・イヤホンなど）を
  使えません。ツールが PC の Bluetooth を直接動かすためです


■ Bluetooth のイヤホン・ヘッドホンで聞く
- 前もって、Windows の Bluetooth の設定でイヤホンをペアリングし、つないでおいてください
- 出し先でそのイヤホンを選んで「開始」を押すと、ツールが受けた音をイヤホンへ送ります
- イヤホンにつながらないときは、PC の既定の出し先で鳴らし続け、窓に理由を出します
- 停止すると、イヤホンは Windows の Bluetooth に戻ります


■ うまく Windows に戻らないとき
1. ツールの「Windows に戻す」をもう一度押す
2. PC を再起動する
3. それでも Bluetooth が使えなければ、手で戻す
   (1) スタートボタンを右クリックし、「デバイス マネージャー」を開く
   (2) 「ユニバーサル シリアル バス デバイス」の下の Bluetooth の部品
       （RTL8822C の名前や USB\VID_0BDA&PID_B00C を含む機器）を右クリックし、
       「デバイスのアンインストール」を選ぶ
       ※「このデバイスのドライバーを削除しようとしました」にはチェックを入れない
   (3) メニューの「操作」→「ハードウェア変更のスキャン」を押す
4. Windows の設定の「Bluetooth とデバイス」で、Bluetooth をオンにする


■ 保存する場所
設定・ペアリングの情報・ログ：%APPDATA%\BtGameAudioReceiver\
使うのをやめるときは、このフォルダーと、このツールのフォルダーを消してください。
