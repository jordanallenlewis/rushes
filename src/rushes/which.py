"""``shutil.which`` for Windows on Python 3.11, which finds a program in the current folder before it looks at PATH."""

import os


def which_on_path(cmd, mode=os.F_OK | os.X_OK, path=None):  # noqa: ANN001, ANN201 - the signature of shutil.which
    """The program ``cmd`` in the folders of ``path`` (default: PATH), never in the current folder unless PATH names it."""
    name = os.fsdecode(cmd)
    folders = [""] if os.path.dirname(name) else os.fsdecode(path or os.environ.get("PATH", "")).split(os.pathsep)
    endings = [e for e in os.environ.get("PATHEXT", ".COM;.EXE;.BAT;.CMD").split(";") if e]
    names = [name] if any(name.lower().endswith(e.lower()) for e in endings) else [name + e for e in endings]
    for folder in folders:
        if not folder and folders != [""]:
            continue
        for n in names:
            p = os.path.join(folder, n)
            if os.path.isfile(p) and os.access(p, mode):
                return p
    return None
