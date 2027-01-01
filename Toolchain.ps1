# Caller supplies candidates in priority order. Return an empty string when
# no single prefix supplies the requested tools, allowing an engine fallback.
function Find-RecompMinGW {
    param([string[]]$Candidates, [switch]$COnly)
    $tools = @('gcc.exe', 'ninja.exe')
    if (!$COnly) { $tools += 'g++.exe' }
    foreach ($directory in $Candidates) {
        if (!$directory) { continue }
        $missing = @($tools | Where-Object {
            !(Test-Path -LiteralPath (Join-Path $directory $_) -PathType Leaf)
        })
        if (!$missing.Count) { return $directory }
    }
    return ''
}

function Get-RecompCompilerArgs {
    param([Parameter(Mandatory)][string]$BinDir, [switch]$COnly)
    if (!(Find-RecompMinGW -Candidates $BinDir -COnly:$COnly)) {
        throw "Incomplete MinGW toolchain in $BinDir"
    }
    $bin = $BinDir.TrimEnd('\','/').Replace('\','/')
    "-DCMAKE_C_COMPILER=$bin/gcc.exe"
    if (!$COnly) { "-DCMAKE_CXX_COMPILER=$bin/g++.exe" }
    "-DCMAKE_MAKE_PROGRAM=$bin/ninja.exe"
}

function Get-RecompVisualStudioArgs {
    $vswhere = Join-Path ${env:ProgramFiles(x86)} "Microsoft Visual Studio\Installer\vswhere.exe"
    if (-not (Test-Path -LiteralPath $vswhere)) {
        throw "Visual Studio Installer's vswhere.exe was not found"
    }

    $installation = & $vswhere -latest -products * `
        -requires Microsoft.VisualStudio.Component.VC.Tools.x86.x64 `
        -property installationPath
    if ($LASTEXITCODE -ne 0 -or -not $installation) {
        throw "A Visual Studio installation with the x64 C++ tools was not found"
    }

    $version = & $vswhere -latest -products * `
        -requires Microsoft.VisualStudio.Component.VC.Tools.x86.x64 `
        -property installationVersion
    $major = ([version]$version).Major
    $generators = @{17 = "Visual Studio 17 2022"; 18 = "Visual Studio 18 2026"}
    if (-not $generators.ContainsKey($major)) { throw "Unsupported Visual Studio generator version: $major" }
    @("-G", $generators[$major], "-DCMAKE_GENERATOR_INSTANCE=$installation")
}
