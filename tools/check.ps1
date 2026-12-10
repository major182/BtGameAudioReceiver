# 型・lint・整形・テスト（カバレッジつき）をまとめて走らせる。CI でも同じ順に動く。
$ErrorActionPreference = 'Stop'
$steps = @(
    @('ruff', 'check', '.'),
    @('ruff', 'format', '--check', '.'),
    @('mypy'),
    @('pytest')
)
foreach ($s in $steps) {
    Write-Host "== $($s -join ' ')"
    uv run @s
    if ($LASTEXITCODE -ne 0) { Write-Host "失敗：$($s -join ' ')"; exit $LASTEXITCODE }
}
Write-Host 'すべて通りました'
