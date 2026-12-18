$ErrorActionPreference = 'Stop'
$adapter = Join-Path $PSScriptRoot '../src/jarvis/defaults/yandex_music.ps1'
$tokens = $null
$errors = $null
$ast = [Management.Automation.Language.Parser]::ParseFile($adapter, [ref]$tokens, [ref]$errors)
if ($errors.Count -ne 0) { throw 'Adapter parse failed' }

# Load only definitions. The adapter entry point and real Windows calls stay out of the fixture.
foreach ($statement in $ast.EndBlock.Statements) {
    if ($statement -is [Management.Automation.Language.IfStatementAst]) { break }
    . ([scriptblock]::Create($statement.Extent.Text))
}

function Assert-Equal($actual, $expected) {
    if ($actual -cne $expected) { throw "Expected '$expected', got '$actual'" }
}

function Get-Session { return $script:session }
function Get-Handler {
    if ($script:verified) { return 'C:\Fixture\Client.exe' }
}
function Get-ClientProcesses($path) {
    if ($script:running) { return 'existing process' }
}
function Get-Matches {}
function Get-RemainingMs { return $script:remaining }
function Wait-Poll {
    if ($script:expire) { $script:remaining = 0 }
    else { Start-Sleep -Milliseconds 550 }
}
function Start-Process($FilePath, $WorkingDirectory, $ArgumentList, [switch]$PassThru) {
    Assert-Equal $FilePath 'C:\Fixture\Client.exe'
    Assert-Equal $WorkingDirectory 'C:\Fixture'
    Assert-Equal ($ArgumentList -join ' ') '--enable-features=UiaProvider --force-renderer-accessibility=complete'
    Assert-Equal $PassThru.IsPresent $true
    $script:launches++
    $script:coldWindowChecks = 0
    return [pscustomobject]@{ HasExited = $false }
}
function Get-ClientWindow($path) {
    $script:coldWindowChecks++
    return [pscustomobject]@{ MainWindowHandle = [IntPtr]1 }
}

function Get-Document($path, [switch]$Restore) {
    if ($script:launches -gt 0 -and !$script:running -and $Restore) {
        Assert-Equal ($script:coldWindowChecks -ge 3) $true
    }
    if ($script:documentDelay -gt 0) {
        $script:documentDelay--
        return
    }
    if (!$script:noDocument) { return 'fixture document' }
}

Add-Type -AssemblyName UIAutomationClient, UIAutomationTypes
$button = [pscustomobject]@{ Current = [pscustomobject]@{ Name = $playName; IsEnabled = $true } }
$button | Add-Member ScriptMethod TryGetCurrentPattern { return $script:buttonReads -gt 1 }
$button | Add-Member ScriptMethod GetRuntimeId { return @(1, 2) }
function Find-Visible($root, $type, $name, $classToken) {
    Assert-Equal $root 'fixture document'
    if ($type -eq [System.Windows.Automation.ControlType]::Hyperlink) {
        Assert-Equal $name $homeName
        return $script:homeLinks
    }
    if ($type -eq [System.Windows.Automation.ControlType]::Group) {
        Assert-Equal $name $waveName
        Assert-Equal $classToken $waveGroupClass
        return 'fixture group'
    }
    Assert-Equal $type ([System.Windows.Automation.ControlType]::Button)
    if ($classToken -ceq $waveResetClass) { return $script:contextControls }
    Assert-Equal $classToken $waveButtonClass
    return $script:controls
}

$controls = @($button)
Assert-Equal (Get-WaveButton 'fixture document') $button
$button.Current.IsEnabled = $false
Assert-Equal (Get-WaveButton 'fixture document') $null
$button.Current.IsEnabled = $true
$controls = @($button, $button)
try {
    $null = Get-WaveButton 'fixture document'
    throw 'Expected the duplicate control to be rejected'
} catch {
    Assert-Equal $_.Exception.Message 'Ambiguous My Wave controls'
}

$session = [pscustomobject]@{ Status = 'Playing' }
$session | Add-Member ScriptMethod GetPlaybackInfo {
    return [pscustomobject]@{
        PlaybackStatus = $this.Status
        Controls = [pscustomobject]@{ IsPlayEnabled = $script:resumeEnabled; IsPauseEnabled = $script:pauseEnabled }
    }
}
$expire = $true
$remaining = 20000
Assert-Equal (Wait-Playback -stableMs 0 -GetPlaybackControl { $button }) $false
$remaining = 20000
$button.Current.Name = $pauseName
Assert-Equal (Wait-Playback -stableMs 0 -GetPlaybackControl { $button }) $true
$remaining = 20000
$session.Status = 'Paused'
Assert-Equal (Wait-Playback -stableMs 0 -GetPlaybackControl { $button }) $false
$fixtureSession = $session
$session = $null
$button.Current.Name = $playName

function Get-WaveButton($document) {
    Assert-Equal $document 'fixture document'
    if (!$script:expire -and !$script:awayFromWave) {
        $script:buttonReads++
        return $script:button
    }
}
function Invoke-Control($element, [switch]$Playback) {
    if (!$Playback) {
        Assert-Equal $element 'home link'
        $script:navigations++
        $script:awayFromWave = $false
        return
    }
    Assert-Equal $element.Current.Name $playName
    Assert-Equal ($script:buttonReads -ge 4) $true
    $script:invocations++
    $element.Current.Name = $pauseName
}
function Wait-Playback([int]$stableMs, [scriptblock]$GetPlaybackControl, [string]$priorTrack, [switch]$SameTrack) {
    Assert-Equal $stableMs 1000
    if ($SameTrack) {
        Assert-Equal $priorTrack 'fixture track'
    } else {
        Assert-Equal (& $GetPlaybackControl).Current.Name $pauseName
    }
    return $script:confirmed
}

$remaining = 20000
$launches = $invocations = $buttonReads = 0

$verified = $false
Assert-Equal (Invoke-Request 'default') 'unavailable'
$verified = $true
$running = $true
$noDocument = $true
Assert-Equal (Invoke-Request 'default') 'unavailable'
Assert-Equal $launches 0
$noDocument = $false
$expire = $false
$remaining = 20000
$documentDelay = 1
Assert-Equal (Wait-ClientDocument) 'fixture document'

$running = $false
$expire = $true
try {
    $null = Invoke-Request 'default'
    throw 'Expected startup to expire'
} catch {
    Assert-Equal $_.Exception.Message 'Deadline expired'
}
Assert-Equal $launches 1
Assert-Equal $invocations 0

$expire = $false
$remaining = 20000
$confirmed = $false
Assert-Equal (Invoke-Request 'default') 'unconfirmed'
Assert-Equal $launches 2
Assert-Equal $invocations 1

$button.Current.Name = $playName
$buttonReads = 0
$confirmed = $true
Assert-Equal (Invoke-Request 'default') 'playing'
Assert-Equal $launches 3
Assert-Equal $invocations 2


function Get-Track($mediaSession) {
    if ($null -ne $mediaSession) { return $script:track }
}
# The global Pause button cannot prove that the selected queue is My Wave.
$running = $true
$session = $fixtureSession
$session.Status = 'Playing'
$track = 'fixture track'
$awayFromWave = $true
$button.Current.Name = $pauseName
$buttonReads = $navigations = 0
$homeLinks = @('home link', 'duplicate home link')
Assert-Equal (Invoke-Request 'wave') 'unavailable'
Assert-Equal $navigations 0
Assert-Equal $invocations 2
$homeLinks = @('home link')
$context = [pscustomobject]@{ Current = [pscustomobject]@{ Name = 'Сбросить Мне нравится и включить Мою волну' } }
$contextControls = @($context)
Assert-Equal (Invoke-Request 'wave') 'unavailable'
Assert-Equal $navigations 1
Assert-Equal (Invoke-Request 'default') 'already_playing'
$context.Current.Name = $waveSelectedLabel
Assert-Equal (Invoke-Request 'wave') 'already_playing'
$contextControls = @($context, $context)
Assert-Equal (Invoke-Request 'wave') 'unavailable'
Assert-Equal $launches 3
Assert-Equal $invocations 2

function Wait-WinRT($operation, [Type]$resultType) {
    Assert-Equal $resultType ([bool])
    return $operation
}
$fixtureSession | Add-Member ScriptMethod TryPlayAsync {
    $script:resumes++
    return $true
}

$resumes = 0
$resumeEnabled = $true
$track = 'fixture track'
$session = $null
Assert-Equal (Invoke-Request 'resume') 'unavailable'
$session = $fixtureSession
$session.Status = 'Stopped'
Assert-Equal (Invoke-Request 'resume') 'unavailable'
$session.Status = 'Paused'
$track = $null
Assert-Equal (Invoke-Request 'resume') 'unavailable'
$track = 'fixture track'
$resumeEnabled = $false
Assert-Equal (Invoke-Request 'resume') 'unavailable'
Assert-Equal $resumes 0
$resumeEnabled = $true
Assert-Equal (Invoke-Request 'resume') 'playing'
Assert-Equal $resumes 1
Assert-Equal $launches 3
Assert-Equal $invocations 2

# The launch-only probe must report the window or early exit without invoking Play.
function Initialize-Media {}
function Start-VerifiedClient($path) {
    Assert-Equal $path (Get-Handler)
    $script:probeStarted = $true
    return [pscustomobject]@{ HasExited = $script:probeExits; ExitCode = -2147483645 }
}
function Get-ClientProcesses($path) {
    if ($script:probeStarted -and !$script:probeExits) {
        return [pscustomobject]@{ MainWindowHandle = 1 }
    }
}

function Get-ClientWindow($path) { Get-ClientProcesses $path }

$launchProbe = [ordered]@{
    status = 'preflight_failed'; exit_code = $null
    first_window_ms = $null; observed_ms = $null
}
$probeStarted = $false
$probeExits = $false
Invoke-LaunchProbe
Assert-Equal $launchProbe.status 'window_stable'
Assert-Equal ($launchProbe.observed_ms -ge 3000) $true

$probeStarted = $false
$probeExits = $true
$ProbeExecutorPath = $true
$session = $null
$beforeProbeInvocations = $invocations
Assert-Equal (Invoke-Request 'default') 'unconfirmed'
Assert-Equal $launchProbe.status 'process_exited'
Assert-Equal $launchProbe.exit_code '0x80000003'
Assert-Equal $invocations $beforeProbeInvocations

$session = $fixtureSession
Assert-Equal (Invoke-Request 'default') 'unavailable'
Assert-Equal $launchProbe.status 'ineligible_probe'
Assert-Equal $invocations $beforeProbeInvocations

$ProbeExecutorPath = $false
$pauseCalls = 0
$pauseEnabled = $true
$fixtureSession | Add-Member ScriptMethod TryPauseAsync {
    $script:pauseCalls++
    $this.Status = 'Paused'
    return $true
}
$session = $null
Assert-Equal (Invoke-Request 'pause') 'unavailable'
$session = $fixtureSession
$session.Status = 'Playing'
$pauseEnabled = $false
Assert-Equal (Invoke-Request 'pause') 'unavailable'
$pauseEnabled = $true
Assert-Equal (Invoke-Request 'pause') 'paused'
Assert-Equal (Invoke-Request 'pause') 'paused'
Assert-Equal $pauseCalls 1
