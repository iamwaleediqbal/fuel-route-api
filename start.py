"""One command to run the project: python start.py

The first time it creates .venv, installs the packages and loads the data (about a minute).
After that it only starts the server.
"""

import os
import subprocess
import sys
import venv
from pathlib import Path

ROOT = Path(__file__).resolve().parent
PYTHON = ROOT / ".venv" / ("Scripts/python.exe" if os.name == "nt" else "bin/python")


def run(*arguments):
    subprocess.run([PYTHON, *arguments], cwd=ROOT, check=True)


if __name__ == "__main__":
    if sys.version_info < (3, 12):  # checked first, so no .venv is made with the wrong version
        sys.exit("This project needs Python 3.12 or newer. You are using Python "
                 + sys.version.split()[0] + ".")
    if not PYTHON.exists():
        print("Creating .venv ...")
        venv.create(ROOT / ".venv", with_pip=True)
    try:
        run("-m", "pip", "install", "--quiet", "--disable-pip-version-check",
            "-r", "requirements.txt")
        run("manage.py", "migrate", "--verbosity", "0")
        run("manage.py", "load_data", "--if-empty")
        run("manage.py", "runserver")
    except KeyboardInterrupt:
        pass  # Ctrl+C stops the server
