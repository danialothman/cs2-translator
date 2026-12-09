"""Offline tests for telling the spoken language from transcript text."""

import unittest

from phrasebook import PHRASES, LanguageTracker


def heard(*lines):
    """The language after each line, and whether the panel ever showed another."""
    tracker = LanguageTracker()
    seen = []
    for line in lines:
        tracker.add(line)
        seen.append(tracker.language)
    return seen


class Detection(unittest.TestCase):
    def test_mandarin_adds_up_over_short_lines(self):
        self.assertEqual(heard("救我", "没有", "他们在B点"), [None, None, "zh"])

    def test_korean(self):
        self.assertEqual(heard("좋았어 가자", "빨리 와")[-1], "ko")

    def test_japanese_line_heavy_in_kanji_is_not_mandarin(self):
        self.assertEqual(heard("敵発見、右側注意して", "敵は右にいます、気をつけて"), [None, "ja"])

    def test_one_misheard_phrase_does_not_leave_mandarin(self):
        self.assertEqual(heard("他们在B点下包了快回防", "はい、そう", "我们去A点吧"), ["zh", "zh", "zh"])

    def test_real_japanese_replaces_mandarin(self):
        self.assertEqual(heard("他们在B点下包了快回防", "警察によりますと、容疑者は昨日の午後")[-1], "ja")

    def test_russian_needs_a_couple_of_sentences(self):
        self.assertEqual(
            heard("Привет, как дела, пацаны, идём на Б", " ребята, давайте быстрее, они все на точке"),
            [None, "ru"])

    def test_ukrainian_never_shows_russian(self):
        self.assertEqual(heard("Рослини продукують кисень, яким", " дихає людина"), [None, None])

    def test_serbian_never_shows_russian(self):
        self.assertEqual(
            heard("Идемо на бе, пази лево, баци димну", "Њих тројица су на тачки, чувај се"),
            [None, None])

    def test_latin_script_gets_no_language(self):
        self.assertEqual(heard("vamos a B, cuidado a la izquierda", "wait for me guys"), [None, None])


class Phrases(unittest.TestCase):
    def test_every_language_has_the_same_callouts(self):
        callouts = [[english for english, _, _ in phrases] for _, phrases in PHRASES.values()]
        self.assertTrue(all(c == callouts[0] for c in callouts))
        for _, phrases in PHRASES.values():
            for english, say, native in phrases:
                self.assertTrue(english and say and native)


if __name__ == "__main__":
    unittest.main()
