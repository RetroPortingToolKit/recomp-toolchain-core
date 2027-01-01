"""Resolve host tools for an engine-selected CMake toolchain."""
import argparse
import hashlib
import re
import tempfile
import urllib.request
import subprocess
import zipfile
import os
from pathlib import Path
import shutil


def compiler_path(build, variable, executable):
    """Keep an existing compiler spelling when PATH names the same file.

    CMake treats a changed spelling as a toolchain switch and discards cached
    title inputs, even on Windows where gcc.exe and gcc.EXE are the same file.
    """
    # Resolve only for comparison. A driver such as clang++ selects its
    # language from argv[0], even when it is a symlink to clang.
    compiler = Path(executable).absolute()
    compiler.stat()
    cache = Path(build) / 'CMakeCache.txt'
    if cache.is_file():
        for line in cache.read_text(encoding='utf-8').splitlines():
            if line.startswith(variable + ':') and '=' in line:
                previous = line.split('=', 1)[1]
                try:
                    if Path(previous).is_absolute() and os.path.samefile(previous, compiler):
                        return previous
                except OSError:
                    pass
    return compiler.as_posix()


def _env_key(name):
    return name.upper() if os.name == "nt" else name


def _environment(env):
    # vcvars and the parent process can use different casing for Path.
    return {_env_key(k): v for k, v in (os.environ if env is None else env).items()}


def prepend_path(env, *directories):
    """Return a child environment with caller-selected search order."""
    child = dict(env)
    values = [os.fspath(d) for d in directories if d]
    inherited = _environment(child).get("PATH")
    if inherited:
        values.append(inherited)
    child = {k: v for k, v in child.items() if _env_key(k) != "PATH"}
    child["PATH"] = os.pathsep.join(values)
    return child


def _child(root, name):
    """Reject lexical escapes and links outside a selected tool directory."""
    root = Path(root)
    candidate = root / name
    base = Path(os.path.abspath(root))
    try:
        Path(os.path.abspath(candidate)).relative_to(base)
        candidate.resolve().relative_to(root.resolve())
    except (ValueError, OSError, RuntimeError) as error:
        raise ValueError(f"{name} escapes selected directory {root}") from error
    return candidate


def sdk_directory(explicit=None, *, env_names=(), candidates=(), required=(), env=None, label="SDK"):
    """Select the first complete fallback, or require the named override to work."""
    child = _environment(env)
    selected = explicit or next((child[_env_key(k)] for k in env_names if child.get(_env_key(k))), None)
    required = tuple(required)
    for directory in ([selected] if selected else candidates):
        if not directory:
            continue
        root = Path(directory)
        if root.is_dir() and all(_child(root, name).exists() for name in required):
            return root.absolute()
    raise ValueError(f"Missing or incomplete {label}: {selected or 'no matching candidate'}"
                     + (f" (requires {', '.join(map(str, required))})" if required else ""))


def executable(name, bin_dir=None, *, path=None, env=None):
    """An explicit SDK is authoritative. Never fill gaps from a different SDK."""
    if bin_dir is None:
        if path is None and env is not None:
            path = _environment(env).get("PATH", "")
        found = shutil.which(name, path=path)
        if found:
            return Path(found)
    else:
        candidate = _child(bin_dir, name)
        if os.name == "nt" and not candidate.suffix and not candidate.is_file():
            candidate = _child(bin_dir, os.fspath(name) + ".exe")
        if candidate.is_file():
            return candidate
    where = "PATH" if bin_dir is None else bin_dir
    raise ValueError(f"Missing build tool {name} in {where}")


def _cmake_flag(key, tool, build):
    variable = "CMAKE_" + key
    value = compiler_path(build, variable, tool) if build is not None else tool.as_posix()
    return f"-D{variable}={value}"


def cmake_compilers(*, cc="gcc", cxx="g++", bin_dir=None, build=None, ninja=None,
                    launcher=None, path=None, env=None):
    """Resolve each requested tool, keeping cached paths for the same executable."""
    result = []
    for key, name in (("C_COMPILER", cc), ("CXX_COMPILER", cxx), ("MAKE_PROGRAM", ninja),
                      ("C_COMPILER_LAUNCHER", launcher if cc else None),
                      ("CXX_COMPILER_LAUNCHER", launcher if cxx else None)):
        if name is None:
            continue
        tool = executable(name, bin_dir, path=path, env=env)
        result.append(_cmake_flag(key, tool, build))
    return result


def optional_tools(*, ninja=True, ccache=True, bin_dir=None, build=None, path=None, env=None):
    """Optional tools are omitted if absent from the selected search scope."""
    result = []
    for enabled, name, keys in (
        (ninja, "ninja", ("MAKE_PROGRAM",)),
        (ccache, "ccache", ("C_COMPILER_LAUNCHER", "CXX_COMPILER_LAUNCHER")),
    ):
        if not enabled:
            continue
        try:
            tool = executable(name, bin_dir, path=path, env=env)
        except ValueError:
            continue
        for key in keys:
            result.append(_cmake_flag(key, tool, build))
    return result


def compiler_name(*names, bin_dir=None, path=None, env=None):
    """Return the first available spelling in the engine's preferred order."""
    for name in names:
        try:
            executable(name, bin_dir, path=path, env=env)
        except ValueError:
            continue
        return name
    raise ValueError(f"No available compiler from {names} in {bin_dir or 'PATH'}")


def host_cmake(name="cmake", *, minimum="3.24", bin_dir=None, env=None, path=None):
    """Resolve and check the host CMake used to configure a cross build."""
    tool = executable(name, bin_dir, env=env, path=path).absolute()
    child = _environment(env) if env is not None else None
    output = subprocess.check_output([tool, "--version"], text=True, env=child)
    match = re.search(r"^cmake version (\d+(?:\.\d+)+)", output, re.MULTILINE)
    if not match or tuple(map(int, match[1].split("."))) < tuple(map(int, minimum.split("."))):
        raise ValueError(f"Require CMake {minimum} or later at {tool}")
    return tool, match[1]


def cmake_compiler_args(*, cc=None, cxx=None, ninja=None, launcher=None):
    """Preserve bare commands and explicitly selected compiler paths."""
    options = (("C_COMPILER", cc), ("CXX_COMPILER", cxx), ("MAKE_PROGRAM", ninja),
               ("C_COMPILER_LAUNCHER", launcher), ("CXX_COMPILER_LAUNCHER", launcher))
    return [f"-DCMAKE_{key}={value}" for key, value in options if value]


def fetch_pinned(url, digest, destination):
    """Verify cached and downloaded build inputs before first use."""
    path = Path(destination)

    def matches(candidate):
        sha = hashlib.sha256()
        with candidate.open("rb") as stream:
            for block in iter(lambda: stream.read(1024 * 1024), b""):
                sha.update(block)
        return sha.hexdigest() == digest.lower()

    if path.is_file() and matches(path):
        return path
    path.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(dir=path.parent) as folder:
        partial = Path(folder) / path.name
        with urllib.request.urlopen(url) as source, partial.open("wb") as target:
            shutil.copyfileobj(source, target, 1024 * 1024)
        if not matches(partial):
            raise ValueError(f"SHA-256 mismatch for {path.name}")
        partial.replace(path)
    return path


def android_sdk(directory, ndk_version, *, env=None, cmake_version=None):
    child = _environment(env)
    home, root = child.get("ANDROID_HOME"), child.get("ANDROID_SDK_ROOT")
    if not directory and home and root and Path(home).resolve() != Path(root).resolve():
        raise ValueError("ANDROID_HOME and ANDROID_SDK_ROOT point to different SDKs")
    sdk = sdk_directory(directory, env_names=("ANDROID_HOME", "ANDROID_SDK_ROOT"),
                        env=env, label="Android SDK")
    for component, version in (("ndk", ndk_version), ("cmake", cmake_version)):
        if component == "cmake" and version is None:
            continue
        if (not version or Path(version).name != version or version == ".."
                or not _child(sdk, Path(component) / version).is_dir()):
            raise ValueError(f"Install Android {component.upper()} {version} in the selected SDK")
    return sdk.resolve()


def gradle_distribution(cache, version, digest):
    cache = Path(cache).resolve()
    directory = cache / ("gradle-" + version)
    if (directory / "bin/gradle").is_file():
        return directory
    archive = cache / (directory.name + "-bin.zip")
    fetch_pinned("https://services.gradle.org/distributions/" + archive.name, digest, archive)
    with tempfile.TemporaryDirectory(dir=cache) as folder:
        extracted = Path(folder) / directory.name
        with zipfile.ZipFile(archive) as bundle:
            for item in bundle.infolist():
                if not (Path(folder) / item.filename).resolve().is_relative_to(extracted.resolve()):
                    raise ValueError("Invalid Gradle archive path")
            bundle.extractall(folder)
        if not (extracted / "bin/gradle").is_file():
            raise ValueError("Gradle distribution is incomplete")
        extracted.rename(directory)
    archive.unlink()
    return directory


def switch_toolchain(cmake, build, env=None):
    """Return CMake, Switch.cmake, the isolated child environment and a host path converter."""
    env = dict(os.environ if env is None else env)
    sdk = Path(env.get("DEVKITPRO", "/opt/devkitpro"))
    windows = os.name == "nt"
    if windows and not sdk.is_absolute():
        sdk = Path("C:/devkitPro")
    if not (sdk / "cmake/Switch.cmake").is_file():
        raise ValueError("Install devkitPro and set DEVKITPRO to its SDK directory")
    if windows:
        msys = sdk / "msys2/usr/bin"
        cmake = executable("cmake.exe", msys)
        env = prepend_path(env, msys, sdk / "devkitA64/bin", sdk / "tools/bin")
        env["DEVKITPRO"] = "/opt/devkitpro"

    def host_path(path):
        if windows:
            return subprocess.check_output([msys / "cygpath.exe", "-u", str(path)],
                                           text=True, env=env).strip()
        return str(path)

    if windows:
        tmp = host_path(Path(build) / "tmp")
        env.update(TMP=tmp, TEMP=tmp, TMPDIR=tmp)
    return cmake, env.get("DEVKITPRO", str(sdk)) + "/cmake/Switch.cmake", env, host_path


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--cc", default="gcc")
    parser.add_argument("--cxx", default="g++")
    parser.add_argument("--bin-dir", type=Path)
    parser.add_argument("--build", type=Path)
    parser.add_argument("--ninja")
    parser.add_argument("--launcher")
    parser.add_argument("--env-name", action="append", default=[])
    parser.add_argument("--candidate", action="append", type=Path, default=[])
    languages = parser.add_mutually_exclusive_group()
    languages.add_argument("--c-only", action="store_true")
    languages.add_argument("--cxx-only", action="store_true")
    args = vars(parser.parse_args())
    if args.pop("c_only"):
        args["cxx"] = None
    if args.pop("cxx_only"):
        args["cc"] = None
    names, candidates = args.pop("env_name"), args.pop("candidate")
    if names or candidates:
        tools = [args[k] for k in ("cc", "cxx", "ninja", "launcher") if args[k]]
        if os.name == "nt":
            tools = [name if Path(name).suffix else name + ".exe" for name in tools]
        args["bin_dir"] = sdk_directory(args["bin_dir"], env_names=names, candidates=candidates, required=tools)
    for flag in cmake_compilers(**args):
        print(flag)


if __name__ == "__main__":
    main()
