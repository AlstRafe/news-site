"""What moves with the scroll begins readable (static/product.css, "Motion").

A picture of the whole page, such as an iPhone's "Full Page" screenshot, shows the parts nobody has scrolled to as their
animation begins: from opacity 0, or cut away, they are missing from it. While reading, half of a phone's screen was
white under the front page's list until 500 px of it had come up (2026-12-26).
"""

import re
import unittest
from pathlib import Path

CSS = (Path(__file__).resolve().parent.parent / "newsreader" / "static" / "product.css").read_text(encoding="utf-8")


class ScrollMotionTests(unittest.TestCase):
    def test_begins_readable(self):
        frames = dict(re.findall(r"@keyframes ([\w-]+) \{\n(.*?)\n\}", CSS, re.S))
        tied = set()
        for start in re.finditer(r"@supports \(animation-timeline: view\(\)\) \{", CSS):
            depth, at = 1, start.end()
            while depth:
                depth += (CSS[at] == "{") - (CSS[at] == "}")
                at += 1
            for value in re.findall(r"animation(?:-name)?:([^;]+);", CSS[start.end() : at]):
                tied.update(name for name in re.findall(r"[\w-]+", value) if name in frames)
        self.assertGreater(len(tied), 3)
        for name in sorted(tied):
            self.assertNotRegex(frames[name], r"opacity|clip-path|visibility|filter", name)
        # ...and each is named inside such a block: no other rule ties one to the scroll
        self.assertEqual(
            len(re.findall(r"animation-timeline: view\(\);", CSS)),
            sum(
                block.count("animation-timeline: view();")
                for block in re.findall(r"@supports \(animation-timeline: view\(\)\) \{(.*?)\n\}", CSS, re.S)
            ),
        )


if __name__ == "__main__":
    unittest.main()
