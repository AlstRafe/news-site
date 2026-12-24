"""Line breaks between phrases (newsreader/phrases): every browser breaks Japanese and Chinese between words."""

import unittest

from newsreader.phrases import chunks, mark


class PhraseTests(unittest.TestCase):
    def test_japanese_breaks_between_phrases_only(self):
        self.assertEqual(
            mark("台風が台湾東部に接近、学校と職場が休みに", "ja"),
            "台風が<wbr>台湾東部に<wbr>接近、<wbr>学校と<wbr>職場が<wbr>休みに",
        )

    def test_the_text_picks_the_model_not_the_page(self):
        # a Japanese headline on the English page is cut too; English and Korean are left as they are
        self.assertIn("<wbr>", mark("Rustの2026エディションが公開、コンパイルが高速に", "en-GB"))
        self.assertEqual(mark("Typhoon nears Taiwan", "ja"), "Typhoon nears Taiwan")
        self.assertEqual(mark("태풍 대만 동부 접근", "ko"), "태풍 대만 동부 접근")

    def test_long_phrases_and_korean_joins_get_a_place_to_break(self):
        self.assertEqual(mark("颱風逼近東部 花蓮台東停班停課", "zh-TW"), "颱風逼近東部 花蓮台東<wbr>停班停課")
        self.assertEqual(mark("휴교·휴업", "ja"), "휴교·<wbr>휴업")

    def test_words_and_numbers_stay_whole(self):
        for text, whole in (
            ("中国の生成AI利用者7億1000万人…動画の視聴者は7億7000万人", ("7億1000万人", "7億7000万人")),
            ("米国「ソマリア難民、2月15日までに出国しなければ強制送還」", ("2月15日", "しなければ")),
            ("年末の資金需要により42兆9000億ウォン", ("資金需要により", "42兆9000億ウォン")),
            ("エヌビディアが半導体株を押し上げ　米国株は上昇", ("押し上げ　",)),
            ("保瑞、大統益に土地を売却　2027年末までに利益計上", ("2027年末までに",)),
            ("Skullet：新しいオープンソースライブラリ", ("オープンソース", "ライブラリ")),
            ("「第28回大韓民国ブランド大賞」を受賞", ("第28回",)),
            ("ハヌル原子力発電所1号機ディーゼル発電機の性能試験", ("1号機",)),
            ("新台幣午盤貶8.3分　暫收33.115元", ("8.3分　",)),
            ("日本上皇明仁滿93歲　掛念災民並繼續研究魚類", ("93歲　",)),
        ):
            marked = mark(text, "ja")
            for word in whole:
                self.assertIn(word, marked)

    def test_a_break_follows_the_halves_of_a_headline(self):
        self.assertIn("ソウルに…<wbr>国策銀行の", mark("釜山市民団体「なぜソウルに…国策銀行の移転に力を」", "ja"))
        # a name in kanji alone is cut only when it is too long for any line
        self.assertNotIn("人民代<wbr>表", mark("中国全国人民代表大会常務委員会、来週AI法案を審議へ", "ja"))

    def test_text_is_escaped(self):
        self.assertEqual(mark("<b>台風が接近</b>", "ja").replace("<wbr>", ""), "&lt;b&gt;台風が接近&lt;/b&gt;")

    def test_pieces_for_the_scripts(self):
        self.assertEqual(chunks("台風が台湾東部に接近", "ja"), ["台風が", "台湾東部に", "接近"])
        self.assertEqual(chunks("A & B", "ja"), ["A & B"])


if __name__ == "__main__":
    unittest.main()
