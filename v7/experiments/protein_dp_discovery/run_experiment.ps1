param(
    [string]$Arch = "sm_75",
    [switch]$VerifyOnly
)

$ErrorActionPreference = "Stop"
$dir = Split-Path -Parent $MyInvocation.MyCommand.Path
Push-Location $dir

try {
    Write-Host "[1/5] Generating deterministic protein homology datasets (zero SW scores)..."
    python gen_protein_datasets.py

    Write-Host "[2/5] Running SWI-Prolog universal axiom self-test..."
    swipl -q -s dp_axioms.pl -g self_test -t halt

    Write-Host "[3/5] Compiling SM75/CUDA DP batch evaluator ($Arch)..."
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

    Write-Host "[4/5] Checking reference baselines and GPU calibration..."
    python check_baselines.py

    if (-not $VerifyOnly) {
        Write-Host "[4b/5] Running 3-seed x 3-arm fair ablation (32,768 GPU evals per arm)..."
        sbcl --noinform --no-sysinit --no-userinit --script logos_dp_search.lisp 42 results_discovery.json
        sbcl --noinform --no-sysinit --no-userinit --script logos_dp_search.lisp 137 results_discovery_s137.json
        sbcl --noinform --no-sysinit --no-userinit --script logos_dp_search.lisp 2026 results_discovery_s2026.json
    }

    Write-Host "[5/5] Running independent multi-seed verification, isomorphism proof check, and pedantic audit..."
    python verify_multiseed.py
    python verify_isomorphism.py
    python pedantic_audit.py
}
finally {
    Pop-Location
}
