import unittest

from sql_grading.column_only_misses import column_only


class ColumnOnlyTests(unittest.TestCase):
    gold = [{"user_id": 1, "first": "A"}, {"user_id": 2, "first": "B"}]

    def test_dropped_column_with_same_rows(self):
        self.assertTrue(column_only(self.gold, [{"name": "B"}, {"name": "A"}]))

    def test_extra_column_with_same_rows(self):
        pred = [{"id": 2, "first": "B", "x": 0}, {"id": 1, "first": "A", "x": 0}]
        self.assertTrue(column_only(self.gold, pred))

    def test_values_paired_differently(self):
        pred = [{"id": 1, "first": "B"}, {"id": 2, "first": "A"}]
        self.assertFalse(column_only(self.gold, pred))

    def test_different_row_count_or_empty(self):
        self.assertFalse(column_only(self.gold, [{"first": "A"}]))
        self.assertFalse(column_only([], []))


if __name__ == "__main__":
    unittest.main()
