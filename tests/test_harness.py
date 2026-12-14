import unittest
from harness import aggregate, errors, normalize, pixel_rect, rect_xyxy


class HarnessTests(unittest.TestCase):
    def test_whitespace(self):
        self.assertEqual(normalize("A   B\nC"), "A B C")
        self.assertEqual(aggregate([errors("A B", "A\nB")])["cer"], 0)

    def test_numeric_mismatch(self):
        result = aggregate([errors("Total 56", "Total 58")])
        self.assertEqual(result["char_edits"], 1)
        self.assertEqual(result["word_edits"], 1)
        self.assertAlmostEqual(result["cer"], 1/8)

    def test_empty_truth(self):
        self.assertIsNone(aggregate([errors("", "extra")])["cer"])
        self.assertIsNone(aggregate([]))

    def test_pixel_projection(self):
        page = {"width": 612, "height": 792}
        self.assertEqual(pixel_rect({"x": 72, "y": 36, "width": 72, "height": 36},
                                    page, (1224, 1584)), [144, 72, 288, 144])
        self.assertIsNone(rect_xyxy(None))


if __name__ == "__main__":
    unittest.main()
