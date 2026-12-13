# 配布版を作る：dist\BtGameAudioReceiver\（フォルダー）と dist\BtGameAudioReceiver-<版>.zip。
# 版は pyproject.toml の version から取り、実行ファイルのバージョン情報（管理者の確認の画面に出る名前）に入れる。
$ErrorActionPreference = 'Stop'
$root = Split-Path $PSScriptRoot -Parent
Set-Location $root

$version = (Select-String -Path pyproject.toml -Pattern '^version = "(\d+)\.(\d+)\.(\d+)"').Matches[0]
if (-not $version) { Write-Host '失敗：pyproject.toml の version を読めません'; exit 1 }
$v = $version.Groups[1..3] | ForEach-Object { $_.Value }
$text = "$($v[0]).$($v[1]).$($v[2])"

# PyInstaller が読むバージョン情報の形式（VSVersionInfo）
$info = @"
VSVersionInfo(
  ffi=FixedFileInfo(filevers=($($v[0]), $($v[1]), $($v[2]), 0), prodvers=($($v[0]), $($v[1]), $($v[2]), 0)),
  kids=[
    StringFileInfo([StringTable('041104B0', [
      StringStruct('CompanyName', 'major182'),
      StringStruct('FileDescription', 'BtGameAudioReceiver'),
      StringStruct('FileVersion', '$text'),
      StringStruct('InternalName', 'BtGameAudioReceiver'),
      StringStruct('OriginalFilename', 'BtGameAudioReceiver.exe'),
      StringStruct('ProductName', 'BtGameAudioReceiver'),
      StringStruct('ProductVersion', '$text')])]),
    VarFileInfo([VarStruct('Translation', [0x0411, 1200])])
  ]
)
"@
[IO.File]::WriteAllText("$root\packaging\version_info.txt", $info, (New-Object Text.UTF8Encoding $false))

uv run --with pyinstaller==6.22.3 pyinstaller --noconfirm --clean --distpath dist --workpath build packaging/BtGameAudioReceiver.spec
if ($LASTEXITCODE -ne 0) { Write-Host '失敗：pyinstaller'; exit $LASTEXITCODE }

# 使う人向けの説明を exe の隣に置く。版を書き込み、メモ帳で読みやすいよう改行を CRLF・BOM つき UTF-8 にする
$readme = [IO.File]::ReadAllText("$root\packaging\README.txt").Replace('{VERSION}', $text) -replace "`r?`n", "`r`n"
[IO.File]::WriteAllText("$root\dist\BtGameAudioReceiver\README.txt", $readme, (New-Object Text.UTF8Encoding $true))

# このツールが実際に使っている部品のライセンスの文を、License.txt に1つにまとめて exe の隣に置く。
# 配布物に入っていても使っていないもの（PyAV に同梱の動画のエンコーダーなど）は載せない（利用者の決定。Issue #75）
$site = "$root\.venv\Lib\site-packages"
# 仮想環境の元になっている Python（配布版に入る Python）の場所
$python = uv run python -c "import sys; print(sys.base_prefix)"
$parts = @(
    @('Python 3.14.7', 'PSF-2.0', @("$python\LICENSE.txt")),
    @('Qt / PySide6 6.12.1 / Shiboken6', 'LGPL-3.0', @('packaging\licenses\LGPL-3.0.txt', 'packaging\licenses\GPL-3.0.txt')),
    @('PyAV 19.0.2', 'BSD-3-Clause', @("$site\av-19.0.2.dist-info\licenses\LICENSE.txt")),
    @('FFmpeg（PyAV に同梱。SBC の変換に使う）', 'LGPL-3.0（全文は Qt の項）', @()),
    @('numpy 2.5.5', 'BSD-3-Clause ほか', @("$site\numpy-2.5.5.dist-info\licenses\LICENSE.txt")),
    @('python-sounddevice 0.5.6', 'MIT', @("$site\sounddevice-0.5.6.dist-info\licenses\LICENSE")),
    @('PortAudio（sounddevice に同梱）', 'MIT', @('packaging\licenses\PortAudio.txt')),
    @('Bumble 0.0.236', 'Apache-2.0', @("$site\bumble-0.0.236.dist-info\licenses\LICENSE")),
    @('cryptography 51.0.1', 'Apache-2.0 OR BSD-3-Clause', @("$site\cryptography-51.0.1.dist-info\licenses\LICENSE.BSD")),
    @('cffi 2.1.1', 'MIT-0', @("$site\cffi-2.1.1.dist-info\licenses\LICENSE")),
    @('python-libusb1 3.4.0 / libusb（libusb-package に同梱）', 'LGPL-2.1-or-later', @("$site\libusb1-3.4.0.dist-info\licenses\COPYING.LESSER")),
    @('libusb-package 1.0.26.4', 'Apache-2.0', @("$site\libusb_package-1.0.26.4.dist-info\licenses\LICENSE")),
    @('pyee 16.1.0', 'MIT', @("$site\pyee-16.1.0.dist-info\licenses\LICENSE")),
    @('platformdirs 4.14.10', 'MIT', @("$site\platformdirs-4.14.10.dist-info\licenses\LICENSE")),
    @('typing_extensions 4.16.0', 'PSF-2.0', @("$site\typing_extensions-4.16.0.dist-info\licenses\LICENSE")),
    @('PyWinRT（winrt-runtime 4.2.1 ほか）', 'MIT', @("$site\winrt_runtime-4.2.1.dist-info\licenses\LICENSE"))
)
$sb = New-Object Text.StringBuilder
[void]$sb.AppendLine("BtGameAudioReceiver $text が使っているソフトのライセンス")
[void]$sb.AppendLine('')
foreach ($p in $parts) { [void]$sb.AppendLine("- $($p[0])：$($p[1])") }
foreach ($p in $parts) {
    foreach ($f in $p[2]) {
        if (-not (Test-Path $f)) { Write-Host "失敗：ライセンスの文がありません：$f"; exit 1 }
        [void]$sb.AppendLine(''); [void]$sb.AppendLine('=' * 72)
        [void]$sb.AppendLine("$($p[0])（$(Split-Path $f -Leaf)）"); [void]$sb.AppendLine('=' * 72)
        [void]$sb.AppendLine([IO.File]::ReadAllText((Resolve-Path $f)))
    }
}
$license = $sb.ToString() -replace "`r?`n", "`r`n"
[IO.File]::WriteAllText("$root\dist\BtGameAudioReceiver\License.txt", $license, (New-Object Text.UTF8Encoding $true))

$zip = "dist\BtGameAudioReceiver-$text.zip"
if (Test-Path $zip) { Remove-Item $zip }
Compress-Archive -Path dist\BtGameAudioReceiver -DestinationPath $zip
Write-Host "できました：$zip"
