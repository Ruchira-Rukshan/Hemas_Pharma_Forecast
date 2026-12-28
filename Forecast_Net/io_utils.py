"""File helpers that also work on Databricks Unity Catalog Volumes."""
import os
import shutil
import tempfile
from pathlib import Path


def save_workbook(wb, path) -> None:
    """Save an openpyxl workbook. Excel files are zip archives, written with seeks; Volumes
    (/Volumes/...) only take sequential writes and fail with "OSError: [Errno 5] Input/output
    error". So build the file on local disk first, then copy it into place in one pass."""
    path = Path(path)
    fd, tmp = tempfile.mkstemp(suffix=".xlsx")
    os.close(fd)
    try:
        wb.save(tmp)
        shutil.copyfile(tmp, path)
    finally:
        os.unlink(tmp)
