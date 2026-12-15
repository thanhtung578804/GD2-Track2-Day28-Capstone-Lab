#Requires -Version 5.1
<#
.SYNOPSIS
    Native Windows PowerShell helper for CP0 setup & pre-flight check.
    Generates .env idempotently from .env.example (without printing secrets)
    and checks Docker, CLI tools, .llm.env, and TEAM.md readiness.
#>

$ErrorActionPreference = "Stop"
$Root = Split-Path -Parent $PSScriptRoot
$EnvExample = Join-Path $Root ".env.example"
$EnvFile = Join-Path $Root ".env"
$LlmEnvExample = Join-Path $Root ".llm.env.example"
$LlmEnvFile = Join-Path $Root ".llm.env"
$TeamFile = Join-Path $Root "TEAM.md"
$LlmKeys = @("LLM_API_KEY", "LLM_MODEL")

function Parse-EnvMap([string]$Path) {
    $map = @{}
    if (-not (Test-Path $Path)) { return $map }
    foreach ($raw in (Get-Content -Path $Path -Encoding UTF8)) {
        $line = $raw.Trim()
        if (-not $line -or $line.StartsWith("#") -or ($line -notmatch "=")) { continue }
        $parts = $line.Split("=", 2)
        $map[$parts[0].Trim()] = $parts[1].Trim()
    }
    return $map
}

function New-HexSecret([int]$NumBytes = 16) {
    $bytes = New-Object byte[] $NumBytes
    $rng = [System.Security.Cryptography.RandomNumberGenerator]::Create()
    try {
        $rng.GetBytes($bytes)
    } finally {
        $rng.Dispose()
    }
    return ([System.BitConverter]::ToString($bytes) -replace "-", "").ToLowerInvariant()
}

if (-not (Test-Path $EnvExample)) {
    Write-Error "Missing $EnvExample"
    exit 1
}

$existing = Parse-EnvMap $EnvFile
$outLines = New-Object System.Collections.Generic.List[string]
$generated = 0
$preserved = 0

foreach ($raw in (Get-Content -Path $EnvExample -Encoding UTF8)) {
    $trimmed = $raw.Trim()
    if (-not $trimmed -or $trimmed.StartsWith("#") -or ($raw -notmatch "=")) {
        $outLines.Add($raw)
        continue
    }
    $parts = $raw.Split("=", 2)
    $key = $parts[0].Trim()
    $defVal = $parts[1].Trim()

    if ($LlmKeys -contains $key) {
        $outLines.Add("$key=")
        continue
    }
    if ($existing.ContainsKey($key) -and $existing[$key]) {
        $outLines.Add("$key=$($existing[$key])")
        $preserved++
    } elseif ($defVal) {
        $outLines.Add("$key=$defVal")
        $preserved++
    } else {
        $secret = switch ($key) {
            "LANGFUSE_ENCRYPTION_KEY" { New-HexSecret 32 }
            "LANGFUSE_PUBLIC_KEY" { "pk-lf-$(New-HexSecret 16)" }
            "LANGFUSE_SECRET_KEY" { "sk-lf-$(New-HexSecret 16)" }
            default { New-HexSecret 16 }
        }
        $outLines.Add("$key=$secret")
        $generated++
    }
}

$utf8NoBom = New-Object System.Text.UTF8Encoding($false)
[System.IO.File]::WriteAllLines($EnvFile, $outLines, $utf8NoBom)
Write-Host "[init-env] .env ready (generated: $generated, preserved: $preserved)" -ForegroundColor Green

if (-not (Test-Path $LlmEnvFile)) {
    if (Test-Path $LlmEnvExample) {
        Copy-Item -Path $LlmEnvExample -Destination $LlmEnvFile
    } else {
        [System.IO.File]::WriteAllLines($LlmEnvFile, @("LLM_API_KEY=", "LLM_MODEL="), $utf8NoBom)
    }
    Write-Host "[init-env] Created .llm.env from .llm.env.example (fill LLM_API_KEY and LLM_MODEL)" -ForegroundColor Yellow
} else {
    Write-Host "[init-env] .llm.env already exists (preserved)" -ForegroundColor Green
}

Write-Host "`n--- CP0 Pre-flight Check ---" -ForegroundColor Cyan

# Check tools
foreach ($cmdName in @("docker", "git", "curl.exe", "jq", "make", "python", "wsl", "bash")) {
    $cmd = Get-Command $cmdName -ErrorAction SilentlyContinue
    if ($cmd) {
        Write-Host "[PASS] Tool '$cmdName': $($cmd.Source)" -ForegroundColor Green
    } else {
        $tag = if ($cmdName -in @("docker", "git")) { "FAIL" } else { "WARN" }
        $color = if ($tag -eq "FAIL") { "Red" } else { "Yellow" }
        Write-Host "[$tag] Tool '$cmdName' not found in Windows PATH" -ForegroundColor $color
    }
}

# Check Docker daemon & Compose
$prevErr = $ErrorActionPreference
$ErrorActionPreference = "Continue"
$dockerInfo = & docker info --format "CPUs={{.NCPU}} MemBytes={{.MemTotal}} OS={{.OSType}} Arch={{.Architecture}}" 2>&1
$dockerRc = $LASTEXITCODE
$composeVer = & docker compose version 2>&1
$composeRc = $LASTEXITCODE
$ErrorActionPreference = $prevErr

if ($dockerRc -eq 0) {
    Write-Host "[PASS] Docker daemon running: $dockerInfo" -ForegroundColor Green
    if ($dockerInfo -match "CPUs=(\d+)\s+MemBytes=(\d+)") {
        $cpus = [int]$Matches[1]
        $memGib = [math]::Round(([double]$Matches[2] / 1GB), 2)
        if ($cpus -ge 6) {
            Write-Host "[PASS] Docker CPUs=$cpus (>= 6)" -ForegroundColor Green
        } else {
            Write-Host "[WARN] Docker CPUs=$cpus (< 6 recommended)" -ForegroundColor Yellow
        }
        if ($memGib -ge 12) {
            Write-Host "[PASS] Docker RAM=$memGib GiB (>= 12 GiB)" -ForegroundColor Green
        } else {
            Write-Host "[WARN] Docker RAM=$memGib GiB (< 12 GiB recommended for full 22 containers; ok for Role 1 profile)" -ForegroundColor Yellow
        }
    }
} else {
    Write-Host "[FAIL] Docker daemon is not running. Start Docker Desktop (>= 12 GiB RAM, 6 CPUs)." -ForegroundColor Red
}

if ($composeRc -eq 0) {
    Write-Host "[PASS] $composeVer" -ForegroundColor Green
} else {
    Write-Host "[FAIL] docker compose v2 unavailable" -ForegroundColor Red
}

# Check .llm.env
$llmMap = Parse-EnvMap $LlmEnvFile
if (-not (Test-Path $LlmEnvFile)) {
    Write-Host "[FAIL] .llm.env missing. Copy .llm.env.example -> .llm.env and fill LLM_API_KEY + LLM_MODEL." -ForegroundColor Red
} elseif (-not $llmMap["LLM_API_KEY"] -or -not $llmMap["LLM_MODEL"]) {
    Write-Host "[FAIL] .llm.env exists but LLM_API_KEY or LLM_MODEL is empty." -ForegroundColor Red
} else {
    Write-Host "[PASS] .llm.env present (LLM_MODEL=$($llmMap['LLM_MODEL']))" -ForegroundColor Green
}

# Check TEAM.md (ASCII-safe placeholder check so PowerShell 5.1 does not mangle UTF-8)
if ((Test-Path $TeamFile) -and ((Get-Content $TeamFile -Raw -Encoding UTF8) -match "_\([^)]+\)_")) {
    Write-Host "[WARN] TEAM.md still contains placeholder row - fill member info" -ForegroundColor Yellow
} else {
    Write-Host "[PASS] TEAM.md updated" -ForegroundColor Green
}
