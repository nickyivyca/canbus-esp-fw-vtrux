# Baseline part C builds (baseline_run_list.md): clean builds of one commit, one
# build directory each, in a tree nobody else uses. Run from Windows PowerShell:
#
#   & <worktree>\gen-inhibit\tools\bench\baseline_builds.ps1 -Tree <WiCAN tree: a worktree's gen-inhibit/firmware> -Out <log dir> -Builds man,rt,rxq
#
# Set IDF_PATH, IDF_TOOLS_PATH (since port step 1d, ESP-IDF v5.4.2's own tools
# folder; local-paths.md) and GI_IDF_PYTHON first; the script exports ESP-IDF.
#
# Since port stage (b) (2026-11-28, the gen-inhibit reviewer's item after merge
# 0cf80b88) each build is the shared tooling's dev build of one variant
# (shared/tools R31): `py -3.14 -B gen-inhibit/vtrux_tools.py build <name>`, the
# tree's own launcher, run from that worktree's root, which builds in
# <Tree>\build\<name>. The names, and the CMake options each is built with, are
# the tree's own vtrux_build.json "variants", not a table here.
#
# Each build: git status and HEAD before, the check-env command and its output,
# the build command, its full output, start/end times and exit code, to
# <Out>\build_<name>.txt. A build directory that already exists is refused
# rather than reused (each must be a clean build; R31 itself reconfigures an
# existing one).
#
# check-env (shared/tools R32) before each build, from port step 1d (user,
# 2026-11-03: every gen-inhibit build passes the check; AGENTS.md "One IDF
# version from gen-inhibit's port step 1d"): `py -3.14 -B gen-inhibit/vtrux_tools.py
# check-env`, the tree's own launcher (the one beside -Tree, so the commit under
# build's), run from that worktree's root in the exported shell. If it exits
# non-zero, or the launcher is not there, the build is refused: no build
# directory, the build command never run, and the script exits 3. A tree from
# before 1d, whose launcher has no check-env, is refused the same way.
# A name the tree's vtrux_build.json does not list is refused (exit 2) and the
# others go on. A prod build is the shared tooling's release build
# (gen-inhibit/vtrux_tools.py release), not this.
param(
    [Parameter(Mandatory=$true)][string]$Tree,
    [Parameter(Mandatory=$true)][string]$Out,
    [Parameter(Mandatory=$true)][string[]]$Builds
)

# Under -File a comma list arrives as one string.
$Builds = @($Builds | ForEach-Object { $_ -split "," } | Where-Object { $_ })

New-Item -ItemType Directory -Force $Out | Out-Null
$Out = (Resolve-Path $Out).Path
if (-not $env:IDF_PATH) { throw "set IDF_PATH to the ESP-IDF tree (tools-reference.md)" }
if (-not $env:GI_IDF_PYTHON) { throw "set GI_IDF_PYTHON to the 32-bit Python 3.11 folder export.ps1 needs (tools-reference.md)" }
$env:PATH = "$env:GI_IDF_PYTHON;" + $env:PATH
. "$env:IDF_PATH\export.ps1" | Out-Null

New-Item -ItemType Directory -Force $Out | Out-Null
# Absolute, because the build itself runs from the worktree's root.
$Out = (Resolve-Path $Out).Path
$Tree = (Resolve-Path $Tree).Path
# The tree's own launcher, gen-inhibit/vtrux_tools.py, and its worktree's root.
$Launcher = Join-Path (Split-Path -Parent $Tree) "vtrux_tools.py"
$Root = Split-Path -Parent (Split-Path -Parent $Tree)
# The tree's variants (shared/tools R31): the names its vtrux_build.json lists.
$VariantsFile = Join-Path $Tree "vtrux_build.json"
if (-not (Test-Path -LiteralPath $VariantsFile -PathType Leaf)) { throw "no variants file $VariantsFile" }
$Variants = @((Get-Content -Raw -LiteralPath $VariantsFile | ConvertFrom-Json).variants.PSObject.Properties.Name)
if ($Variants.Count -eq 0) { throw "no variants in $VariantsFile" }
$rc = 0
foreach ($b in $Builds) {
    if ($Variants -notcontains $b) { Write-Output "unknown variant $b (variants: $($Variants -join ', '))"; $rc = 2; continue }
    $dir = Join-Path (Join-Path $Tree "build") $b
    $log = Join-Path $Out ("build_" + $b + ".txt")
    if (Test-Path $dir) { Write-Output "$b : $dir exists, refused"; $rc = 2; continue }
    $head = (git -C $Tree rev-parse HEAD)
    $st = (git -C $Tree status --porcelain) -join "; "
    "git status before: [$st] HEAD $head" | Out-File -Encoding utf8 $log
    "check-env: py -3.14 -B $Launcher check-env (in $Root)" | Out-File -Encoding utf8 -Append $log
    if (-not (Test-Path -LiteralPath $Launcher -PathType Leaf)) {
        "check-env: no launcher at $Launcher; refused, nothing built" | Out-File -Encoding utf8 -Append $log
        Write-Output "$b : no launcher at $Launcher, check-env refused, nothing built"
        $rc = 3; continue
    }
    Push-Location $Root
    & py -3.14 -B $Launcher check-env *>&1 | ForEach-Object { "$_" } | Out-File -Encoding utf8 -Append $log
    $envrc = $LASTEXITCODE
    Pop-Location
    "check-env exit: $envrc" | Out-File -Encoding utf8 -Append $log
    if ($envrc -ne 0) {
        "check-env refused; nothing built" | Out-File -Encoding utf8 -Append $log
        Write-Output "$b : check-env refused (exit $envrc), nothing built"
        $rc = 3; continue
    }
    "command: py -3.14 -B $Launcher build $b (in $Root)" | Out-File -Encoding utf8 -Append $log
    $t0 = Get-Date
    "start: $($t0.ToString('yyyy-MM-dd HH:mm:ss'))" | Out-File -Encoding utf8 -Append $log
    Push-Location $Root
    & py -3.14 -B $Launcher build $b *>&1 | ForEach-Object { "$_" } | Out-File -Encoding utf8 -Append $log
    $code = $LASTEXITCODE
    Pop-Location
    $t1 = Get-Date
    "end: $($t1.ToString('yyyy-MM-dd HH:mm:ss'))  seconds $([int]($t1 - $t0).TotalSeconds)" | Out-File -Encoding utf8 -Append $log
    "build exit: $code" | Out-File -Encoding utf8 -Append $log
    Write-Output ("{0}: exit {1}, {2} s, {3} to {4}" -f $b, $code, [int]($t1 - $t0).TotalSeconds, $t0.ToString('HH:mm:ss'), $t1.ToString('HH:mm:ss'))
    if ($code -ne 0 -and $rc -eq 0) { $rc = 1 }
}
exit $rc
