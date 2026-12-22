import unittest
from unittest.mock import patch

import providers as p


class Breaker(unittest.IsolatedAsyncioTestCase):
    async def test_recovery(self):
        for failure in (
            p.Unavailable(429),
            p.Unavailable(503),
            p.httpx.ReadTimeout("timeout"),
        ):
            p.opens.clear()
            p.failures.clear()
            down = True

            async def upstream(provider, body):
                if down and provider == "groq":
                    raise failure
                yield provider

            async def call():
                tr = {"attempts": []}
                first, g = await p.connect({}, ["groq", "gemini"], "", tr)
                await g.aclose()
                return first, tr["attempts"]

            with patch.object(p, "upstream", upstream):
                self.assertEqual(await call(), ("gemini", ["groq", "groq", "gemini"]))
                self.assertEqual(await call(), ("gemini", ["groq", "gemini"]))
                self.assertEqual(await call(), ("gemini", ["gemini"]))
                p.opens["groq"] = p.time.monotonic() - 1
                down = False
                self.assertEqual(await call(), ("groq", ["groq"]))
                self.assertEqual(p.opens["groq"], 0)
