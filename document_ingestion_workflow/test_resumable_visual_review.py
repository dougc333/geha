from pathlib import Path
from tempfile import TemporaryDirectory
import unittest

import pymupdf

from crawl_dir.src.pipeline.artifact_io import sha256_file
from crawl_dir.src.pipeline.runner import _split_pages


class ResumableVisualReviewTests(unittest.TestCase):
    def test_split_pages_reuses_matching_existing_page_artifacts(self):
        with TemporaryDirectory() as temporary:
            root = Path(temporary)
            source = root / "source.pdf"
            document = pymupdf.open()
            document.new_page()
            document.save(source)
            document.close()
            pages = root / "pages"
            cache = root / "cache"
            digest = sha256_file(source)

            first = _split_pages(source, pages, cache_root=cache, source_hash=digest)
            second = _split_pages(source, pages, cache_root=cache, source_hash=digest)

            self.assertEqual(len(first), 1)
            self.assertEqual(len(second), 1)
            self.assertTrue(second[0]["split_cache_hit"])
            self.assertTrue((pages / "page-001/source.pdf").is_file())


if __name__ == "__main__":
    unittest.main()
