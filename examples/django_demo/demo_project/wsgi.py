"""WSGI entry point for the synthetic demo project (demo only)."""
import os
import sys
from pathlib import Path

_demo_dir = Path(__file__).resolve().parent.parent
if str(_demo_dir) not in sys.path:
    sys.path.insert(0, str(_demo_dir))
os.environ.setdefault("DJANGO_SETTINGS_MODULE", "demo_project.settings")

from django.core.wsgi import get_wsgi_application  # noqa: E402

application = get_wsgi_application()
