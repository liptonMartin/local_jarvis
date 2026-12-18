param(
    [switch]$ConfirmPlanOnly,
    [switch]$SessionLog,
    [string]$SetupRoot
)

if (-not $ConfirmPlanOnly) {
    Write-Error 'Check ChatGPT Settings > Usage for disabled or unavailable paid credits and a zero balance, then use -ConfirmPlanOnly.'
    exit 2
}

$projectRoot = Split-Path -Parent $PSScriptRoot
if ($SetupRoot) {
    $setupPath = (Resolve-Path -LiteralPath $SetupRoot -ErrorAction Stop).Path
} else {
    $setupPath = $projectRoot
}
$python = Join-Path $setupPath '.venv-s1/Scripts/python.exe'
if (-not (Test-Path -LiteralPath $python)) {
    Write-Error 'The speech environment is missing. Follow the Windows setup in README.md.'
    exit 2
}

$options = @(
    '--config', 'config.chatgpt.example.yaml',
    '--voice', '--confirm-plan-only',
    '--input-name', 'Intel', '--output-name', 'Realtek'
)
if ($SetupRoot) {
    $stateDir = Join-Path $setupPath '.jarvis-local'
    if (-not (Test-Path -LiteralPath (Join-Path $stateDir 'profile.dpapi') -PathType Leaf)) {
        Write-Error 'The supplied setup does not contain an existing Local Jarvis DPAPI profile.'
        exit 2
    }
    $options += @('--speech-cache', (Join-Path $stateDir 'speech'), '--plan-state-dir', $stateDir)
}
if ($SessionLog) {
    $options += @('--session-log', '--session-log-dir',
        (Join-Path $setupPath '.jarvis-local/dialogue'))
}

$previousPythonPath = $env:PYTHONPATH
Push-Location -LiteralPath $projectRoot
try {
    $env:PYTHONPATH = 'src;.;' + (Join-Path $setupPath '.venv/Lib/site-packages')
    & $python -u -X utf8 -m jarvis.cli @options
    $status = $LASTEXITCODE
} finally {
    $env:PYTHONPATH = $previousPythonPath
    Pop-Location
}
exit $status
