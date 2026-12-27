# 상담 화면(Streamlit)을 끄고 새로 켜는 스크립트 (Windows 전용)
#   재시작:  powershell -NoProfile -ExecutionPolicy Bypass -File <이 파일> -Port 8501
#   끄기만:  위 명령에 -StopOnly
# 이 프로젝트의 화면만 끈다. 포트를 다른 프로그램이 쓰고 있으면 멈추고 알린다.
# 창은 제목이 "trade UI <포트>" 이고 이 스크립트가 띄운 것만 닫는다. VS Code 터미널에서 켠 화면은 서버만 끄고 터미널은 둔다.
param([int]$Port = 8501, [string]$Package = 'simple_project_graph', [switch]$StopOnly)
$ErrorActionPreference = 'Stop'
$project = Split-Path $PSScriptRoot -Parent
$root = (git -C $PSScriptRoot rev-parse --show-toplevel).Trim()
$title = "trade UI $Port"

function Get-Listener { Get-NetTCPConnection -State Listen -LocalPort $Port -ErrorAction SilentlyContinue | Select-Object -First 1 -ExpandProperty OwningProcess }

# 1. 서버 끄기: 그 창에 Ctrl+C 를 보내고, 10초 안에 끝나지 않을 때만 그 서버 프로세스를 멈춘다
$server = Get-Listener
if ($server) {
    $line = (Get-CimInstance Win32_Process -Filter "ProcessId=$server").CommandLine
    if ($line -notmatch 'streamlit' -or $line -notmatch 'trade_compliance_assistant') { Write-Output "포트 $Port 는 다른 프로그램($server)이 쓰고 있어 그대로 둡니다."; exit 1 }
    $code = "Add-Type -Namespace W -Name C -MemberDefinition '[DllImport(""kernel32.dll"")] public static extern bool FreeConsole(); [DllImport(""kernel32.dll"")] public static extern bool AttachConsole(uint p); [DllImport(""kernel32.dll"")] public static extern bool SetConsoleCtrlHandler(System.IntPtr h, bool a); [DllImport(""kernel32.dll"")] public static extern bool GenerateConsoleCtrlEvent(uint e, uint g);'; [void][W.C]::FreeConsole(); if ([W.C]::AttachConsole($server)) { [void][W.C]::SetConsoleCtrlHandler([IntPtr]::Zero, `$true); [void][W.C]::GenerateConsoleCtrlEvent(0, 0); Start-Sleep 1 }"
    $encoded = [Convert]::ToBase64String([Text.Encoding]::Unicode.GetBytes($code))
    Start-Process powershell -WindowStyle Hidden -Wait -ArgumentList '-NoProfile', '-EncodedCommand', $encoded
    for ($i = 0; $i -lt 20 -and (Get-Process -Id $server -ErrorAction SilentlyContinue); $i++) { Start-Sleep -Milliseconds 500 }
    if (Get-Process -Id $server -ErrorAction SilentlyContinue) { Stop-Process -Id $server -Confirm:$false; Write-Output "서버 $server : 응답이 없어 프로세스를 멈췄습니다." }
    else { Write-Output "서버 $server : 정상 종료" }
    Start-Sleep 1
}

# 2. 남은 전용 창 닫기: 제목과 실행 명령이 모두 맞고 안에서 도는 서버가 없는 창만
$closed = 0
foreach ($window in Get-Process powershell -ErrorAction SilentlyContinue | Where-Object { $_.MainWindowTitle -eq $title }) {
    $row = Get-CimInstance Win32_Process -Filter "ProcessId=$($window.Id)"
    $busy = Get-CimInstance Win32_Process -Filter "ParentProcessId=$($window.Id)" | Where-Object { $_.Name -ne 'conhost.exe' }
    if (-not $row -or $row.CommandLine -notlike "*WindowTitle='$title'*" -or $busy) { continue }
    [void]$window.CloseMainWindow()
    if ($window.WaitForExit(5000)) { $closed++ } else { Write-Output "창 $($window.Id) 은 닫히지 않아 그대로 두었습니다." }
}
Write-Output "닫은 창: $closed 개"
if ($StopOnly) { exit 0 }
if (Get-Listener) { Write-Output "포트 $Port 가 아직 쓰이고 있어 새로 켜지 않습니다."; exit 1 }

# 3. 새로 켜기: -NoExit 를 쓰지 않아 서버가 끝나면 창도 함께 닫힌다
$app = "$project\$Package\view\streamlit_app.py"
# 도구가 띄운 창은 "Ctrl+C 무시" 를 물려받아 정상 종료가 안 되므로 먼저 푼다
$listen = "Add-Type -Namespace W -Name C -MemberDefinition '[DllImport(`"kernel32.dll`")] public static extern bool SetConsoleCtrlHandler(System.IntPtr h, bool a);'; [void][W.C]::SetConsoleCtrlHandler([IntPtr]::Zero, `$false)"
$run = "`$host.UI.RawUI.WindowTitle='$title'; $listen; `$env:PYTHONUTF8='1'; & '$root\.venv\Scripts\streamlit.exe' run '$app' --server.port $Port --server.headless true --server.fileWatcherType none"
Start-Process powershell -WorkingDirectory $root -WindowStyle Minimized -ArgumentList '-NoProfile', '-Command', ($run -replace '"', '\"')
for ($i = 0; $i -lt 40; $i++) {
    Start-Sleep -Milliseconds 750
    try { if ((Invoke-WebRequest "http://localhost:$Port/_stcore/health" -UseBasicParsing -TimeoutSec 3).Content -eq 'ok') { Write-Output "새 서버 $(Get-Listener) : http://localhost:$Port 정상"; exit 0 } } catch { }
}
Write-Output "새 서버가 30초 안에 응답하지 않았습니다."
exit 1
