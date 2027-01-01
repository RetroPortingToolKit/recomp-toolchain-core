# Recomp toolchain core

Developer build tools for existing engine-selected targets. Pin this repository as a submodule.
No SDK, compiler, signing key or player payload is bundled.

* Python callers use cmake_compilers for resolved tools or cmake_compiler_args to preserve
  literal commands. An explicit SDK never falls back to PATH. compiler_name preserves preference
  order. prepend_path returns a separate child environment.
* android_sdk checks the selected NDK revision. gradle_distribution downloads a pinned archive
  and verifies it before extraction. fetch_pinned provides the same integrity check for other tools.
* switch_toolchain resolves devkitPro and handles Windows MSYS paths for Switch cross builds.
* Source Toolchain.ps1 for Find-RecompMinGW, Get-RecompCompilerArgs and Get-RecompVisualStudioArgs.
  The engine chooses the compiler family, language set, target ABI and optimization flags.

Compiler and cache selection originated in recomp-platform-core. The Visual Studio selector
comes from 3dsllr and cross-build support from segagenesisrecomp.
