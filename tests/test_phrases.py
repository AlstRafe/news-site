"""Line breaks between phrases (newsreader/phrases): every browser breaks Japanese and Chinese between words."""

import unittest

from newsreader.phrases import chunks, mark, mark_page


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

    def test_a_long_phrase_breaks_around_its_numbers(self):
        for lang, line in (
            ("zh-TW", "耶誕前夕俄羅斯|移交|251具烏軍遺體　烏克蘭歸還|22具"),
            ("zh-TW", "俄羅斯猛烈空襲後　俄烏48小時|耶誕停火|正式生效"),
            ("zh-TW", "音聲製藥公司|洩漏300公升|廢有機溶劑…|當局|展開防治作業"),
            ("zh-TW", "「第28屆|大韓民國|品牌大獎」"),
            ("ja", "24時間|連続放送"),
            ("ja", "来る|31日|午前|11時30分から|午後3時まで"),
            ("ja", "1950年以来|最強の|聖女児が|勢いを|保ち続け"),
            ("ja", "倍速でも|1.5倍速でも|聞き取れたら|終わり"),
        ):
            with self.subTest(line=line):
                self.assertEqual("|".join(chunks(line.replace("|", ""), lang)), line)

    def test_a_break_follows_the_halves_of_a_headline(self):
        self.assertIn("ソウルに…<wbr>国策銀行の", mark("釜山市民団体「なぜソウルに…国策銀行の移転に力を」", "ja"))
        # a name in kanji alone is cut only when it is too long for any line
        self.assertNotIn("人民代<wbr>表", mark("中国全国人民代表大会常務委員会、来週AI法案を審議へ", "ja"))

    def test_no_word_of_the_headlines_is_cut(self):
        # from the headlines of 2026-12-24: long names in kanji and katakana, dashes, endings, Chinese words
        for text, lang, whole in (
            ("KAI、FA-50・多目的無人機複合飛行試験に成功", "ja", ("多目的無人機<wbr>複合飛行試験に",)),
            ("昌原馬川の老朽工業団地再生事業地が選定", "ja", ("老朽工業団地<wbr>再生事業地が",)),
            ("AIスマートトランスフォーメーションの加速", "ja", ("トランスフォーメーションの",)),
            ("コペンハーゲンインフラファンドが洋上風力に出資", "ja", ("コペンハーゲン<wbr>インフラ",)),
            ("今年の最大級の科学発見7選――そして独占公開", "ja", ("――",)),
            ("2027年におけるエンタープライズAIに期待すること", "ja", ("における",)),
            ("「2030年売上高1兆ウォン目標…AI・海外の割合を50％に拡大」", "ja", ("目標…",)),
            ("航空公司擬斥資67億美元增購波音客機", "zh-TW", ("67億美元",)),
            ("首次成功擊中俄羅斯目標", "zh-TW", ("擊中",)),
            ("使用先進半導體的人工智慧晶片出口", "zh-TW", ("半導體", "人工智慧")),
            # a short name or remark in brackets, a Korean name, and a letter with an accent
            ("歐洲對美國《Match法案》通過作出反應……ASML", "zh-TW", ("《Match法案》", "反應……<wbr>")),
            ("訪美審議委正式要求排除遷至世宗…工會亦強烈反對（綜合第二報）", "zh-TW", ("（綜合第二報）",)),
            ("蒙特勒耶誕節（Montreux Noël）是瑞士最具代表性的耶誕市集之一", "zh-TW", ("Noël）",)),
            (
                "カン・デヒョンの再任、イ・スンミョンの起用…「選択と集中」の手綱",
                "ja",
                ("カン・デヒョン", "イ・スンミョン", "「選択と集中」"),
            ),
        ):
            marked = mark(text, lang)
            for part in whole:
                self.assertIn(part, marked)

    def test_no_character_is_alone_beside_a_space(self):
        for text, whole in (
            ("日本新年度預算將創高　新發行39.5兆日圓公債", "　新發行"),
            ("台積電美國設廠　美對中管制恐衝擊營收", "　美對中管制恐"),
            ("日本關西財界睽違2年訪中 擴大經貿交流", "訪中 "),
        ):
            self.assertIn(whole, mark(text, "zh-TW"))

    def test_the_last_line_is_not_one_word_of_two_characters(self):
        self.assertTrue(mark("韓国のYouTube登録者数が10万人を突破", "ja").endswith("10万人を突破"))
        self.assertTrue(mark("法國兩名青少年因涉嫌企圖襲擊政黨總部被起訴", "zh-TW").endswith("被起訴"))

    def test_text_is_escaped(self):
        self.assertEqual(mark("<b>台風が接近</b>", "ja").replace("<wbr>", ""), "&lt;b&gt;台風が接近&lt;/b&gt;")

    def test_a_drawn_page(self):
        page = (
            '<!DOCTYPE html><title>媒体ごとに並べて読み比べる</title><p class="hint" title="同じ出来事を並べて読む">'
            "同じ出来事を並べて読む &amp; 比べる <b>正確な内容は</b></p>"
            "<h2>要点の<wbr>抜き出しを並べて読む</h2><button>すべての媒体を見る</button>"
            '<span class="badge">聯合ニュースの記事</span><div class="reading" id="reading-content"><p>同じ出来事を並べて読む</p>'
            "<div>同じ出来事を並べて読む</div></div><p>並べて読み比べる</p>"
        )
        self.assertEqual(
            mark_page(page, "ja"),
            '<!DOCTYPE html><title>媒体ごとに並べて読み比べる</title><p class="hint" title="同じ出来事を並べて読む">'
            "同じ出来事を<wbr>並べて<wbr>読む &amp; 比べる <b>正確な<wbr>内容は</b></p>"
            "<h2>要点の<wbr>抜き出しを並べて読む</h2><button>すべての媒体を見る</button>"  # marked already; one line
            '<span class="badge">聯合ニュースの記事</span><div class="reading" id="reading-content"><p>同じ出来事を並べて読む</p>'
            "<div>同じ出来事を並べて読む</div></div><p>並べて<wbr>読み比べる</p>",
        )
        self.assertEqual(mark_page(mark_page(page, "ja"), "ja"), mark_page(page, "ja"))

    def test_pieces_for_the_scripts(self):
        self.assertEqual(chunks("台風が台湾東部に接近", "ja"), ["台風が", "台湾東部に", "接近"])
        self.assertEqual(chunks("A & B", "ja"), ["A & B"])


if __name__ == "__main__":
    unittest.main()
