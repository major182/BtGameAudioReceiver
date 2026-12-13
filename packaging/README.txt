BtGameAudioReceiver {VERSION}
ゲーム機(例:Switch2)の Bluetooth の音を、PC で受けて再生するツール

■ 使える環境
- Windows 11
- Bluetoothを搭載したPC

※本アプリを使っている間は、Windowsでほかの Bluetooth 機器（マウス・キーボードなど）を使用出来ません。


■ 使い方
1. このフォルダーを好きな場所に置き、BtGameAudioReceiver.exe を起動する
　※初めて起動するときに「PC を保護しました」が出たら、「詳細情報」→「実行」を押す
2. 窓の「出し先」で、音を流す先（PC のスピーカー・ヘッドホン・Bluetooth のイヤホン）を選ぶ
3. 「開始」を押す。管理者の確認（BtGameAudioReceiver）が出たら「はい」を押す
4.ゲーム機 の Bluetooth の設定から「BtGameAudioReceiver」をペアリング登録する
5. 使い終わったら「停止」か窓の × を押す。Bluetooth が Windows に戻ります。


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


■詳しい説明・最新版：https://github.com/major182/BtGameAudioReceiver

Nintendo Switch は任天堂の商標です。本ツールは任天堂とは関係のない、
非公式の個人開発ツールです。仕組みを理解したうえで、自己責任でお使いください。
