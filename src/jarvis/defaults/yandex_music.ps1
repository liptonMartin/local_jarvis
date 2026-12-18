param([switch]$Inspect, [string]$LaunchProbeReport, [switch]$ProbeExecutorPath, [switch]$ProbeChromiumLog)

$ErrorActionPreference = 'Stop'
$ProgressPreference = 'SilentlyContinue'
$expectedBuild = '5.132.0.r22696840'
$appId = 'ru.yandex.desktop.music'
$exeName = 'Яндекс Музыка.exe'
$scheme = 'yandexmusic'
$waveName = 'Моя волна'
$homeName = 'Главная'
$collectionName = 'Коллекция'
$likedName = 'Мне нравится'
$playName = 'Воспроизведение'
$pauseName = 'Пауза'
$headerClass = 'CommonPageHeader_playControl__gYOuR'
$waveGroupClass = 'VibePage_meta__kWwRE'
$waveButtonClass = 'VibePlayerControls_playButton__vnoer'
$waveResetClass = 'VibeResetButton_button__i8Cvy'
$waveSelectedLabel = 'Сбросить Моя волна и включить Мою волну'
$rendererFlags = @('--enable-features=UiaProvider', '--force-renderer-accessibility=complete')

function Get-RemainingMs {
    return ($deadline - [DateTimeOffset]::UtcNow.ToUnixTimeMilliseconds())
}

function Assert-Time {
    if ((Get-RemainingMs) -le 0) { throw 'Deadline expired' }
}

function Wait-Poll {
    Assert-Time
    Start-Sleep -Milliseconds ([Math]::Max(0, [Math]::Min(150, (Get-RemainingMs))))
}

function Initialize-Media {
    Add-Type -AssemblyName System.Runtime.WindowsRuntime
    $script:managerType = [Windows.Media.Control.GlobalSystemMediaTransportControlsSessionManager, Windows.Media.Control, ContentType=WindowsRuntime]
    $script:propertiesType = [Windows.Media.Control.GlobalSystemMediaTransportControlsSessionMediaProperties, Windows.Media.Control, ContentType=WindowsRuntime]
    $script:asTask = [System.WindowsRuntimeSystemExtensions].GetMethods() | Where-Object {
        $_.Name -eq 'AsTask' -and $_.IsGenericMethod -and $_.GetParameters().Count -eq 1 -and
            $_.GetParameters()[0].ParameterType.Name -eq ('IAsyncOperation' + [char]96 + '1')
    } | Select-Object -First 1
    $script:manager = Wait-WinRT ($managerType::RequestAsync()) $managerType
}

function Wait-WinRT($operation, [Type]$resultType) {
    Assert-Time
    $task = $asTask.MakeGenericMethod($resultType).Invoke($null, @($operation))
    if (!$task.Wait([int][Math]::Max(0, (Get-RemainingMs)))) { throw 'WinRT timeout' }
    return $task.Result
}

function Get-Matches {
    $manager.GetSessions() | Where-Object { $_.SourceAppUserModelId -ceq $appId }
}

function Get-Session {
    $matches = @(Get-Matches)
    if ($matches.Count -gt 1) { throw 'Ambiguous media session' }
    if ($matches.Count -eq 1) { return $matches[0] }
}

function Get-Track($session) {
    if ($null -eq $session) { return }
    $item = Wait-WinRT ($session.TryGetMediaPropertiesAsync()) $propertiesType
    if ($item.Title) {
        return (ConvertTo-Json -Compress -InputObject @($item.Title, $item.Artist, $item.AlbumTitle, $item.TrackNumber))
    }
}

function Initialize-HandlerType {
    $originalTemp = $env:TEMP
    $originalTmp = $env:TMP
    try {
        if ($env:JARVIS_ADAPTER_SCRATCH) {
            $env:TEMP = $env:JARVIS_ADAPTER_SCRATCH
            $env:TMP = $env:JARVIS_ADAPTER_SCRATCH
        }
        Add-Type -TypeDefinition @'
using System;
using System.Text;
using System.Runtime.InteropServices;

public static class JarvisMusicWindows {
    [DllImport("user32.dll")]
    public static extern bool IsIconic(IntPtr window);

    [DllImport("user32.dll")]
    public static extern bool ShowWindowAsync(IntPtr window, int show);

    [DllImport("shlwapi.dll", CharSet=CharSet.Unicode, ExactSpelling=true)]
    private static extern int AssocQueryStringW(uint flags, uint value, string association,
        string verb, StringBuilder output, ref uint length);

    public static string Query(uint value) {
        uint length = 0;
        const uint protocol = 0x1000;
        AssocQueryStringW(protocol, value, "yandexmusic", "open", null, ref length);
        if (length == 0 || length > 32768) return null;
        var output = new StringBuilder((int)length);
        return AssocQueryStringW(protocol, value, "yandexmusic", "open", output, ref length) == 0
            ? output.ToString() : null;
    }
}
'@
    } finally {
        $env:TEMP = $originalTemp
        $env:TMP = $originalTmp
        Remove-Item Env:JARVIS_ADAPTER_SCRATCH -ErrorAction SilentlyContinue
    }
}

function Get-Handler {
    Initialize-HandlerType
    $key = Get-Item -LiteralPath "Registry::HKEY_CLASSES_ROOT\$scheme\shell\open\command"
    $declared = $key.GetValue('')
    $command = [JarvisMusicWindows]::Query(1)
    $executable = [JarvisMusicWindows]::Query(2)
    if (!$executable -or !$command -or !$declared) { return }
    if ($command -cne $declared -or $command -cne ('"{0}" "%1"' -f $executable)) { return }
    if (![IO.Path]::IsPathRooted($executable) -or [IO.Path]::GetFileName($executable) -cne $exeName) { return }
    $expectedPath = Join-Path $env:LOCALAPPDATA "Programs\YandexMusic\$exeName"
    if (![string]::Equals($executable, $expectedPath, [StringComparison]::OrdinalIgnoreCase)) { return }
    $file = Get-Item -LiteralPath $executable
    if ($file.PSIsContainer -or $file.VersionInfo.FileVersion -cne $expectedBuild) { return }
    return $file.FullName
}

function Get-ClientProcesses($path) {
    $name = [IO.Path]::GetFileNameWithoutExtension($exeName)
    $processes = @(Get-Process -Name $name -ErrorAction SilentlyContinue)
    foreach ($process in $processes) {
        if (!$process.Path -or ![string]::Equals($process.Path, $path, [StringComparison]::OrdinalIgnoreCase)) {
            throw 'Unexpected client process'
        }
    }
    return $processes
}

function Test-Playing($session) {
    return ($null -ne $session -and $session.GetPlaybackInfo().PlaybackStatus -eq 'Playing')
}

function Wait-Playback(
    [int]$stableMs,
    [string]$priorTrack = '',
    [switch]$SameTrack,
    [scriptblock]$GetPlaybackControl
) {
    $clock = [Diagnostics.Stopwatch]::StartNew()
    $playingFrom = $null
    while ((Get-RemainingMs) -gt 0) {
        $current = Get-Session
        $ready = Test-Playing $current
        if ($ready -and $priorTrack) {
            $track = Get-Track $current
            $ready = ($track -and (($track -ceq $priorTrack) -eq $SameTrack.IsPresent))
        }
        if ($ready -and $GetPlaybackControl) {
            $button = & $GetPlaybackControl
            $ready = ($null -ne $button -and $button.Current.Name -ceq $pauseName)
        }
        if ($ready) {
            if ($null -eq $playingFrom) { $playingFrom = $clock.ElapsedMilliseconds }
            if (($clock.ElapsedMilliseconds - $playingFrom) -ge $stableMs -and (Get-RemainingMs) -gt 0) { return $true }
        } else {
            $playingFrom = $null
        }
        Wait-Poll
    }
    return $false
}

function Get-ClientWindow($path) {
    $windows = @(Get-ClientProcesses $path | Where-Object { $_.MainWindowHandle -ne [IntPtr]::Zero })
    if ($windows.Count -eq 1) { return $windows[0] }
}

function Get-Document($path, [switch]$Restore) {
    $process = Get-ClientWindow $path
    if ($null -eq $process) { return }
    $handle = $process.MainWindowHandle
    $window = [System.Windows.Automation.AutomationElement]::FromHandle($handle)
    if ($window.Current.ProcessId -ne $process.Id -or $window.Current.ClassName -cne 'Chrome_WidgetWin_1') {
        return
    }
    if ([JarvisMusicWindows]::IsIconic($handle)) {
        if (!$Restore) { return }
        Assert-Time
        $restoreWindow = 9
        if (![JarvisMusicWindows]::ShowWindowAsync($handle, $restoreWindow)) { return }
        $clock = [Diagnostics.Stopwatch]::StartNew()
        while ([JarvisMusicWindows]::IsIconic($handle) -and $clock.ElapsedMilliseconds -lt 2000) {
            Wait-Poll
        }
        return (Get-Document $path)
    }
    if ($window.Current.IsOffscreen) { return }
    $condition = [System.Windows.Automation.PropertyCondition]::new(
        [System.Windows.Automation.AutomationElement]::ControlTypeProperty,
        [System.Windows.Automation.ControlType]::Document)
    $documents = @($window.FindAll([System.Windows.Automation.TreeScope]::Descendants, $condition) |
        Where-Object { !$_.Current.IsOffscreen })
    if ($documents.Count -eq 1) { return $documents[0] }
}

function Find-Visible($root, $type, [string]$name, [string]$classToken = '') {
    if ($null -eq $root) { return }
    $condition = [System.Windows.Automation.PropertyCondition]::new(
        [System.Windows.Automation.AutomationElement]::ControlTypeProperty, $type)
    $root.FindAll([System.Windows.Automation.TreeScope]::Descendants, $condition) | Where-Object {
        !$_.Current.IsOffscreen -and (!$name -or $_.Current.Name -ceq $name) -and
            (!$classToken -or ($_.Current.ClassName -split '\s+') -ccontains $classToken)
    }
}

function Get-LikedHeader($document) {
    $titles = @(Find-Visible $document ([System.Windows.Automation.ControlType]::Text) $likedName)
    $buttons = @($titles | ForEach-Object {
        $parent = [System.Windows.Automation.TreeWalker]::ControlViewWalker.GetParent($_)
        if ($null -ne $parent) {
            $parent.FindAll('Children', [System.Windows.Automation.Condition]::TrueCondition) |
                Where-Object {
                    $_.Current.ControlType -eq [System.Windows.Automation.ControlType]::Button -and
                        !$_.Current.IsOffscreen -and ($_.Current.ClassName -split '\s+') -ccontains $headerClass
                }
        }
    })
    if ($buttons.Count -gt 1) { throw 'Ambiguous playlist header' }
    if ($buttons.Count -eq 1 -and $buttons[0].Current.IsEnabled) { return $buttons[0] }
}

function Invoke-Control($element, [switch]$Playback) {
    $pattern = $null
    if (!$element.Current.IsEnabled -or $element.Current.IsOffscreen -or
        !$element.TryGetCurrentPattern([System.Windows.Automation.InvokePattern]::Pattern, [ref]$pattern)) {
        throw 'Unavailable UI control'
    }
    Assert-Time
    if ($Playback) { $script:dispatched = $true }
    $pattern.Invoke()
}

function Get-WaveButton($document) {
    $groups = @(Find-Visible $document ([System.Windows.Automation.ControlType]::Group) $waveName $waveGroupClass)
    $buttons = @(Find-Visible $document ([System.Windows.Automation.ControlType]::Button) '' $waveButtonClass)
    if ($groups.Count -gt 1 -or $buttons.Count -gt 1) { throw 'Ambiguous My Wave controls' }
    if ($groups.Count -eq 1 -and $buttons.Count -eq 1 -and $buttons[0].Current.IsEnabled) {
        return $buttons[0]
    }
}

function Test-CurrentWave($document) {
    $buttonType = [System.Windows.Automation.ControlType]::Button
    $context = @(Find-Visible $document $buttonType '' $waveResetClass)
    return ($context.Count -eq 1 -and $context[0].Current.Name -ceq $waveSelectedLabel)
}

function Wait-ClientDocument {
    $startup = [Diagnostics.Stopwatch]::StartNew()
    do {
        $document = Get-Document $clientPath -Restore
        if ($null -ne $document) { return $document }
        if ((Get-RemainingMs) -le 0) { return }
        Wait-Poll
    } while ($startup.ElapsedMilliseconds -lt 4000)
}

function Open-WavePage {
    $document = Wait-ClientDocument
    if ($null -eq $document) { return }
    if ($null -ne (Get-WaveButton $document)) { return $document }
    $homeLinks = @(Find-Visible $document ([System.Windows.Automation.ControlType]::Hyperlink) $homeName)
    if ($homeLinks.Count -ne 1) { return }
    Invoke-Control $homeLinks[0]
    $navigation = [Diagnostics.Stopwatch]::StartNew()
    do {
        Wait-Poll
        $document = Get-Document $clientPath
        if ($null -ne (Get-WaveButton $document)) { return $document }
    } while ($navigation.ElapsedMilliseconds -lt 4000)
}

function Resume-CurrentWave([string]$priorTrack) {
    Add-Type -AssemblyName UIAutomationClient, UIAutomationTypes
    $document = Open-WavePage
    # The page Play/Pause is global. Require the current queue to be My Wave.
    if ($null -eq $document -or !(Test-CurrentWave $document)) { return 'unavailable' }
    $session = Get-Session
    if ($null -eq $session -or (Get-Track $session) -cne $priorTrack) { return 'unavailable' }
    if (Test-Playing $session) { return 'already_playing' }
    return (Resume-Track $priorTrack)
}

function Start-VerifiedClient($path) {
    $flags = $rendererFlags
    if ($ProbeChromiumLog -and $LaunchProbeReport) {
        $log = Join-Path (Split-Path -Parent $LaunchProbeReport) 'chromium-fatal.log'
        $flags += '--enable-logging=file', '--log-level=3', ('--log-file="{0}"' -f $log)
    }
    Start-Process -FilePath $path -WorkingDirectory (Split-Path -Parent $path) -ArgumentList $flags -PassThru
}

function Watch-LaunchProbeWindow($process, $path, $result) {
    $clock = [Diagnostics.Stopwatch]::StartNew()
    $handle = [IntPtr]::Zero
    $visibleSince = 0
    $result.status = 'window_timeout'
    do {
        if ($process.HasExited -and $null -eq $result.exit_code) {
            $result.exit_code = '0x{0:X8}' -f $process.ExitCode
        }
        $window = Get-ClientWindow $path
        $current = if ($window) { $window.MainWindowHandle } else { [IntPtr]::Zero }
        if ($current -ne $handle) {
            $handle = $current
            $visibleSince = $clock.ElapsedMilliseconds
            if ($handle -ne [IntPtr]::Zero -and $null -eq $result.first_window_ms) {
                $result.first_window_ms = $visibleSince
            }
        }
        if ($handle -ne [IntPtr]::Zero -and ($clock.ElapsedMilliseconds - $visibleSince) -ge 3000) {
            $result.status = 'window_stable'
            break
        }
        if ($result.exit_code -and $result.exit_code -ne '0x00000000' -and
            @(Get-ClientProcesses $path).Count -eq 0) {
            $result.status = 'process_exited'
            break
        }
        if ((Get-RemainingMs) -le 150) { break }
        Wait-Poll
    } while ((Get-RemainingMs) -gt 0)
    $result.observed_ms = $clock.ElapsedMilliseconds
}

function Invoke-LaunchProbe {
    $deadline = [DateTimeOffset]::UtcNow.ToUnixTimeMilliseconds() + 10000
    try {
        $path = Get-Handler
        if (!$path) { return }
        Initialize-Media
        if (@(Get-ClientProcesses $path).Count -ne 0 -or @(Get-Matches).Count -ne 0) {
            $launchProbe.status = 'client_already_running'
            return
        }
        $launchProbe.status = 'launch_failed'
        $process = Start-VerifiedClient $path
        Watch-LaunchProbeWindow $process $path $launchProbe
    } catch {
        $launchProbe.hresult = '0x{0:X8}' -f $_.Exception.HResult
    }
}

function Invoke-Wave([switch]$Launch) {
    if ($Launch) {
        Assert-Time
        $script:dispatched = $true
        [Console]::Error.WriteLine('cold_launch_requested')
        if ($ProbeExecutorPath) { $launchProbe.status = 'launch_failed' }
        $launchedProcess = Start-VerifiedClient $clientPath
        [Console]::Error.WriteLine('cold_process_started')
        if ($ProbeExecutorPath) {
            Watch-LaunchProbeWindow $launchedProcess $clientPath $launchProbe
            return 'unconfirmed'
        }
    } else {
        Add-Type -AssemblyName UIAutomationClient, UIAutomationTypes
        if ($null -eq (Open-WavePage)) { return 'unavailable' }
    }

    # The renderer can expose Play before startup has settled.
    $clock = [Diagnostics.Stopwatch]::StartNew()
    $readySince = 0
    $readyId = $null
    $nextSnapshotMs = 0
    $launchFailed = $false
    $windowReady = !$Launch
    $windowHandle = [IntPtr]::Zero
    $windowSince = 0
    while ((Get-RemainingMs) -gt 0) {
        if ($null -ne $launchedProcess -and $launchedProcess.HasExited) {
            [Console]::Error.WriteLine('cold_process_exited')
            [Console]::Error.WriteLine(('cold_exit elapsed_ms={0} exit_code=0x{1:X8}' -f
                $clock.ElapsedMilliseconds, $launchedProcess.ExitCode))
            $launchFailed = $launchedProcess.ExitCode -ne 0
            $launchedProcess = $null
        }
        if (!$windowReady) {
            # Observe native window state before attaching UI Automation to the new renderer.
            $targetWindow = Get-ClientWindow $clientPath
            $handle = if ($null -eq $targetWindow) { [IntPtr]::Zero } else { $targetWindow.MainWindowHandle }
            if ($handle -ne $windowHandle) {
                $windowHandle = $handle
                $windowSince = $clock.ElapsedMilliseconds
            }
            $windowReady = $windowHandle -ne [IntPtr]::Zero -and
                ($clock.ElapsedMilliseconds - $windowSince) -ge 1000
            if ($windowReady) {
                [Console]::Error.WriteLine('cold_window_stable')
                Add-Type -AssemblyName UIAutomationClient, UIAutomationTypes
            }
        }
        $buttonId = $null
        $document = $null
        try {
            if ($windowReady) {
                $document = Get-Document $clientPath -Restore
                $button = Get-WaveButton $document
                $pattern = $null
                if ($null -ne $button -and $button.Current.Name -ceq $playName -and
                    $button.TryGetCurrentPattern([System.Windows.Automation.InvokePattern]::Pattern, [ref]$pattern)) {
                    $buttonId = $button.GetRuntimeId() -join ','
                }
            }
        } catch [System.Windows.Automation.ElementNotAvailableException] {
            # The startup view can be replaced between queries.
        }
        if ($Launch -and $clock.ElapsedMilliseconds -ge $nextSnapshotMs) {
            try {
                $processes = @(Get-ClientProcesses $clientPath)
                $windows = @($processes | Where-Object { $_.MainWindowHandle }).Count
                $sessions = @(Get-Matches).Count
                [Console]::Error.WriteLine(('cold_state elapsed_ms={0} processes={1} windows={2} sessions={3} document={4} play_ready={5}' -f
                    $clock.ElapsedMilliseconds, $processes.Count, $windows, $sessions,
                    [int]($null -ne $document), [int][bool]$buttonId))
                if ($launchFailed -and $clock.ElapsedMilliseconds -ge 2000 -and
                    $processes.Count -eq 0 -and $sessions -eq 0) {
                    return 'unconfirmed'
                }
            } catch {
                [Console]::Error.WriteLine('cold_state_unavailable')
            }
            $nextSnapshotMs = $clock.ElapsedMilliseconds + 2000
        }
        if ($buttonId -and $buttonId -ceq $readyId) {
            if (($clock.ElapsedMilliseconds - $readySince) -ge 1000) { break }
        } else {
            $readyId = $buttonId
            $readySince = $clock.ElapsedMilliseconds
        }
        Wait-Poll
    }
    Assert-Time
    if ($Launch) { [Console]::Error.WriteLine('cold_renderer_ready') }
    Invoke-Control $button -Playback
    if ($Launch) { [Console]::Error.WriteLine('cold_play_invoked') }
    if (Wait-Playback -stableMs 1000 -GetPlaybackControl { Get-WaveButton (Get-Document $clientPath) }) {
        return 'playing'
    }
    return 'unconfirmed'
}

function Invoke-Liked {
    Add-Type -AssemblyName UIAutomationClient, UIAutomationTypes
    $document = Wait-ClientDocument
    if ($null -eq $document) { return 'unavailable' }
    $button = Get-LikedHeader $document
    if ($null -eq $button) {
        $linkType = [System.Windows.Automation.ControlType]::Hyperlink
        $liked = @(Find-Visible $document $linkType $likedName 'BlockHeader_title__5xlx6')
        if ($liked.Count -eq 0) {
            $collection = @(Find-Visible $document $linkType $collectionName)
            if ($collection.Count -ne 1) { return 'unavailable' }
            Invoke-Control $collection[0]
            $navigation = [Diagnostics.Stopwatch]::StartNew()
            do {
                Wait-Poll
                $liked = @(Find-Visible (Get-Document $clientPath) $linkType $likedName 'BlockHeader_title__5xlx6')
            } while ($liked.Count -eq 0 -and $navigation.ElapsedMilliseconds -lt 4000)
        }
        if ($liked.Count -ne 1) { return 'unavailable' }
        Invoke-Control $liked[0]
        $navigation = [Diagnostics.Stopwatch]::StartNew()
        do {
            Wait-Poll
            $button = Get-LikedHeader (Get-Document $clientPath)
        } while ($null -eq $button -and $navigation.ElapsedMilliseconds -lt 4000)
    }
    if ($null -eq $button) { return 'unavailable' }
    $session = Get-Session
    if ($button.Current.Name -ceq $pauseName -and (Test-Playing $session)) { return 'already_playing' }
    if ($button.Current.Name -cne $playName) { return 'unavailable' }
    # The active header identifies the playlist even when both queues start with the same track.
    Invoke-Control $button -Playback
    if (Wait-Playback -stableMs 1000 -GetPlaybackControl { Get-LikedHeader (Get-Document $clientPath) }) {
        return 'playing'
    }
    return 'unconfirmed'
}

function Resume-Track([string]$priorTrack) {
    $session = Get-Session
    if ($null -eq $session) { return 'unavailable' }
    $info = $session.GetPlaybackInfo()
    if ($info.PlaybackStatus -ne 'Paused' -or !$info.Controls.IsPlayEnabled -or
        (Get-Track $session) -cne $priorTrack) { return 'unavailable' }
    Assert-Time
    $script:dispatched = $true
    if ((Wait-WinRT ($session.TryPlayAsync()) ([bool])) -and
        (Wait-Playback -stableMs 1000 -priorTrack $priorTrack -SameTrack)) {
        return 'playing'
    }
    return 'unconfirmed'
}

function Invoke-Request($action) {
    $session = Get-Session
    if ($ProbeExecutorPath -and ($action -ne 'default' -or $null -ne $session)) {
        $launchProbe.status = 'ineligible_probe'
        return 'unavailable'
    }
    if ($action -eq 'pause') {
        if ($null -eq $session) { return 'unavailable' }
        $info = $session.GetPlaybackInfo()
        if ($info.PlaybackStatus -eq 'Paused') { return 'paused' }
        if ($info.PlaybackStatus -ne 'Playing' -or !$info.Controls.IsPauseEnabled) {
            return 'unavailable'
        }
        Assert-Time
        $script:dispatched = $true
        if (!(Wait-WinRT ($session.TryPauseAsync()) ([bool]))) { return 'unconfirmed' }
        while ((Get-RemainingMs) -gt 0) {
            $current = Get-Session
            if ($null -ne $current -and $current.GetPlaybackInfo().PlaybackStatus -eq 'Paused') {
                return 'paused'
            }
            Wait-Poll
        }
        return 'unconfirmed'
    }

    if ($action -eq 'next') {
        if (!(Test-Playing $session) -or !$session.GetPlaybackInfo().Controls.IsNextEnabled) { return 'unavailable' }
        $priorTrack = Get-Track $session
        $session = Get-Session
        if (!$priorTrack -or !(Test-Playing $session) -or !$session.GetPlaybackInfo().Controls.IsNextEnabled -or
            (Get-Track $session) -cne $priorTrack) { return 'unavailable' }
        Assert-Time
        $script:dispatched = $true
        if ((Wait-WinRT ($session.TrySkipNextAsync()) ([bool])) -and (Wait-Playback -stableMs 0 -priorTrack $priorTrack)) {
            return 'playing'
        }
        return 'unconfirmed'
    }

    if ($action -cin @('default', 'resume') -and $null -ne $session) {
        $info = $session.GetPlaybackInfo()
        if ($info.PlaybackStatus -eq 'Playing') { return 'already_playing' }
        if ($info.PlaybackStatus -eq 'Paused') {
            $priorTrack = Get-Track $session
            if ($priorTrack) { return (Resume-Track $priorTrack) }
        } elseif ($info.PlaybackStatus -notin @('Closed', 'Stopped')) {
            return 'unavailable'
        }
    }
    if ($action -eq 'resume') { return 'unavailable' }

    $clientPath = Get-Handler
    if (!$clientPath) { return 'unavailable' }
    if ($action -eq 'liked') { return (Invoke-Liked) }
    $running = @(Get-ClientProcesses $clientPath).Count -gt 0
    if ($ProbeExecutorPath -and $running) {
        $launchProbe.status = 'client_already_running'
        return 'unavailable'
    }
    if (!$running -and @(Get-Matches).Count -ne 0) { return 'unavailable' }
    if ($action -eq 'wave' -and $running) {
        $priorTrack = Get-Track $session
        if ($priorTrack) { return (Resume-CurrentWave $priorTrack) }
    }
    return (Invoke-Wave -Launch:(!$running))
}

if (($ProbeExecutorPath -or $ProbeChromiumLog) -and (!$LaunchProbeReport -or $Inspect)) { exit 2 }
if ($LaunchProbeReport) {
    $launchProbe = [ordered]@{
        status = 'preflight_failed'; exit_code = $null
        first_window_ms = $null; observed_ms = $null
    }
    if (!$ProbeExecutorPath) {
        Invoke-LaunchProbe
        [IO.File]::WriteAllText($LaunchProbeReport, (ConvertTo-Json -Compress -InputObject $launchProbe))
        exit
    }
}

if ($Inspect) {
    $deadline = [DateTimeOffset]::UtcNow.ToUnixTimeMilliseconds() + 5000
    $result = [ordered]@{
        status = 'unavailable'; handler_verified = $false; build = $null
        exact_session_count = $null; exact_session_status = $null; competing_session_count = $null
        client_process_count = $null; renderer_document = $false
    }
    try {
        $path = Get-Handler
        $result.handler_verified = [bool]$path
        if ($path) {
            $result.build = $expectedBuild
            $result.client_process_count = @(Get-ClientProcesses $path).Count
            if ($result.client_process_count -gt 0) {
                Add-Type -AssemblyName UIAutomationClient, UIAutomationTypes
                $result.renderer_document = $null -ne (Get-Document $path)
            }
        }
    } catch {}
    try {
        Initialize-Media
        $sessions = @($manager.GetSessions())
        $targets = @($sessions | Where-Object { $_.SourceAppUserModelId -ceq $appId })
        $result.exact_session_count = $targets.Count
        $result.competing_session_count = $sessions.Count - $targets.Count
        if ($targets.Count -eq 1) {
            $result.exact_session_status = [string]$targets[0].GetPlaybackInfo().PlaybackStatus
        }
    } catch {}
    if ($result.handler_verified -and $null -ne $result.client_process_count -and
        $null -ne $result.exact_session_count -and $result.exact_session_count -le 1) {
        $result.status = 'verified'
    }
    ConvertTo-Json -Compress -InputObject $result
    exit
}

$requestId = ''
$status = 'unavailable'
$dispatched = $false
$mutex = $null
$held = $false
try {
    Add-Type -AssemblyName System.Web.Extensions
    $serializer = [System.Web.Script.Serialization.JavaScriptSerializer]::new()
    $serializer.MaxJsonLength = 1024
    $line = [Console]::ReadLine()
    if ($line -and $line.Length -le 1024) {
        # Require one flat object with exactly three distinct field names.
        $parsed = $serializer.DeserializeObject($line)
        if ($parsed -is [System.Collections.IDictionary] -and
            $parsed['request_id'] -is [string] -and $parsed['request_id'] -cmatch '\A[a-f0-9]{32}\z') {
            $requestId = $parsed['request_id']
            $fields = [regex]::Matches($line, '"([a-z_]+)"\s*:') | ForEach-Object { $_.Groups[1].Value }
            $deadlineValue = $parsed['deadline_ms']
            if ($parsed.Count -eq 3 -and @($fields).Count -eq 3 -and
                (($fields | Sort-Object) -join ',') -ceq 'action,deadline_ms,request_id' -and
                $parsed['action'] -is [string] -and $parsed['action'] -cin @('default', 'wave', 'resume', 'liked', 'next', 'pause') -and
                ($deadlineValue -is [long] -or $deadlineValue -is [int])) {
                $deadline = [long]$deadlineValue
                $now = [DateTimeOffset]::UtcNow.ToUnixTimeMilliseconds()
                if ($deadline -gt $now -and $deadline -le ($now + 30000)) {
                    $sid = [Security.Principal.WindowsIdentity]::GetCurrent().User.Value
                    $mutex = [Threading.Mutex]::new($false, "Local\Jarvis.YandexMusic.$sid")
                    try { $held = $mutex.WaitOne(0) } catch [Threading.AbandonedMutexException] { $held = $true }
                    if ($held) {
                        Initialize-Media
                        $status = Invoke-Request $parsed['action']
                    }
                }
            }
        }
    }
} catch {
    if ($ProbeExecutorPath) { $launchProbe.hresult = '0x{0:X8}' -f $_.Exception.HResult }
    if ($dispatched) { $status = 'unconfirmed' }
} finally {
    if ($held) { $mutex.ReleaseMutex() }
    if ($null -ne $mutex) { $mutex.Dispose() }
}
if ($ProbeExecutorPath) {
    [IO.File]::WriteAllText($LaunchProbeReport, (ConvertTo-Json -Compress -InputObject $launchProbe))
}
ConvertTo-Json -Compress -InputObject ([ordered]@{ request_id = $requestId; status = $status })
