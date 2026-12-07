"""Shared pytest setup.

No test may read the owner's real Downloads folder (the capture add-on's
download folder defaults into it): point it at a scratch folder that does
not exist. Subprocesses inherit the setting.
"""
import os
import tempfile

os.environ['FHA_DOWNLOADS_DIR'] = os.path.join(tempfile.gettempdir(), 'fha-tests-no-downloads')
