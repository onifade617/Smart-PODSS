"""Vercel Python serverless entry point — exports the Django WSGI app as `app`."""
import os
import sys

# Put the project root on the path so `import podss` works from api/index.py.
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from podss.wsgi import application as app  # noqa: E402  Vercel looks for `app`
