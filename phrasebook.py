"""
CS2 Real-time Voice Translator
Callout phrases to say back to a teammate, in the language they speak
"""

from collections import Counter, deque

# English callout, how to say it (romanised, to read aloud), and how it is written.
# The colours are CS2's five player colours.
PHRASES = {
    "zh": ("Mandarin", [
        ("Blue", "lán sè", "蓝色"),
        ("Green", "lǜ sè", "绿色"),
        ("Yellow", "huáng sè", "黄色"),
        ("Orange", "chéng sè", "橙色"),
        ("Purple", "zǐ sè", "紫色"),
        ("Drop me a gun", "gěi wǒ yī bǎ qiāng", "给我一把枪"),
        ("Drop me a smoke", "gěi wǒ ge yān", "给我个烟"),
        ("Smoke window", "fēng chuāng kǒu", "封窗口"),
        ("Rotate", "zhuǎn diǎn", "转点"),
        ("Watch behind", "xiǎo xīn hòu miàn", "小心后面"),
        ("Save", "bǎo qiāng", "保枪"),
    ]),
    "ru": ("Russian", [
        ("Blue", "SEE-niy", "синий"),
        ("Green", "zel-YO-niy", "зелёный"),
        ("Yellow", "ZHOL-tiy", "жёлтый"),
        ("Orange", "o-RAN-zhe-viy", "оранжевый"),
        ("Purple", "fi-o-LE-to-viy", "фиолетовый"),
        ("Drop me a gun", "skin' PUSH-ku", "скинь пушку"),
        ("Drop me a smoke", "skin' smok", "скинь смок"),
        ("Smoke window", "smok v ok-NO", "смок в окно"),
        ("Rotate", "ro-TI-ru-yem-sya", "ротируемся"),
        ("Watch behind", "SMOT-ri ZZA-di", "смотри сзади"),
        ("Save", "seyv", "сейв"),
    ]),
    "ko": ("Korean", [
        ("Blue", "parang", "파랑"),
        ("Green", "chorok", "초록"),
        ("Yellow", "norang", "노랑"),
        ("Orange", "juhwang", "주황"),
        ("Purple", "bora", "보라"),
        ("Drop me a gun", "chong jom jwo", "총 좀 줘"),
        ("Drop me a smoke", "yeonmak jom jwo", "연막 좀 줘"),
        ("Smoke window", "changmun-e yeonmak", "창문에 연막"),
        ("Rotate", "roteisyeon", "로테이션"),
        ("Watch behind", "dwi josim", "뒤 조심"),
        ("Save", "seibeu", "세이브"),
    ]),
    "ja": ("Japanese", [
        ("Blue", "ao", "青"),
        ("Green", "midori", "緑"),
        ("Yellow", "kiiro", "黄色"),
        ("Orange", "orenji", "オレンジ"),
        ("Purple", "murasaki", "紫"),
        ("Drop me a gun", "buki chōdai", "武器ちょうだい"),
        ("Drop me a smoke", "sumōku chōdai", "スモークちょうだい"),
        ("Smoke window", "mado ni sumōku", "窓にスモーク"),
        ("Rotate", "rōte", "ローテ"),
        ("Watch behind", "ushiro chūi", "後ろ注意"),
        ("Save", "sēbu", "セーブ"),
    ]),
}

# The translation API does not say which language it heard, so the language is
# read from the script of the source transcript. Only scripts that settle the
# language are used; Latin-script languages are not told apart.
WINDOW_CHARS = 40   # how many recent script characters decide the language
MIN_HAN = 6         # Han with no kana near it is Mandarin
MIN_KANA = 4        # kana means Japanese, which also uses Han
MIN_KANA_AFTER_MANDARIN = 8  # more, so one misheard phrase does not switch it
MIN_HANGUL = 6
# Russian shares its script. Ukrainian, Belarusian, Kazakh, Mongolian, Serbian
# and Macedonian each use letters Russian does not, but a sentence can run 20
# letters before the first one, so Russian waits for this many letters in a row
# with none of them. After one, it waits for that many more besides.
MIN_CYRILLIC = 20
CLEAN_CYRILLIC = 50
OTHER_CYRILLIC = set("іїєґўөүқңғұһәјљњћђџѓќѕ")
OTHER_CYRILLIC_CHARS = 200


def _script(char: str) -> str | None:
    code = ord(char)
    if 0x3040 <= code <= 0x30FF:
        return "kana"
    if 0x4E00 <= code <= 0x9FFF or 0x3400 <= code <= 0x4DBF:
        return "han"
    if 0xAC00 <= code <= 0xD7AF or 0x1100 <= code <= 0x11FF or 0x3130 <= code <= 0x318F:
        return "hangul"
    if 0x0400 <= code <= 0x04FF:
        return "other_cyrillic" if char.lower() in OTHER_CYRILLIC else "cyrillic"
    return None


class LanguageTracker:
    """Follows which phrasebook language is being spoken, from transcript text."""

    def __init__(self):
        self.language = None
        self._recent = deque(maxlen=WINDOW_CHARS)
        self._clean_cyrillic = 0  # Cyrillic letters since one Russian does not use

    def add(self, text: str) -> bool:
        """Add transcript text. Returns True when `language` changed."""
        before = self.language
        for script in map(_script, text):
            if script == "other_cyrillic":
                # What looked like Russian was not: take it back.
                self._clean_cyrillic = -OTHER_CYRILLIC_CHARS
                self._recent = deque(
                    (s for s in self._recent if s != "cyrillic"), maxlen=WINDOW_CHARS)
                if self.language == "ru":
                    self.language = None
            elif script:
                if script == "cyrillic":
                    self._clean_cyrillic += 1
                self._recent.append(script)
        seen = Counter(self._recent)
        found = {}
        min_kana = MIN_KANA_AFTER_MANDARIN if self.language == "zh" else MIN_KANA
        if seen["kana"] >= min_kana:
            found["ja"] = seen["kana"] + seen["han"]
        elif seen["han"] >= MIN_HAN and not seen["kana"]:
            found["zh"] = seen["han"]
        if seen["hangul"] >= MIN_HANGUL:
            found["ko"] = seen["hangul"]
        if seen["cyrillic"] >= MIN_CYRILLIC and self._clean_cyrillic >= CLEAN_CYRILLIC:
            found["ru"] = seen["cyrillic"]
        if found:
            self.language = max(found, key=found.get)
        return self.language != before
