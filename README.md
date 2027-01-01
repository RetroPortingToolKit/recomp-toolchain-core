# Recomp toolchain core

Developer build tools for existing engine-selected targets. Pin this repository as a submodule.
No SDK, compiler, signing key or player payload is bundled.

## Selecting one SDK

Use `sdk_directory(explicit, env_names=("MY_SDK",), candidates=roots,
required=("bin/cc",), env=child)` for a single complete SDK. An explicit
directory wins, followed by the first configured variable. An incomplete
override is an error. Only the fallback candidates can be skipped in favor
of the next complete candidate. Pass environment names in priority order.
Engine-specific installation locations remain with the engine.

Use `executable(name, bin_dir)` for tools in that SDK. Relative names and
absolute children are supported. Paths and links escaping the selected bin
directory are rejected. Tools distributed separately, such as host CMake
for an Android cross-build, must be resolved separately. With no bin
directory, pass the child environment as `env=` or its search path as
`path=`. The explicit path takes precedence. `prepend_path(env, *dirs)`
returns a copy and respects Windows casing of PATH, including vcvars output.

## CMake and compiler drivers

Use `cmake_compilers(cc=..., cxx=..., bin_dir=..., ninja=..., launcher=...,
build=...)` for required tools. Pass `None` for an unused language. Use
`optional_tools(bin_dir=..., build=...)` for optional Ninja and ccache.
Both preserve spelling from CMakeCache.txt for equivalent files. Calling
`recomp_toolchain.py` prints one CMake argument per line. It accepts
`--bin-dir`, repeated `--env-name` and `--candidate`, `--build`,
`--cc`, `--cxx`, `--c-only`, `--cxx-only`, `--ninja` and `--launcher`.

When an existing preset, toolchain file or driver wrapper must resolve a bare
name, use `compiler_name(*names, env=child)` for ordered selection and
`cmake_compiler_args` for literal arguments. A MinGW environment may use GCC
or target-prefixed Clang. An MSVC environment may use cl or clang-cl. Keep
the declared ABI, driver mode, language set, generator, optimization flags
and target triple with the engine. A real change of compiler or generator
can require another build directory. Do not reuse a cache across ABIs.

## PowerShell

Dot-source `Toolchain.ps1`. `Find-RecompMinGW -BinDir ... -EnvironmentNames ...
-Candidates ...` applies the same precedence and requires one prefix for
GCC, G++ and Ninja. `-COnly` omits G++. `Get-RecompCompilerArgs -BinDir ...
-Build ...` also accepts explicit `-CC`, `-CXX`, `-Ninja` and `-Launcher`
names. Pass an empty Ninja name for a different generator.
`Get-RecompVisualStudioArgs` selects an installed Visual Studio instance.
Pass the hashtable from `Get-RecompChildEnvironment -Directories ...` to
`Resolve-RecompExecutable -Name ... -Environment ...` for child PATH lookup.

## Cross builds

* `host_cmake(minimum="3.24", env=child)` returns the executable path and
  detected version string. `android_sdk(directory, ndk_version, env=child,
  cmake_version=...)` checks pinned components under the selected SDK.
  With no explicit directory, contradictory ANDROID_HOME and ANDROID_SDK_ROOT
  are errors. `Get-RecompAndroidSdk -Candidates ... -AllowMissing` permits
  Gradle local.properties only when no override was supplied.
* `gradle_distribution` downloads a pinned archive and verifies it before
  extraction. `fetch_pinned` provides the integrity check for other tools.
* `switch_toolchain` resolves devkitPro and handles Windows MSYS paths.

Compiler and cache selection originated in recomp-platform-core. The Visual Studio selector
comes from 3dsllr and cross-build support from segagenesisrecomp.
