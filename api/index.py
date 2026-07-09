"""Vercel serverless entry point for the Flask app."""

import os
import sys

# Add project root to path so imports work when Vercel loads this module.
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from app import app as _app

# Vercel looks for a top-level `app` export in the entrypoint.
app = _app
application = _app
