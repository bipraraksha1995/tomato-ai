import os
import tempfile
import unittest
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from unittest.mock import patch

from fastapi import HTTPException

import core
import storage


class Limits(unittest.TestCase):
    def test_parallel_admission(self):
        with (
            tempfile.TemporaryDirectory(dir=".") as d,
            patch.dict(os.environ, DB=str(Path(d) / "limit.db")),
        ):
            core.init()
            team = core.create(core.Team(token_budget=150))["team"]

            def attempt(i):
                try:
                    storage.reserve(dict(team=team, id=str(i)), {}, 100)
                    return 200
                except HTTPException as e:
                    return e.status_code
                finally:
                    core.local.db.close()
                    del core.local.db

            with ThreadPoolExecutor(8) as pool:
                results = list(pool.map(attempt, range(20)))
            self.assertEqual(results.count(200), 1)
            self.assertEqual(results.count(429), 19)
            core.local.db.close()
            del core.local.db

    def test_hindi(self):
        self.assertEqual(core.clean("आधार १२३४ ५६७८ ९०१२"), "आधार [AADHAAR]")
        self.assertEqual(core.clean("पैन नंबर ABCDE1234F"), "[PAN]")
        self.assertEqual(core.clean("ईमेल नाम@example.com"), "ईमेल [EMAIL]")
