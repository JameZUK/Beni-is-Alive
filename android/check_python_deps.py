"""Check that every Python package the app installs has what it requires (build-time; run by Gradle).

The app installs app/gateway/requirements-android*.txt with --no-deps, so nothing pulls dependencies in by
itself: a package that needs one we didn't list (Chaquopy's cffi needs chaquopy-libffi, its numpy OpenBLAS...)
would only fail on the phone, at import. This reads every installed *.dist-info/METADATA and fails the build if a
requirement for Android isn't installed. jiter is provided by the app itself (python/jiter.py).

usage: python3 check_python_deps.py <chaquopy pip dir: app/build/python/pip/<variant>>
"""
from __future__ import annotations

import glob
import os
import re
import sys

from pip._vendor.packaging.markers import Marker
from pip._vendor.packaging.requirements import Requirement

PROVIDED = {"jiter"}                                   # stand-ins in android/app/src/main/python
ANDROID = {"sys_platform": "android", "platform_system": "Android", "os_name": "posix",
           "platform_python_implementation": "CPython", "implementation_name": "cpython",
           "python_version": "3.13", "python_full_version": "3.13.0", "platform_machine": "aarch64", "extra": ""}


def norm(name: str) -> str:
    return re.sub(r"[-_.]+", "-", name).lower()


def main(root: str) -> int:
    metas = glob.glob(os.path.join(root, "*", "*.dist-info", "METADATA"))
    if not metas:
        print("check_python_deps: no packages under %s" % root)
        return 1
    installed, reqs = set(), []
    for m in metas:
        name, needs = None, []
        with open(m, encoding="utf-8") as f:
            for line in f:
                if line.startswith("Name:") and name is None:
                    name = line.split(":", 1)[1].strip()
                elif line.startswith("Requires-Dist:"):
                    needs.append(line.split(":", 1)[1].strip())
                elif not line.strip():
                    break                                # end of the headers
        installed.add(norm(name or ""))
        reqs += [(name, r) for r in needs]
    missing = []
    for who, spec in reqs:
        r = Requirement(spec)
        if r.marker is not None and not Marker(str(r.marker)).evaluate(ANDROID):
            continue
        if norm(r.name) not in installed and norm(r.name) not in PROVIDED:
            missing.append("%s needs %s" % (who, spec))
    if missing:
        print("Python packages for the phone are missing dependencies (add them to app/gateway/"
              "requirements-android*.txt):\n  " + "\n  ".join(sorted(set(missing))))
        return 1
    print("check_python_deps: %d packages, every Android requirement installed" % len(installed))
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1]))
