"""Resolve host tools for an engine-selected CMake toolchain."""
import argparse
import hashlib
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
    compiler = Path(executable).resolve(strict=True)
    cache = build / 'CMakeCache.txt'
    if cache.is_file():
        for line in cache.read_text(encoding='utf-8').splitlines():
            if line.startswith(variable + ':') and '=' in line:
                previous = line.split('=', 1)[1]
                try:
                    if os.path.samefile(previous, compiler):
                        return previous
                except OSError:
                    pass
    return compiler.as_posix()


def prepend_path(env, *directories):
    """Return a child environment with caller-selected search order."""
    values = [os.fspath(d) for d in directories if d]
    if env.get("PATH"):
        values.append(env["PATH"])
    return {**env, "PATH": os.pathsep.join(values)}


def executable(name, bin_dir=None, *, path=None):
    """An explicit SDK is authoritative. Never fill gaps from a different SDK."""
    if bin_dir is None:
        found = shutil.which(name, path=path)
        if found:
            return Path(found)
    else:
        candidate = Path(bin_dir) / name
        if candidate.is_file():
            return candidate
    where = "PATH" if bin_dir is None else bin_dir
    raise ValueError(f"Missing build tool {name} in {where}")


def cmake_compilers(*, cc="gcc", cxx="g++", bin_dir=None, build=None, ninja=None, path=None):
    """Pass explicit names (including extensions for an explicit SDK) or None to omit a language."""
    result = {}
    for variable, name in (("CMAKE_C_COMPILER", cc), ("CMAKE_CXX_COMPILER", cxx),
                           ("CMAKE_MAKE_PROGRAM", ninja)):
        if name is None:
            continue
        tool = executable(name, bin_dir, path=path)
        value = compiler_path(Path(build), variable, tool) if build is not None else tool.as_posix()
        result[variable] = value
    return cmake_compiler_args(cc=result.get("CMAKE_C_COMPILER"), cxx=result.get("CMAKE_CXX_COMPILER"),
                               ninja=result.get("CMAKE_MAKE_PROGRAM"))


def optional_tools(*, ninja=True, ccache=True):
    result = []
    if ninja and (path := shutil.which("ninja")):
        result.append(f"-DCMAKE_MAKE_PROGRAM={Path(path).as_posix()}")
    if ccache and (path := shutil.which("ccache")):
        result.extend(f"-DCMAKE_{lang}_COMPILER_LAUNCHER={Path(path).as_posix()}"
                      for lang in ("C", "CXX"))
    return result


def compiler_name(*names, bin_dir=None):
    """Return the first available spelling in the engine's preferred order."""
    for name in names:
        try:
            executable(name, bin_dir)
        except ValueError:
            continue
        return name
    raise ValueError(f"No available compiler from {names} in {bin_dir or 'PATH'}")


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


def android_sdk(directory, ndk_version):
    sdk = directory or os.environ.get("ANDROID_HOME") or os.environ.get("ANDROID_SDK_ROOT")
    if not sdk or not (Path(sdk) / "ndk" / ndk_version).is_dir():
        raise ValueError(f"Install Android NDK {ndk_version} in the selected SDK")
    return Path(sdk).resolve()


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
    for flag in cmake_compilers(**vars(parser.parse_args())):
        print(flag)


if __name__ == "__main__":
    main()
