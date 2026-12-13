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

# このツールが使っている部品のライセンスを License.txt にまとめて exe の隣に置く（Issue #75）
uv run python tools/collect_licenses.py "$root\dist\BtGameAudioReceiver\License.txt" $text
if ($LASTEXITCODE -ne 0) { Write-Host '失敗：ライセンスの文を集められません'; exit $LASTEXITCODE }

$zip = "dist\BtGameAudioReceiver-$text.zip"
if (Test-Path $zip) { Remove-Item $zip }
Compress-Archive -Path dist\BtGameAudioReceiver -DestinationPath $zip
Write-Host "できました：$zip"
