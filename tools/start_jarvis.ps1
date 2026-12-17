param(
    [switch]$ConfirmPlanOnly,
    [switch]$SessionLog
)

if (-not $ConfirmPlanOnly) {
    Write-Error 'Check ChatGPT Settings > Usage for disabled or unavailable paid credits and a zero balance, then use -ConfirmPlanOnly.'
    exit 2
}

$projectRoot = Split-Path -Parent $PSScriptRoot
$python = Join-Path $projectRoot '.venv-s1/Scripts/python.exe'
if (-not (Test-Path -LiteralPath $python)) {
    Write-Error 'The speech environment is missing. Follow the Windows setup in README.md.'
    exit 2
}

$options = @(
    '--config', 'config.chatgpt.example.yaml',
    '--voice', '--confirm-plan-only',
    '--input-name', 'Intel', '--output-name', 'Realtek'
)
if ($SessionLog) {
    $options += '--session-log'
}

$previousPythonPath = $env:PYTHONPATH
Push-Location -LiteralPath $projectRoot
try {
    $env:PYTHONPATH = 'src;.;.venv/Lib/site-packages'
    & $python -u -X utf8 -m jarvis.cli @options
    $status = $LASTEXITCODE
} finally {
    $env:PYTHONPATH = $previousPythonPath
    Pop-Location
}
exit $status
