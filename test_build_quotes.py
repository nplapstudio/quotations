import datetime
import json
import tempfile
import unittest
from pathlib import Path

import build_quotes as b

TODAY = datetime.date(2026, 12, 27)
DAILY = """{{Wikiquote:Quote of the day/Template
| image1 = A.jpg
| quote = <!-- ⨀ <br /> -->[[Reality]] leaves a lot to the [[imagination|imagining]].
| author = [[Mark Twain]]
}}"""
PAGE = """Mở đầu
==Trích dẫn==
* Hoa càng khoe nở, hoa nên rữa / Nước chứa cho đầy, nước ắt vơi (Thơ chữ Nôm, Bài số 52)
** Nguồn: sách
* '''Ðời''' người như [[hoa]]<ref>x</ref> sớm nở tối tàn.
==Liên kết ngoài==
* [http://a.b Trang chủ]
===Con===
* Không lấy câu này
==Khác==
* Lấy câu này nhé bạn.
"""


class FakeWeb:
    def __init__(self, page=PAGE, stamp="2020-01-01T00:00:00Z", people=None):
        self.text, self.stamp, self.people, self.calls = page, stamp, people or {}, []

    def wiki(self, host, **p):
        self.calls.append(p)
        if self.text is None:
            raise b.SourceError("hỏng")
        revision = {"timestamp": "2020-01-01T00:00:00Z" if "rvstart" in p else self.stamp,
                    "slots": {"main": {"content": self.text if "rvstart" in p or self.stamp < "2026" else "* Trang vừa bị phá hoại hôm nay"}}}
        return {"query": {"pages": [{"title": t, "revisions": [revision]} for t in p["titles"].split("|")]}}

    def page(self, url):
        self.calls.append(url)
        return self.text

    def sparql(self, query):
        return [{"name": {"value": n}, **{k: {"value": str(v)} for k, v in d.items()}}
                for n, d in self.people.items() if json.dumps(n, ensure_ascii=False) in query]


def source(**more):
    return {"id": "s", "name": "S", "enabled": True, "type": "wikiquote_pages", "language": "vi", "license": "CC0",
            "url": "https://a.b/ç", "author_check": False, "pages": {"P": "Tác giả"}, **more}


class BuildTest(unittest.TestCase):
    def setUp(self):
        self.folder = tempfile.TemporaryDirectory()
        self.addCleanup(self.folder.cleanup)
        self.root, b.ROOT = b.ROOT, Path(self.folder.name).resolve()
        self.addCleanup(setattr, b, "ROOT", self.root)
        (b.ROOT / "lists").mkdir()

    def run_build(self, *sources, web=None, previous=None, state=None, rules=None):
        state = {} if state is None else state
        return b.build({"sources": list(sources), "rules": rules}, previous or {}, state, web or FakeWeb(), TODAY)

    def test_daily_page(self):
        self.assertEqual(b.parse_daily(DAILY), {"text": "Reality leaves a lot to the imagining.", "author": "Mark Twain"})
        self.assertIsNone(b.parse_daily("trống"))
        picture = DAILY.replace("[[Reality]]", "[[File:A.jpg|292px|by [[B]]]] [[Reality]]")
        self.assertEqual(b.parse_daily(picture), b.parse_daily(DAILY))
        self.assertEqual(b.daily_title(datetime.date(2026, 1, 2)), "Wikiquote:Quote of the day/January 2, 2026")

    def test_daily_source_reads_each_day_once_and_caches_only_usable_quotes(self):
        class Pages(FakeWeb):
            def wiki(self, host, **p):
                self.calls.append(p)
                long = DAILY.replace("leaves", "leaves " * 40)
                return {"query": {"pages": [{"title": t, "revisions": [{"slots": {"main": {"content": long if "January 1," in t else DAILY}}}]}
                                            for t in p["titles"].split("|")]}}
        year = datetime.date.today().year
        daily = source(id="d", type="wikiquote_daily", language="en", from_year=year - 1)
        rules = {"max_length": 200, "wait_days": 30}
        web = Pages()
        first = b.wikiquote_daily(daily, rules, web)
        asked = len(web.calls)
        cache = json.loads((b.ROOT / "cache/d.json").read_text("utf-8"))
        self.assertIsNone(cache[f"{year - 1}-01-01"])
        self.assertEqual(cache[f"{year - 1}-01-02"]["author"], "Mark Twain")
        self.assertTrue(asked > 0 and all(len(c["titles"].split("|")) <= 50 for c in web.calls))
        self.assertEqual(b.wikiquote_daily(daily, rules, web), first)
        self.assertEqual(len(web.calls), asked)

    def test_bullets_skip_references_links_and_citations(self):
        self.assertEqual(b.parse_bullets(PAGE), [
            "Hoa càng khoe nở, hoa nên rữa\nNước chứa cho đầy, nước ắt vơi",
            "Đời người như hoa sớm nở tối tàn.", "Lấy câu này nhé bạn."])

    def test_output_shape(self):
        quotes, credits, _, errors = self.run_build(source())
        self.assertEqual(errors, [])
        self.assertEqual(set(quotes[0]), {"id", "language", "text", "author", "kind", "sourceId"})
        self.assertEqual((quotes[0]["author"], quotes[0]["kind"], len(quotes)), ("Tác giả", "quote", 3))
        self.assertEqual(credits, [{"id": "s", "name": "S", "url": "https://a.b/ç", "license": "CC0"}])
        self.assertIn("https://a.b/%C3%A7", b.credits_page(credits))

    def test_id_ignores_punctuation_but_not_language(self):
        self.assertEqual(b.fingerprint("vi", "Có chí, thì nên."), b.fingerprint("vi", "có chí thì nên"))
        self.assertNotEqual(b.fingerprint("vi", "a b"), b.fingerprint("en", "a b"))

    def test_broken_source_keeps_its_old_quotes(self):
        before = self.run_build(source())[0]
        after, _, lines, errors = self.run_build(source(), web=FakeWeb(None), previous={"quotes": before})
        self.assertEqual(after, before)
        self.assertIn("hỏng", errors[0])
        self.assertIn("LỖI", lines[0])

    def test_sudden_drop_is_an_error(self):
        state = {"s": 100}
        _, _, _, errors = self.run_build(source(), state=state)
        self.assertIn("lần trước 100", errors[0])
        self.assertEqual(state["s"], 100)

    def test_recently_changed_page_uses_the_older_text(self):
        quotes = self.run_build(source(), web=FakeWeb(stamp="2026-12-26T00:00:00Z"))[0]
        self.assertEqual(len(quotes), 3)

    def test_authors_must_be_long_gone(self):
        people = {"A": {"born": 1835, "died": 1910}, "B": {"born": 1946}, "C": {"born": 1900, "died": 1980},
                  "D": {"born": 1889, "died": 1945, "jobs": "http://x/Q82955"},
                  "Mahatma Gandhi": {"born": 1869, "died": 1948, "jobs": "http://x/Q82955"}, "E": {"born": 1880, "died": 1956}}
        known = b.look_up_authors(list(people) + ["Z"], FakeWeb(people=people))
        problem = lambda name: b.author_problem(name, known, ["Mahatma Gandhi"], 2026)
        self.assertIsNone(problem("A"))
        self.assertIsNone(problem("Mahatma Gandhi"))
        for name in ("B", "C", "D", "E", "Z"):
            self.assertIsNotNone(problem(name), name)
        self.assertIsNone(b.author_problem("E", known, [], 2027))

    def test_author_names(self):
        page = "* Một câu nói hay lắm."
        build = lambda **more: self.run_build(source(pages={"P": "Karl Kraus (writer)"}), web=FakeWeb(page), **more)[0]
        self.assertEqual(build()[0]["author"], "Karl Kraus")
        self.assertEqual(build(rules={"block_authors": ["Karl Kraus (writer)"]}), [])

    def test_block_lists(self):
        (b.ROOT / "lists/block-words-vi.txt").write_text("# ghi chú\nsớm nở\n", "utf-8")
        (b.ROOT / "lists/block-quotes.txt").write_text("lấy câu này nhé bạn\n", "utf-8")
        quotes = self.run_build(source())[0]
        self.assertEqual([q["text"][:3] for q in quotes], ["Hoa"])
        pattern = b.word_pattern(["god*", "sin"])
        self.assertTrue(pattern.search("The gods") and pattern.search("a sin."))
        self.assertFalse(pattern.search("since then") or pattern.search("ungodly"))

    def test_text_rules(self):
        rules = {"min_length": 5, "max_length": 40}
        check = lambda text, **s: b.text_problem(text, {"language": "vi", **s}, rules, {"vi": None}, set())
        self.assertIsNone(check("Có chí thì nên"))
        for text in ("Ăn", "a" * 41, "Ăn cháo đá/đái bát", "Bụt nhà (tôi)", "Trong trường hợp:"):
            self.assertIsNotNone(check(text), text)
        self.assertIsNotNone(check("Có chí thì nên", min_words=5))
        self.assertIsNotNone(check("Có chí thì nên", max_length=10))
        self.assertIsNone(check("Có chí\nthì nên"))
        self.assertIsNotNone(check("Có chí\nthì nên", single_line=True))
        for text in ("Libraries are shrines", "ὁ δὲ βίος là đời", "~ Có chí thì nên"):
            self.assertIn("không phải tiếng", check(text))

    def test_json_html_and_text_sources(self):
        data = json.dumps({"d": {"q": [{"t": "Một câu nói hay lắm.", "a": {"n": "Ai đó"}}]}})
        web = FakeWeb(data)
        quotes = self.run_build(source(type="json", fetch="https://a.b/q", items="d.q", text="t", author="a.n"), web=web)[0]
        self.assertEqual((quotes[0]["text"], quotes[0]["author"]), ("Một câu nói hay lắm.", "Ai đó"))
        page = "<div class=q><p>“Một câu<br>nói hay lắm.”</p><i>- Ai đó</i></div>"
        web = FakeWeb(page)
        quotes = self.run_build(source(type="html", fetch="https://a.b/{page}", from_page=1, to_page=2, item=".q",
                                       text="p", author="i"), web=web)[0]
        self.assertEqual((quotes[0]["text"], quotes[0]["author"], len(quotes)), ("Một câu\nnói hay lắm.", "Ai đó", 1))
        self.assertEqual(web.calls, ["https://a.b/1", "https://a.b/2"])
        (b.ROOT / "lists/my.txt").write_text("# x\nHọc ăn, học nói | tục ngữ\nMột câu nói hay lắm. | Ai đó\nKhông có ai nói câu này\n", "utf-8")
        quotes = self.run_build(source(type="text", file="lists/my.txt"))[0]
        self.assertEqual([(q["kind"], q["author"]) for q in quotes], [("proverb", None), ("quote", "Ai đó")])

    def test_bad_configuration_is_reported(self):
        errors = self.run_build(source(license=""), source(id="t", type="lạ"), source(id="t"), source(id="K L"),
                                source(id="u", pages=None))[3]
        self.assertEqual(len(errors), 5)
        self.assertEqual(self.run_build(source(enabled=False))[0], [])

    def test_text_file_cannot_leave_the_folder(self):
        self.assertIn("thư mục", self.run_build(source(type="text", file="../x.txt"))[3][0])

    def test_real_source_list_is_valid(self):
        config = b.yaml.safe_load((self.root / "sources.yaml").read_text("utf-8"))
        self.assertEqual([b.check_source(s) for s in config["sources"]], [None] * len(config["sources"]))


if __name__ == "__main__":
    unittest.main()
