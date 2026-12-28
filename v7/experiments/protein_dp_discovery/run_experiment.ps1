param(
    [string]$Arch = "sm_75",
    [switch]$VerifyOnly
)

$ErrorActionPreference = "Stop"
$dir = Split-Path -Parent $MyInvocation.MyCommand.Path
Push-Location $dir

try {
    Write-Host "[1/6] Generating deterministic protein homology datasets (zero SW scores)..."
    python gen_protein_datasets.py

    Write-Host "[2/6] Running SWI-Prolog universal axiom self-test..."
    swipl -q -s dp_axioms.pl -g self_test -t halt

    Write-Host "[3/6] Compiling SM75/CUDA DP batch evaluator ($Arch)..."
    if (-not (Get-Command cl.exe -ErrorAction SilentlyContinue)) {
        $vsWhere = "${env:ProgramFiles(x86)}\Microsoft Visual Studio\Installer\vswhere.exe"
        if (Test-Path $vsWhere) {
            $vsPath = & $vsWhere -version "[16.0,18.0)" -latest -products * -requires Microsoft.VisualStudio.Component.VC.Tools.x86.x64 -property installationPath
            $vcvars = Join-Path $vsPath "VC\Auxiliary\Build\vcvars64.bat"
            if (Test-Path $vcvars) {
                $envOut = cmd /c "`"$vcvars`" >nul && set"
                foreach ($line in $envOut) {
                    if ($line -match "^([^=]+)=(.*)$") {
                        [System.Environment]::SetEnvironmentVariable($matches[1], $matches[2], "Process")
                    }
                }
            }
        }
    }
    nvcc --shared -O3 "-arch=$Arch" -o dp_gpu_eval.dll dp_gpu_eval.cu
    if ($LASTEXITCODE -ne 0) { throw "nvcc build failed" }

    Write-Host "[4/6] Checking reference baselines and GPU calibration..."
    python check_baselines.py

    if (-not $VerifyOnly) {
        Write-Host "[4b/6] Running 3-seed x 5-arm ablation (32k equal-budget + random_with_prolog + 65k equal-time)..."
        sbcl --noinform --no-sysinit --no-userinit --script logos_dp_search.lisp 42 results_discovery.json
        sbcl --noinform --no-sysinit --no-userinit --script logos_dp_search.lisp 137 results_discovery_s137.json
        sbcl --noinform --no-sysinit --no-userinit --script logos_dp_search.lisp 2026 results_discovery_s2026.json
        sbcl --noinform --no-sysinit --no-userinit --script logos_dp_search.lisp 42 results_extra_s42.json extra
        sbcl --noinform --no-sysinit --no-userinit --script logos_dp_search.lisp 137 results_extra_s137.json extra
        sbcl --noinform --no-sysinit --no-userinit --script logos_dp_search.lisp 2026 results_extra_s2026.json extra
    }

    Write-Host "[5/6] Running multi-seed verification, isomorphism check, 400-aa audit, and real Swiss-Prot check..."
    python verify_multiseed.py
    python verify_isomorphism.py
    python pedantic_audit.py
    python verify_real_proteins.py

    Write-Host "[6/6] Checking machine-verified Lean 4 proof (proofs/SmithWaterman.lean)..."
    $leanExe = $null
    if (Get-Command lean -ErrorAction SilentlyContinue) { $leanExe = "lean" }
    elseif (Test-Path "$env:USERPROFILE\.elan\bin\lean.exe") { $leanExe = "$env:USERPROFILE\.elan\bin\lean.exe" }
    if ($leanExe) {
        Push-Location (Join-Path $dir "..\..\..\proofs")
        try {
            & $leanExe -DwarningAsError=true SmithWaterman.lean
            if ($LASTEXITCODE -ne 0) { throw "Lean proof check failed" }
        } finally { Pop-Location }
    } else {
        Write-Host "  (lean not found on PATH or ~/.elan/bin; skipping Lean 4 verification)"
    }
}
finally {
    Pop-Location
}
