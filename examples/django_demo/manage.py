#!/usr/bin/env python
"""Demo-only manage.py for the EduAssess Django example.

Runs straight from a clone: the demo settings add the repository root
to ``sys.path``, so no package installation is needed beyond Django.
"""
import os
import sys
from pathlib import Path


def main():
    demo_dir = Path(__file__).resolve().parent
    if str(demo_dir) not in sys.path:
        sys.path.insert(0, str(demo_dir))
    os.environ.setdefault("DJANGO_SETTINGS_MODULE", "demo_project.settings")
    from django.core.management import execute_from_command_line

    execute_from_command_line(sys.argv)


if __name__ == "__main__":
    main()
