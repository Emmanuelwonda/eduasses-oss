"""Reusable Django app layer for EduAssess OSS.

Add ``"eduassess_django"`` to ``INSTALLED_APPS`` and include
``eduassess_django.urls`` in your URLconf. All grading/AI logic lives in
the framework-free :mod:`eduassess` core; this package only persists
rows and exposes staff-only views over that core.

This module deliberately imports nothing from Django so that
``eduassess_django.services`` pure helpers stay importable (and
testable) in environments without Django installed.
"""

__version__ = "0.2.0"

__all__ = ["__version__"]
