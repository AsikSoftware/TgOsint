# Проба своего мультиплексора вместо службы Apple — на ОДНОЙ машине, не на сети точек.
#
# Что делает `start`: скачивает netmuxd (открытая замена usbmuxd, LGPL-2.1) с GitHub,
# сверяет контрольную сумму, останавливает «Apple Mobile Device Service» и запускает
# netmuxd в отдельном окне на том же порту 127.0.0.1:27015. Драйвер Apple остаётся —
# netmuxd работает поверх него, как и служба Apple. Касса ничего не замечает: порт жив.
# `stop` — убирает netmuxd и возвращает службу Apple. `status` — кто сейчас держит порт.
#
# Порядок пробы: закрыть кассу → start → открыть кассу → прогнать 3–5 телефонов
# (разные iOS) → сравнить отчёты с обычными → закрыть кассу → stop.
# Запускать от администратора:  powershell -ExecutionPolicy Bypass -File netmuxd_trial.ps1 start
param([ValidateSet("start", "stop", "status")] [string]$Mode = "start")

$ErrorActionPreference = "Stop"
$Service = "Apple Mobile Device Service"
$Port = 27015
$Version = "v0.4.4"
$Dir = Join-Path $env:LOCALAPPDATA "Pintel\netmuxd_trial"
$Builds = @{
    "AMD64" = @{ name = "netmuxd-x86_64-pc-windows-msvc.zip";
                 sha = "22ce6170c066a626a8c6fa008d515067562760182a6e21d2533ff4b78fc2422b" }
    "ARM64" = @{ name = "netmuxd-aarch64-pc-windows-msvc.zip";
                 sha = "54ee8764202d30d17ea55b17937cc4a675e881cfc09227ee897404e0b4593284" }
}

function Say($t) { Write-Host $t }
function Admin { ([Security.Principal.WindowsPrincipal][Security.Principal.WindowsIdentity]::GetCurrent()
                 ).IsInRole([Security.Principal.WindowsBuiltInRole]::Administrator) }
function PortOwner {
    $c = Get-NetTCPConnection -LocalPort $Port -State Listen -ErrorAction SilentlyContinue | Select-Object -First 1
    if (-not $c) { return $null }
    $p = Get-Process -Id $c.OwningProcess -ErrorAction SilentlyContinue
    if ($p) { "$($p.ProcessName) (pid $($p.Id))" } else { "pid $($c.OwningProcess)" }
}
function WaitPort($want, $seconds) {
    for ($i = 0; $i -lt $seconds * 2; $i++) {
        $o = PortOwner
        if ($want -and $o) { return $o }
        if (-not $want -and -not $o) { return $true }
        Start-Sleep -Milliseconds 500
    }
    return $null
}
function ServiceState { (Get-Service -Name $Service -ErrorAction SilentlyContinue).Status }

function Status {
    Say "Служба Apple: $(if (ServiceState) { ServiceState } else { 'не установлена' })"
    $o = PortOwner
    Say "Порт ${Port}: $(if ($o) { $o } else { 'никто не слушает' })"
    $n = Get-Process -Name netmuxd -ErrorAction SilentlyContinue
    Say "netmuxd: $(if ($n) { 'работает, pid ' + ($n.Id -join ', ') } else { 'не запущен' })"
    $log = Join-Path $Dir "netmuxd_trial.log"
    if (Test-Path $log) { Say "Журнал: $log"; Say "--- последние строки ---"; Get-Content $log -Tail 15 }
}

function Start-Trial {
    if (-not (Admin)) { throw "Нужны права администратора: запустите PowerShell от администратора." }
    if (Get-Process -Name pintel-kiosk -ErrorAction SilentlyContinue) {
        throw "Сначала закройте кассу (pintel-kiosk): пока порт меняет хозяина, она сама поднимет службу Apple."
    }
    $arch = $env:PROCESSOR_ARCHITECTURE
    if (-not $Builds.ContainsKey($arch)) { throw "Для архитектуры $arch сборки netmuxd нет." }
    $b = $Builds[$arch]
    New-Item -ItemType Directory -Force -Path $Dir | Out-Null
    $zip = Join-Path $Dir $b.name
    if (-not (Test-Path $zip) -or (Get-FileHash $zip -Algorithm SHA256).Hash.ToLower() -ne $b.sha) {
        Say "Скачиваем netmuxd $Version ($arch)…"
        Invoke-WebRequest -Uri "https://github.com/jkcoxson/netmuxd/releases/download/$Version/$($b.name)" -OutFile $zip
    }
    $have = (Get-FileHash $zip -Algorithm SHA256).Hash.ToLower()
    if ($have -ne $b.sha) { Remove-Item $zip -Force; throw "Контрольная сумма архива не сошлась — файл удалён, ничего не запущено." }
    Expand-Archive -Path $zip -DestinationPath $Dir -Force
    $exe = Join-Path $Dir "netmuxd.exe"
    if (-not (Test-Path $exe)) { throw "В архиве нет netmuxd.exe" }

    if (Get-Process -Name netmuxd -ErrorAction SilentlyContinue) { Say "netmuxd уже работает."; Status; return }
    if ((ServiceState) -eq "Running") {
        Say "Останавливаем службу Apple…"
        Stop-Service -Name $Service -Force
        if (-not (WaitPort $false 15)) { throw "Порт $Port так и занят: $(PortOwner)" }
    }
    $log = Join-Path $Dir "netmuxd_trial.log"
    $env:RUST_LOG = "info"
    # --disable-mdns: телефоны по сети нам не нужны, только кабель. Окно оставляем видимым —
    # так видно, что он живой; журнал ошибок пишется в файл.
    Start-Process -FilePath $exe -ArgumentList "--disable-mdns" -WorkingDirectory $Dir `
        -RedirectStandardError $log -WindowStyle Minimized
    $o = WaitPort $true 10
    if (-not $o) { Say "netmuxd не занял порт $Port за 10 с. Возвращаем службу Apple."; Stop-Trial; throw "проба не началась — смотрите $log" }
    Say "Готово: порт $Port держит $o. Служба Apple остановлена (вернётся по `stop`)."
    Say "Теперь откройте кассу и прогоните телефоны. Журнал: $log"
}

function Stop-Trial {
    if (-not (Admin)) { throw "Нужны права администратора." }
    Get-Process -Name netmuxd -ErrorAction SilentlyContinue | Stop-Process -Force
    WaitPort $false 10 | Out-Null
    if (ServiceState) {
        Say "Запускаем службу Apple…"
        Start-Service -Name $Service
        $o = WaitPort $true 20
        Say $(if ($o) { "Служба Apple вернулась: порт $Port держит $o." } else { "Служба Apple запущена, но порт $Port молчит — нажмите в кассе «Починить связь»." })
    } else { Say "Службы Apple на этой машине нет — касса поставит её сама кнопкой «Починить связь»." }
}

switch ($Mode) {
    "start"  { Start-Trial }
    "stop"   { Stop-Trial }
    "status" { Status }
}
