"""
Vercel Python entrypoint.

Vercel looks for an `app` or `handler` entrypoint in files such as
app.py, index.py, or server.py. The local desktop app already exposes
AppHandler in server.py, so this file gives Vercel the expected name.
"""

from server import AppHandler


class handler(AppHandler):
    pass
