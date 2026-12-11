"""The fixed filter menu (common/filters.py). Run:  python -m unittest tests.test_filters -v"""
import json, os, sys, unittest
sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))
from common.filters import FilterError, select_rows, validate_spec, MENU


def rows(*pairs):
    return [json.dumps({"instruction": i, "output": o}).encode() for i, o in pairs]


def spec(*filters):
    return {"filters": list(filters)}


class T(unittest.TestCase):
    def test_length_filters(self):
        L = rows(("a", "xx"), ("bb", "xxxxx"), ("ccc", "xxxxxxxx"))
        self.assertEqual(select_rows(L, spec({"type": "min_output_chars", "value": 3})), [1, 2])
        self.assertEqual(select_rows(L, spec({"type": "max_output_chars", "value": 5})), [0, 1])
        self.assertEqual(select_rows(L, spec({"type": "min_instruction_chars", "value": 2})), [1, 2])
        self.assertEqual(select_rows(L, spec({"type": "max_instruction_chars", "value": 2})), [0, 1])

    def test_no_filters_keeps_everything(self):
        self.assertEqual(select_rows(rows(("a", "b"), ("c", "d")), spec()), [0, 1])

    def test_duplicates_keep_the_first_and_only_count_rows_that_passed_earlier_filters(self):
        L = rows(("same", "xx"), ("same", "yyyyyy"), ("other", "zz"))
        self.assertEqual(select_rows(L, spec({"type": "drop_duplicates", "field": "instruction"})), [0, 2])
        self.assertEqual(select_rows(L, spec({"type": "min_output_chars", "value": 3}, {"type": "drop_duplicates", "field": "instruction"})), [1])

    def test_contains_and_not_contains_ignore_case(self):
        L = rows(("Hello World", "a"), ("bye", "HELLO"), ("none", "none"))
        self.assertEqual(select_rows(L, spec({"type": "must_contain", "field": "instruction", "text": "hello"})), [0])
        self.assertEqual(select_rows(L, spec({"type": "must_not_contain", "field": "output", "text": "hello"})), [0, 2])

    def test_labels(self):
        L = rows(("p", "1"), ("p", "2"), ("p", "3"))
        self.assertEqual(select_rows(L, spec({"type": "label_in", "values": ["1", "3"]})), [0, 2])
        self.assertEqual(select_rows(L, spec({"type": "label_not_in", "values": ["2"]})), [0, 2])

    def test_ascii_ratio(self):
        L = rows(("hello", "world"), ("héllo wörld ñ", "ünï"))
        self.assertEqual(select_rows(L, spec({"type": "ascii_ratio_min", "value": 0.9})), [0])

    def test_keep_fraction_is_deterministic_and_about_right(self):
        L = rows(*[(f"q{i}", f"a{i}") for i in range(2000)])
        a = select_rows(L, spec({"type": "keep_fraction", "value": 0.7}))
        self.assertEqual(a, select_rows(L, spec({"type": "keep_fraction", "value": 0.7})))
        self.assertTrue(0.65 < len(a) / 2000 < 0.75)
        self.assertEqual(select_rows(L, spec({"type": "keep_fraction", "value": 1})), list(range(2000)))
        self.assertEqual(select_rows(L, spec({"type": "keep_fraction", "value": 0})), [])

    def test_accepts_str_or_bytes_lines_and_missing_fields(self):
        self.assertEqual(select_rows(['{"instruction": "a"}', b'{"output": "b"}'], spec({"type": "min_output_chars", "value": 1})), [1])

    def test_bad_specs_are_refused_with_a_clear_message(self):
        bad = [None, [], {}, {"filters": "x"}, spec({"type": "rm_rf"}), spec({"type": "max_output_chars"}),
               spec({"type": "max_output_chars", "value": -1}), spec({"type": "max_output_chars", "value": "5"}),
               spec({"type": "max_output_chars", "value": True}), spec({"type": "max_output_chars", "value": 1.5}),
               spec({"type": "keep_fraction", "value": 2}), spec({"type": "drop_duplicates", "field": "label"}),
               spec({"type": "must_contain", "field": "output", "text": ""}), spec({"type": "must_contain", "field": "output", "text": "x" * 101}),
               spec({"type": "label_in", "values": []}), spec({"type": "label_in", "values": [1]}), spec(*[{"type": "keep_fraction", "value": 1}] * 21)]
        for b in bad:
            with self.subTest(b), self.assertRaises(FilterError):
                validate_spec(b)

    def test_dataset_lines_that_are_not_records_are_refused(self):
        for bad in (b"", b"hello", b"[1, 2]", b"123"):
            with self.subTest(bad), self.assertRaises(FilterError):
                select_rows([bad], spec())

    def test_nothing_in_a_spec_can_run_code(self):
        # every key is checked and every value is a number or short text: strings are never evaluated
        s = validate_spec(spec({"type": "must_contain", "field": "output", "text": "__import__('os').system('id')", "extra": "ignored"}))
        self.assertEqual(s["filters"][0], {"type": "must_contain", "field": "output", "text": "__import__('os').system('id')"})
        self.assertEqual(select_rows(rows(("a", "b")), s), [])

    def test_the_menu_is_documented(self):
        self.assertGreaterEqual(len(MENU), 10)


if __name__ == "__main__":
    unittest.main()
