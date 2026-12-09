"""
Offline tests for the caption decisions: python -m unittest

Each test replays timed transcript ("in") and translation ("out") deltas
through CaptionBuilder with a fake clock. No audio, network or API key.
"""

import unittest

from translator import CaptionBuilder


def replay(events, until, translate=None):
    """Feed (time, kind, delta) events, ticking twice a second. Returns the
    captions shown as (time, text) and the captions dropped."""
    now = [0.0]
    shown, dropped = [], []
    builder = CaptionBuilder(
        lambda text: shown.append((round(now[0], 1), text)), lambda text: None,
        clock=lambda: now[0], on_filtered=dropped.append, translate=translate,
    )
    tick = 0.0
    for at, kind, delta in events:
        while tick + 0.5 < at:
            tick += 0.5
            now[0] = tick
            builder.tick()
        now[0] = at
        if kind == "in":
            builder.add_input(delta)
        else:
            builder.add_output(delta)
        builder.tick()
    tick = events[-1][0]
    while tick < until:
        tick += 0.5
        now[0] = tick
        builder.tick()
    builder.finish()
    return shown, dropped


def texts(shown):
    return [text for _, text in shown]


class WithTranscript(unittest.TestCase):
    def test_caption_with_transcript_is_shown_at_once(self):
        shown, dropped = replay([
            (0.0, "in", "救我"), (0.4, "out", " Save me!"),
            (5.0, "in", "快点"), (5.3, "out", " Hurry."),
        ], 10)
        self.assertEqual(shown, [(0.4, "Save me!"), (5.3, "Hurry.")])
        self.assertEqual(dropped, [])

    def test_english_is_dropped(self):
        shown, dropped = replay([
            (0.0, "in", "He is going B right now."), (0.5, "out", " He is going B right now."),
        ], 6)
        self.assertEqual(shown, [])
        self.assertEqual(dropped, ["He is going B right now."])

    def test_transcript_with_no_translation_goes_to_the_text_model(self):
        shown, _ = replay([(0.0, "in", "救"), (0.2, "in", "我")], 6, translate=lambda s: "Save me!")
        self.assertEqual(texts(shown), ["Save me!"])

    def test_trailing_transcript_of_a_captioned_line_is_left_alone(self):
        shown, _ = replay([
            (0.0, "in", "近藤"), (0.2, "out", " Witnesses"), (1.0, "out", " named Kondo."),
            (1.2, "in", "容疑者は"), (5.5, "in", "容疑"), (6.0, "in", "を"),
        ], 12, translate=lambda s: "STRAY")
        self.assertEqual(texts(shown), ["Witnesses named Kondo."])


class InventedLines(unittest.TestCase):
    def test_one_caption_with_no_transcript_is_dropped(self):
        shown, dropped = replay([(1.0, "out", " Flashbang.")], 8)
        self.assertEqual(shown, [])
        self.assertEqual(dropped, ["Flashbang."])

    def test_two_sentences_of_one_invented_line_are_dropped(self):
        shown, _ = replay([
            (1.0, "out", " I'll see you later."), (1.5, "out", " Take care of yourself."),
        ], 8)
        self.assertEqual(shown, [])

    def test_known_invented_line_does_not_count_towards_a_stall(self):
        shown, _ = replay([
            (10.0, "out", " Thanks for watching."),
            (25.0, "out", " Don't forget to subscribe to my channel."),
        ], 35)
        self.assertEqual(shown, [])

    def test_invented_line_is_not_backed_by_the_next_lines_transcript(self):
        shown, dropped = replay([
            (3.0, "out", " Okay,"), (3.2, "out", " guys."),
            (5.5, "out", " I've"), (5.85, "in", "我刚才走神了"), (6.4, "out", " been distracted."),
        ], 14)
        self.assertEqual(texts(shown), ["I've been distracted."])
        self.assertEqual(dropped, ["Okay, guys."])

    def test_working_transcript_between_two_invented_lines_resets_the_count(self):
        shown, dropped = replay([
            (1.5, "out", " Thanks everyone."),
            (8.0, "in", "救我"), (8.5, "out", " Save me!"),
            (12.0, "in", "快点"), (12.5, "out", " Hurry."),
            (25.5, "out", " See you soon."),
        ], 32)
        self.assertEqual(texts(shown), ["Save me!", "Hurry."])
        self.assertEqual(dropped, ["Thanks everyone.", "See you soon."])


class LateTranscript(unittest.TestCase):
    def test_english_whose_transcript_trails_it_is_dropped(self):
        shown, dropped = replay([
            (1.0, "out", " Flashbang."),
            (10.0, "out", " He is going B right now."), (11.5, "in", "He is going B right now."),
        ], 20)
        self.assertEqual(shown, [])
        self.assertEqual(dropped, ["Flashbang.", "He is going B right now."])

    def test_line_with_a_late_transcript_is_captioned_once(self):
        for late in (23.5, 24.5, 25.5):
            with self.subTest(transcript_at=late):
                shown, _ = replay([
                    (20.0, "out", " They're"), (20.8, "out", " planting B."),
                    (late, "in", "他们在B点下包"),
                ], 35, translate=lambda s: "They are planting at B.")
                self.assertEqual(len(shown), 1, shown)

    def test_line_shown_without_a_transcript_is_not_captioned_again(self):
        shown, _ = replay([
            (0.0, "out", " Hm."),
            (20.0, "out", " They're"), (20.8, "out", " planting B."),
            (24.5, "in", "他们在B点下包"),
        ], 35, translate=lambda s: "DUPLICATE")
        self.assertEqual(texts(shown), ["They're planting B."])


class StalledTranscript(unittest.TestCase):
    def test_first_line_is_dropped_and_the_rest_are_shown(self):
        events = [(0.0, "in", "你好。"), (0.5, "out", " Hello.")]
        events += [(20.0 + 4 * i, "out", f" Line {i}.") for i in range(6)]
        shown, dropped = replay(events, 50)
        self.assertEqual(texts(shown), ["Hello."] + [f"Line {i}." for i in range(1, 6)])
        self.assertEqual(dropped, ["Line 0."])

    def test_lines_come_out_in_spoken_order(self):
        events = [(20.0 + 1.0 * i, "out", f" Go {i}.") for i in range(14)]
        shown, _ = replay(events, 45)
        self.assertEqual(texts(shown), [f"Go {i}." for i in range(8, 14)])
        self.assertEqual(shown, sorted(shown))

    def test_second_line_is_shown_when_the_first_ended_on_a_pause(self):
        shown, dropped = replay([
            (0.5, "out", " Go to"), (1.0, "out", " B"),
            (4.5, "out", " Now"), (5.0, "out", " rush"),
        ], 12)
        self.assertEqual(texts(shown), ["Now rush"])
        self.assertEqual(dropped, ["Go to B"])

    def test_line_that_starts_in_a_stall_is_kept_however_long_it_takes(self):
        shown, _ = replay([
            (1.0, "out", " One."), (6.0, "out", " Two."), (10.0, "out", " Three."),
            (37.0, "out", " Enemy"), (38.0, "out", " coming"), (39.0, "out", " long"),
        ], 50)
        self.assertEqual(texts(shown), ["Two.", "Three.", "Enemy coming long"])

    def test_transcript_with_no_caption_ends_the_count(self):
        shown, dropped = replay([
            (1.0, "out", " Okay then."),
            (6.0, "in", "let's go there"), (7.0, "in", " now yeah okay"),
            (20.0, "out", " Come over here."),
        ], 30, translate=lambda s: "TEXT MODEL")
        self.assertEqual(shown, [])
        self.assertEqual(dropped, ["Okay then.", "Come over here."])

    def test_after_a_stall_the_next_gap_is_shown_from_its_first_line(self):
        # The transcript comes back and goes again: no second penalty.
        shown, dropped = replay([
            (0.0, "out", " Hm there."), (5.0, "out", " Line one."),
            (40.0, "in", "救我"), (40.5, "out", " Save me!"),
            (60.0, "out", " Next gap, first line."), (64.0, "out", " Second line."),
        ], 75)
        self.assertEqual(
            texts(shown), ["Line one.", "Save me!", "Next gap, first line.", "Second line."])
        self.assertEqual(dropped, ["Hm there."])

    def test_a_stall_is_forgotten_after_a_few_minutes(self):
        shown, dropped = replay([
            (0.0, "out", " Hm there."), (5.0, "out", " Line one."),
            (40.0, "in", "救我"), (40.5, "out", " Save me!"),
            (300.0, "out", " Much later."),
        ], 310)
        self.assertEqual(texts(shown), ["Line one.", "Save me!"])
        self.assertEqual(dropped, ["Hm there.", "Much later."])

    def test_late_answer_to_a_line_the_text_model_captioned_starts_nothing(self):
        shown, dropped = replay([
            (0.0, "in", "救我"), (12.0, "out", " Save me."), (20.0, "out", " Invented line."),
        ], 30, translate=lambda s: "Save me!")
        self.assertEqual(texts(shown), ["Save me!"])
        self.assertEqual(dropped, ["Save me.", "Invented line."])

    def test_english_in_a_stall_is_dropped_when_its_transcript_follows(self):
        shown, dropped = replay([
            (0.0, "out", " Hm there."), (5.0, "out", " Line one."),
            (12.0, "out", " He is going B right now."), (13.0, "in", "He is going B right now."),
        ], 22)
        self.assertEqual(texts(shown), ["Line one."])
        self.assertEqual(dropped, ["Hm there.", "He is going B right now."])

    def test_line_shown_in_a_stall_is_not_captioned_again_by_a_very_late_transcript(self):
        shown, _ = replay([
            (0.0, "out", " Hm there."), (5.0, "out", " Line one."),
            (20.0, "out", " They're planting B."), (27.5, "in", "他们在B点下包"),
        ], 40, translate=lambda s: "DUPLICATE")
        self.assertEqual(texts(shown), ["Line one.", "They're planting B."])

    def test_stall_ends_after_a_long_silence(self):
        shown, dropped = replay([
            (1.0, "out", " One."), (6.0, "out", " Two."), (300.0, "out", " Much later."),
        ], 310)
        self.assertEqual(texts(shown), ["Two."])
        self.assertEqual(dropped, ["One.", "Much later."])


if __name__ == "__main__":
    unittest.main()
