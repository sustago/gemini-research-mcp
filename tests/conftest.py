import os

# server.py refuses to import without a key; the tests never call Gemini
os.environ.setdefault("GEMINI_API_KEY", "dummy")
