import os

# A test that runs inside a herdr pane must not report to the real herdr.
os.environ.pop("HERDR_ENV", None)
