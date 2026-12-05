# webmcp-forge - one wrapper for every tool of the project (Windows PowerShell 5.1 and PowerShell 7).
# Example:  .\webmcp-forge scan https://example.com --site-id x   ==   uv run webmcp-forge-scan https://example.com --site-id x
# It goes to packages\, turns UTF-8 on, loads .env for the model commands, then runs the tool.
# It never adds a flag for you (no --approve, --allow-writes, --allow-mutations, --permission).
# Run `.\webmcp-forge help` for the list of names. Paths stay relative to packages\.

$ErrorActionPreference = 'Stop'
$root = $PSScriptRoot
$gen = Join-Path $root 'packages'
$all = @($args)

# short name -> the tool (and fixed words that come before your arguments)
$tools = [ordered]@{
    'scan'       = @('webmcp-forge-scan')
    'explore'    = @('webmcp-forge-explore')
    'draft'      = @('webmcp-forge-draft')
    'replay'     = @('webmcp-forge-replay')
    'review'     = @('webmcp-forge-publish', 'review')
    'publish'    = @('webmcp-forge-publish', 'publish')
    'owner-page' = @('webmcp-forge-publish', 'owner-page')
    'sign-off'   = @('webmcp-forge-publish', 'sign-off')
    'serve'      = @('webmcp-forge-publish', 'serve')
    'upload'     = @('webmcp-forge-publish', 'upload')
    'rollback'   = @('webmcp-forge-publish', 'rollback')
    'off'        = @('webmcp-forge-publish', 'off')
    'signing-key' = @('webmcp-forge-publish', 'signing-key')
    'build-loader' = @('webmcp-forge-publish', 'build-loader')
    'upload-loader' = @('webmcp-forge-publish', 'upload-loader')
    'drift'      = @('webmcp-forge-drift')
    'try'        = @('webmcp-forge-try')
    'run'        = @('webmcp-forge-run')
}

function Show-Help {
    @'
webmcp-forge - one command for every tool of the project (run from the repo root).

  webmcp-forge <name> [the arguments of the tool, unchanged]
  webmcp-forge <name> --help        shows the help of the tool itself

Names:
  setup       uv sync + install the Chromium of Playwright (only when you call it)
  scan        webmcp-forge-scan: scan a site into a site map
  explore     webmcp-forge-explore: scan a site by using it (uses a model, costs money)
  draft       webmcp-forge-draft: write a draft from a site map (uses a model, costs money)
  replay      webmcp-forge-replay: replay the safe tools of a draft once
  review      webmcp-forge-publish review: build the review page
  publish     webmcp-forge-publish publish: check a draft, with --approve write its manifest
  owner-page  webmcp-forge-publish owner-page: build the page for the site owner
  sign-off    webmcp-forge-publish sign-off: write the owner's sign-off
  serve       webmcp-forge-publish serve: serve the manifests and the loader
  upload      webmcp-forge-publish upload: put a published manifest on the CDN
  rollback    webmcp-forge-publish rollback: put an earlier live manifest back
  off         webmcp-forge-publish off: the kill switch for a live manifest
  signing-key webmcp-forge-publish signing-key: print the line that builds the KMS signing key into the loader (#41)
  build-loader webmcp-forge-publish build-loader: build loader/webmcp-forge-loader.js from loader/src/
  upload-loader webmcp-forge-publish upload-loader: put the loader on the CDN (versioned, with its hash)
  drift       webmcp-forge-drift: check a live manifest against its site
  try         webmcp-forge-try: run the tools of a plan and show what they did
  run         webmcp-forge-run: the RUN FOLDER and its page (collect, page, new); run ui starts a whole run from a web page (uses a model, costs money).
  test        the fast tests (uv run pytest -m "not browser" -q)
  help        this list

Paths are relative to packages\ (the wrapper goes there first).
The wrapper never adds a flag for you: --approve, --allow-writes, --allow-mutations and
--permission are always yours to type.
'@ | Write-Output
}

if ($all.Count -eq 0 -or $all[0] -in @('help', '-h', '--help', '/?')) { Show-Help; exit 0 }

$name = [string]$all[0]
$rest = @()
if ($all.Count -gt 1) { $rest = @($all[1..($all.Count - 1)]) }
$wantsHelp = (($rest -contains '--help') -or ($rest -contains '-h'))

if (-not (($tools.Contains($name)) -or $name -eq 'setup' -or $name -eq 'test')) {
    Write-Output "webmcp-forge: unknown name '$name'. Run 'webmcp-forge help' for the list."
    exit 2
}

# the files named by --permission, --plan and --seed must exist (relative to packages\)
for ($i = 0; $i -lt $rest.Count; $i++) {
    $a = [string]$rest[$i]
    $file = $null
    $flag = $null
    foreach ($f in @('--permission', '--plan', '--seed')) {
        if ($a -eq $f) {
            $flag = $f
            if ($i + 1 -lt $rest.Count) { $file = [string]$rest[$i + 1] }
        } elseif ($a.StartsWith($f + '=')) {
            $flag = $f
            $file = $a.Substring($f.Length + 1)
        }
    }
    $target = $file
    if ($file -and -not [System.IO.Path]::IsPathRooted($file)) { $target = Join-Path $gen $file }
    if ($flag -and $file -and -not (Test-Path -LiteralPath $target)) {
        Write-Output "webmcp-forge: $flag file not found: $file (paths are relative to packages\)"
        exit 2
    }
}

if (-not (Get-Command uv -ErrorAction SilentlyContinue)) {
    Write-Output "webmcp-forge: 'uv' is not on PATH. Install it first: https://docs.astral.sh/uv/getting-started/installation/ (this wrapper never installs anything)."
    exit 3
}

# which commands use a model
$usesModel = ($name -eq 'explore') -or ($name -eq 'draft') -or
    (($name -eq 'replay') -and (($rest -contains '--repair') -or ($rest -like '--repair=*'))) -or
    (($name -eq 'run') -and ($rest.Count -gt 0) -and ($rest[0] -eq 'ui'))

Write-Output 'running in packages\ (paths are relative to it)'
$env:PYTHONUTF8 = '1'

# .env: load it without printing it. WEBMCP_FORGE_ENV_FILE is for the tests only.
$loaded = @()
if ($usesModel -and -not $wantsHelp) {
    $envFile = $env:WEBMCP_FORGE_ENV_FILE
    if (-not $envFile) { $envFile = Join-Path $gen '.env' }
    if (Test-Path -LiteralPath $envFile) {
        foreach ($line in (Get-Content -LiteralPath $envFile -Encoding UTF8)) {
            $t = $line.Trim()
            if ($t -eq '' -or $t.StartsWith('#')) { continue }
            if ($t.StartsWith('export ')) { $t = $t.Substring(7).Trim() }
            $eq = $t.IndexOf('=')
            if ($eq -lt 1) { continue }
            $k = $t.Substring(0, $eq).Trim()
            $v = $t.Substring($eq + 1).Trim()
            if ($v.Length -ge 2 -and (($v.StartsWith('"') -and $v.EndsWith('"')) -or ($v.StartsWith("'") -and $v.EndsWith("'")))) {
                $v = $v.Substring(1, $v.Length - 2)
            }
            # .env only fills what is not set yet: your own shell wins, and an empty value is skipped
            if ($v -eq '' -or [Environment]::GetEnvironmentVariable($k, 'Process')) { continue }
            [Environment]::SetEnvironmentVariable($k, $v, 'Process')
            $loaded += $k
        }
    }
    Write-Output 'this uses a model and costs money'
}

# the commands to run, each one: arguments for uv
$jobs = @()
if ($name -eq 'setup') {
    $jobs += , @('sync')
    $jobs += , @('run', 'playwright', 'install', 'chromium')
} elseif ($name -eq 'test') {
    $jobs += , (@('run', 'pytest', '-m', 'not browser', '-q') + $rest)
} else {
    $jobs += , (@('run') + $tools[$name] + $rest)
}

if ($env:WEBMCP_FORGE_DRY_RUN) {
    # tests only: show what would run, run nothing
    if ($loaded.Count -gt 0) { Write-Output ('env loaded: ' + ($loaded -join ', ')) }
    foreach ($j in $jobs) { Write-Output ('DRY RUN: uv ' + ($j -join ' ')) }
    exit 0
}

# UTF-8 console on Windows only; put the old code page back at the end
$oldCp = $null
if ($env:OS -eq 'Windows_NT') {
    $m = [regex]::Match((& chcp.com 2>$null | Out-String), '(\d+)')
    if ($m.Success) { $oldCp = $m.Groups[1].Value }
    & chcp.com 65001 | Out-Null
}

$code = 0
Push-Location $gen
try {
    foreach ($j in $jobs) {
        & uv @j
        $code = $LASTEXITCODE
        if ($code -ne 0) { break }
    }
} finally {
    Pop-Location
    if ($oldCp) { & chcp.com $oldCp | Out-Null }
}
exit $code
