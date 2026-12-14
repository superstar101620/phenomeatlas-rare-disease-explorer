"""
Empty on purpose. Its only job is to mark this directory as pytest's
rootdir so `tests/*.py` can `import src` (and, for the pytest-only ones,
`import app` is never done -- see _teststubs/run_app_test.py for that).
"""
