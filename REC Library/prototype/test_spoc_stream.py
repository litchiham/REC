from __future__ import annotations

import json
import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from spoc_stream import StreamLookupError, online_stream, timestamp_url


class StreamLookupTest(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name)
        package = self.root / "c1" / "l1"
        package.mkdir(parents=True)
        (package / "manifest.json").write_text(
            json.dumps(
                {
                    "streams": [
                        {
                            "role": "teacher",
                            "resolved_url": "https://example.com/lecture.mp4",
                            "duration": 8904.2,
                        }
                    ]
                }
            ),
            encoding="utf-8",
        )
        (package / "meta.json").write_text(
            json.dumps(
                {
                    "course": {"title": "复变函数与积分变换"},
                    "lecture": {"title": "第9周"},
                },
                ensure_ascii=False,
            ),
            encoding="utf-8",
        )

    def tearDown(self) -> None:
        self.tmp.cleanup()

    def test_resolves_online_url(self) -> None:
        info = online_stream(self.root, "c1", "l1")
        self.assertEqual(info["url"], "https://example.com/lecture.mp4")
        self.assertEqual(info["title"], "第9周")
        self.assertEqual(info["course_title"], "复变函数与积分变换")

    def test_adds_media_fragment(self) -> None:
        url = "https://example.com/lecture.mp4"
        self.assertEqual(timestamp_url(url, 3600), url + "#t=3600")
        self.assertEqual(timestamp_url(url, 3600.5), url + "#t=3600.5")
        self.assertEqual(timestamp_url(url), url)

    def test_rejects_missing_package(self) -> None:
        with self.assertRaises(StreamLookupError):
            online_stream(self.root, "c1", "nope")

    def test_rejects_path_like_id(self) -> None:
        with self.assertRaises(StreamLookupError):
            online_stream(self.root, "../c1", "l1")


if __name__ == "__main__":
    unittest.main()
