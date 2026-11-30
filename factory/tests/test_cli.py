from __future__ import annotations

import unittest
from pathlib import Path
from unittest.mock import patch

from mandarin_practice.cli import main


class CliTests(unittest.TestCase):
    def test_import_preply_forwards_to_ingest_with_normalization(self) -> None:
        argv = ["mandarin", "import-preply", "--source", "~/lessons", "--dry-run"]

        with patch("sys.argv", argv), patch("mandarin_practice.cli.ingest_lessons") as ingest:
            main()

        ingest.assert_called_once_with(
            Path("~/lessons").expanduser(),
            "*.pdf",
            dry_run=True,
            normalize_preply=True,
        )


if __name__ == "__main__":
    unittest.main()
