# Build a child environment without changing the developer's shell.
function Get-RecompChildEnvironment {
    param([string[]]$Directories = @(), [System.Collections.IDictionary]$Environment = [Environment]::GetEnvironmentVariables())
    $child = @{}
    foreach ($key in $Environment.Keys) { $child[$key] = $Environment[$key] }
    $entries = @($Directories | Where-Object { $_ })
    if ($child['PATH']) { $entries += $child['PATH'] }
    $child['PATH'] = $entries -join [IO.Path]::PathSeparator
    return $child
}

# Resolve junctions as well as the last component on Windows PowerShell 5.1.
function Get-RecompPhysicalPath {
    param([string]$Path, [int]$Links = 0)
    if ($Links -gt 40) { throw "Too many symbolic links in $Path" }
    $item = Get-Item -LiteralPath $Path -ErrorAction Stop
    $full = $item.FullName
    while ($item) {
        if ($item.Attributes -band [IO.FileAttributes]::ReparsePoint) {
            $target = [string](@($item.Target)[0])
            if (!$target) { throw "Cannot resolve link at $($item.FullName)" }
            if (![IO.Path]::IsPathRooted($target)) {
                $target = Join-Path (Split-Path -Parent $item.FullName) $target
            }
            return Get-RecompPhysicalPath ($target + $full.Substring($item.FullName.Length)) ($Links + 1)
        }
        if ($item -is [IO.FileInfo]) { $item = $item.Directory } else { $item = $item.Parent }
    }
    return $full
}

function Resolve-RecompExecutable {
    param([Parameter(Mandatory)][string]$Name, [string]$BinDir,
          [System.Collections.IDictionary]$Environment = [Environment]::GetEnvironmentVariables())
    $explicit = $PSBoundParameters.ContainsKey('BinDir')
    if ($explicit -and !$BinDir) { throw "Empty SDK bin directory" }
    $names = @($Name)
    if (![IO.Path]::GetExtension($Name)) { $names += "$Name.exe" }
    $direct = [IO.Path]::IsPathRooted($Name)
    if ($explicit) { $roots = @($BinDir) }
    elseif ($direct -or (Split-Path $Name -Parent)) { $roots = @('.') }
    else { $roots = ([string]$Environment['PATH']).Split([IO.Path]::PathSeparator) }
    foreach ($root in $roots) {
        if (!$root -or !(Test-Path -LiteralPath $root -PathType Container)) { continue }
        foreach ($leaf in $names) {
            $file = if ($direct) { $leaf } else { Join-Path $root $leaf }
            if (!(Test-Path -LiteralPath $file -PathType Leaf)) { continue }
            $full = (Get-Item -LiteralPath $file).FullName
            if ($explicit) {
                $base = (Get-Item -LiteralPath $root).FullName.TrimEnd('\','/') + [IO.Path]::DirectorySeparatorChar
                $real = (Get-RecompPhysicalPath $root).TrimEnd('\','/') + [IO.Path]::DirectorySeparatorChar
                if (!$full.StartsWith($base, [StringComparison]::OrdinalIgnoreCase) -or
                    !(Get-RecompPhysicalPath $full).StartsWith($real, [StringComparison]::OrdinalIgnoreCase)) {
                    throw "$Name escapes selected bin directory $root"
                }
            }
            return $full
        }
    }
    throw "Missing tool $Name in selected search path $BinDir"
}

function Get-RecompAndroidSdk {
    param([string]$Directory, [string[]]$Candidates = @(),
          [System.Collections.IDictionary]$Environment = [Environment]::GetEnvironmentVariables(),
          [switch]$AllowMissing)
    $homePath = $Environment['ANDROID_HOME']
    $sdkRoot = $Environment['ANDROID_SDK_ROOT']
    if (!$Directory -and $homePath -and $sdkRoot -and
        (Get-RecompPhysicalPath $homePath) -ne (Get-RecompPhysicalPath $sdkRoot)) {
        throw 'ANDROID_HOME and ANDROID_SDK_ROOT point to different SDKs'
    }
    foreach ($choice in @($Directory, $homePath, $sdkRoot)) {
        if (!$choice) { continue }
        if (!(Test-Path -LiteralPath $choice -PathType Container)) { throw "Missing Android SDK: $choice" }
        return (Get-Item -LiteralPath $choice).FullName
    }
    foreach ($choice in $Candidates) {
        if ($choice -and (Test-Path -LiteralPath $choice -PathType Container)) {
            return (Get-Item -LiteralPath $choice).FullName
        }
    }
    if ($AllowMissing) { return '' }
    throw 'Select an Android SDK using ANDROID_HOME or ANDROID_SDK_ROOT'
}

function Find-RecompMinGW {
    param([string[]]$Candidates, [switch]$COnly, [string]$BinDir, [string[]]$EnvironmentNames = @(),
          [System.Collections.IDictionary]$Environment = [Environment]::GetEnvironmentVariables())
    $tools = @('gcc.exe', 'ninja.exe')
    if (!$COnly) { $tools += 'g++.exe' }
    if (!$BinDir) {
        foreach ($key in $EnvironmentNames) {
            if ($Environment[$key]) { $BinDir = $Environment[$key]; break }
        }
    }
    if ($BinDir) { $Candidates = @($BinDir) }
    foreach ($directory in $Candidates) {
        if (!$directory) { continue }
        try {
            foreach ($tool in $tools) { $null = Resolve-RecompExecutable -Name $tool -BinDir $directory }
            return $directory
        } catch {
            if ($BinDir) { throw }
        }
    }
    return ''
}

function Get-RecompCompilerArgs {
    param([Parameter(Mandatory)][string]$BinDir, [switch]$COnly, [string]$Build,
          [string]$CC = 'gcc.exe', [string]$CXX = 'g++.exe', [string]$Ninja = 'ninja.exe',
          [string]$Launcher)
    $tools = [ordered]@{ C_COMPILER = $CC }
    if (!$COnly) { $tools.CXX_COMPILER = $CXX }
    if ($Ninja) { $tools.MAKE_PROGRAM = $Ninja }
    if ($Launcher) {
        $tools.C_COMPILER_LAUNCHER = $Launcher
        if (!$COnly) { $tools.CXX_COMPILER_LAUNCHER = $Launcher }
    }
    $cache = @{}
    if ($Build -and (Test-Path -LiteralPath (Join-Path $Build 'CMakeCache.txt') -PathType Leaf)) {
        foreach ($line in Get-Content -LiteralPath (Join-Path $Build 'CMakeCache.txt') -Encoding UTF8) {
            if ($line -match '^CMAKE_(\w+):[^=]*=(.+)$') { $cache[$Matches[1]] = $Matches[2] }
        }
    }
    foreach ($key in $tools.Keys) {
        $file = Resolve-RecompExecutable -Name $tools[$key] -BinDir $BinDir
        $value = $file.Replace('\','/')
        $old = $cache[$key]
        if ($old -and [IO.Path]::IsPathRooted($old) -and (Test-Path -LiteralPath $old -PathType Leaf) -and
            (Get-RecompPhysicalPath $old) -eq (Get-RecompPhysicalPath $file)) {
            $value = $old
        }
        "-DCMAKE_$key=$value"
    }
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
