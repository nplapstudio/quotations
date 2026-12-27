"""Collects quotes from the sources in sources.yaml into public/v1/quotes.json.

Every source, whatever its own shape, ends as the same Quote, so the app only
ever reads one format. A source that breaks keeps the quotes it gave last time.
"""
import datetime
import hashlib
import html
import json
import os
import re
import sys
import time
import unicodedata
import urllib.error
import urllib.parse
import urllib.request
import urllib.robotparser
from collections import Counter
from dataclasses import dataclass
from pathlib import Path
from typing import Dict, List, Optional

import yaml

ROOT = Path(__file__).resolve().parent
OUTPUT = ROOT / "public/v1/quotes.json"
CREDITS = ROOT / "public/index.html"
REPORT = ROOT / "report.md"
STATE = ROOT / "cache/state.json"
FORMAT_VERSION = 1
LANGUAGES = ("vi", "en")
KINDS = ("quote", "proverb")
COPYRIGHT_YEARS = 70
POLITICIAN = "Q82955"


@dataclass(frozen=True)
class Raw:
    text: str
    author: Optional[str]
    kind: Optional[str] = None


class SourceError(Exception):
    """A source could not be read; its previous quotes stay."""


# --- Network ---------------------------------------------------------------

class Web:
    def __init__(self):
        contact = os.environ.get("QUOTES_CONTACT", "").strip()
        self.agent = "daily-quotes-bot/1.0" + (f" ({contact})" if contact else "")
        # Wikimedia allows 10 requests a minute without a contact address, 200 with one.
        self.wiki_delay = 0.5 if contact else 6.5
        self.last: Dict[str, float] = {}
        self.robots: Dict[str, urllib.robotparser.RobotFileParser] = {}

    def _wait(self, host: str, delay: float):
        left = self.last.get(host, 0) + delay - time.monotonic()
        if left > 0:
            time.sleep(left)
        self.last[host] = time.monotonic()

    def _open(self, url: str, delay: float, data: Optional[dict] = None, accept: str = "*/*") -> str:
        host = urllib.parse.urlsplit(url).netloc
        key = "wikimedia" if re.search(r"\.(wikiquote|wikidata)\.org$", host) else host
        body = urllib.parse.urlencode(data).encode() if data else None
        for attempt in range(6):
            self._wait(key, delay)
            request = urllib.request.Request(url, data=body, headers={"User-Agent": self.agent, "Accept": accept})
            try:
                with urllib.request.urlopen(request, timeout=60) as answer:
                    charset = answer.headers.get_content_charset() or "utf-8"
                    return answer.read().decode(charset, "replace")
            except urllib.error.HTTPError as error:
                if error.code not in (429, 503) or attempt == 5:
                    raise SourceError(f"{host} trả lỗi {error.code}")
                retry_after = error.headers.get("Retry-After") or ""
                time.sleep(max(int(retry_after) if retry_after.isdigit() else 5, 8 * (attempt + 1)))
            except (urllib.error.URLError, TimeoutError, ConnectionError) as error:
                if attempt == 5:
                    raise SourceError(f"không kết nối được {host}: {error}")
                time.sleep(5 * (attempt + 1))
        raise SourceError(f"không đọc được {host}")

    def wiki(self, host: str, **params) -> dict:
        params.update(format="json", formatversion="2")
        try:
            answer = json.loads(self._open(f"https://{host}/w/api.php", self.wiki_delay, params))
        except ValueError:
            raise SourceError(f"{host} trả về thứ không phải JSON")
        if "error" in answer:
            raise SourceError(f"{host}: {answer['error'].get('info', 'lỗi')}")
        return answer

    def sparql(self, query: str) -> List[dict]:
        text = self._open("https://query.wikidata.org/sparql", self.wiki_delay, {"query": query},
                          "application/sparql-results+json")
        return json.loads(text)["results"]["bindings"]

    def page(self, url: str) -> str:
        parts = urllib.parse.urlsplit(url)
        if parts.scheme not in ("http", "https"):
            raise SourceError(f"địa chỉ không hợp lệ: {url}")
        site = f"{parts.scheme}://{parts.netloc}"
        if site not in self.robots:
            rules = urllib.robotparser.RobotFileParser()
            try:
                rules.parse(self._open(site + "/robots.txt", 2).splitlines())
            except SourceError:
                rules.parse([])  # No readable robots.txt means no rules.
            self.robots[site] = rules
        if not self.robots[site].can_fetch(self.agent, url):
            raise SourceError(f"{parts.netloc} không cho robot đọc {url}")
        return self._open(url, 2)


# --- Cleaning --------------------------------------------------------------

def plain(text: str) -> str:
    """Wiki or HTML markup to plain text; line breaks inside a verse are kept."""
    text = re.sub(r"<!--.*?-->", "", text, flags=re.S)
    text = re.sub(r"<ref[^>]*?/>|<ref.*?</ref>", "", text, flags=re.S)
    text = re.sub(r"<br\s*/?>", "\n", text, flags=re.I)
    text = re.sub(r"\[\[\s*(?:File|Image|Tập tin|Hình)\s*:(?:[^\[\]]|\[\[[^\]]*\]\])*\]\]", "", text, flags=re.I)
    text = re.sub(r"\[\[(?:[^|\]]*\|)?([^\]]*)\]\]", r"\1", text)
    text = re.sub(r"\[https?://\S+\s*([^\]]*)\]", r"\1", text)
    text = re.sub(r"\{\{[^{}]*\}\}", "", text)
    text = re.sub(r"<[^>]+>", "", text)
    text = html.unescape(text).replace("'''", "").replace("''", "")
    return tidy(text)


def tidy(text: str) -> str:
    text = unicodedata.normalize("NFC", text).replace("\u00d0", "Đ").replace("\u00a0", " ")
    lines = [re.sub(r"\s+", " ", line).strip() for line in text.split("\n")]
    text = "\n".join(line for line in lines if line)
    text = re.sub(r"\s+([,.;:!?])", r"\1", text)
    while len(text) > 1 and (text[0], text[-1]) in (('"', '"'), ("“", "”"), ("«", "»"), ("‘", "’")):
        text = text[1:-1].strip()
    return text


def fingerprint(language: str, text: str) -> str:
    """Same words, same id, whatever the punctuation; the app can rely on it between runs."""
    words = " ".join(re.findall(r"\w+", text.casefold()))
    return hashlib.sha1(f"{language}:{words}".encode()).hexdigest()[:12]


def read_list(name: str) -> List[str]:
    path = ROOT / "lists" / name
    if not path.exists():
        return []
    lines = (unicodedata.normalize("NFC", line).strip() for line in path.read_text("utf-8").splitlines())
    return [line for line in lines if line and not line.startswith("#")]


# --- Sources ---------------------------------------------------------------

MONTHS = ("January February March April May June July August September October November December").split()


def daily_title(day: datetime.date) -> str:
    return f"Wikiquote:Quote of the day/{MONTHS[day.month - 1]} {day.day}, {day.year}"


def parse_daily(wikitext: str) -> Optional[dict]:
    quote = re.search(r"^\s*\|\s*quote\s*=(.*?)(?=^\s*\|\s*\w+\s*=|^\}\}|\Z)", wikitext, re.S | re.M)
    author = re.search(r"^\s*\|\s*author\s*=(.*?)(?=^\s*\|\s*\w+\s*=|^\}\}|\Z)", wikitext, re.S | re.M)
    if not quote or not author:
        return None
    link = re.search(r"\[\[([^|\]]+)", author[1])
    name = plain(link[1] if link else author[1])
    name = re.sub(r"^~\s*|\s*~$|^w:", "", name).strip()
    text = plain(quote[1])
    return {"text": text, "author": name} if text and name else None


def wikiquote_daily(source: dict, rules: dict, web: Web) -> List[Raw]:
    """Days already read are kept in the cache, so a monthly run asks for one month."""
    path = ROOT / f"cache/{source['id']}.json"
    known = json.loads(path.read_text("utf-8")) if path.exists() else {}
    last = datetime.date.today() - datetime.timedelta(rules["wait_days"])
    day, missing = datetime.date(source.get("from_year", 2012), 1, 1), []
    while day <= last:
        if day.isoformat() not in known:
            missing.append(day)
        day += datetime.timedelta(1)
    for start in range(0, len(missing), 50):
        days = missing[start:start + 50]
        titles = {daily_title(d): d.isoformat() for d in days}
        answer = web.wiki("en.wikiquote.org", action="query", prop="revisions", rvprop="content",
                          rvslots="main", titles="|".join(titles))
        found = {p["title"]: p["revisions"][0]["slots"]["main"]["content"]
                 for p in answer["query"]["pages"] if "revisions" in p}
        for title, date in titles.items():
            quote = parse_daily(found[title]) if title in found else None
            # The cache is public too, so it holds no long passage or song that can never be used.
            known[date] = quote if quote and fits(quote["text"], source, rules) else None
        write_json(path, dict(sorted(known.items())))
    newest_first = (known[date] for date in sorted(known, reverse=True))
    return [Raw(q["text"], q["author"]) for q in newest_first if q]


SKIPPED_SECTIONS = re.compile(
    r"liên kết|tham khảo|xem thêm|chú thích|ghi chú|nói về|viết về|đề tặng|nhận xét|đánh giá|sai lầm|gán ghép", re.I)


def parse_bullets(wikitext: str) -> List[str]:
    """First level bullets; deeper ones hold the reference of the quote above."""
    quotes, skipped_level = [], None
    for line in wikitext.splitlines():
        heading = re.match(r"^(=+)\s*(.*?)\s*=+\s*$", line)
        if heading:
            level = len(heading[1])
            if skipped_level is None or level <= skipped_level:
                skipped_level = level if SKIPPED_SECTIONS.search(heading[2]) else None
            continue
        bullet = re.match(r"^\*(?![*:#])\s*(.+)$", line)
        if bullet and skipped_level is None:
            text = plain(bullet[1])
            text = re.sub(r"\s*\([^()]*\)\s*$", "", text)  # "(Thơ chữ Nôm, bài 41)"
            text = re.sub(r"\s+/\s+", "\n", text)
            if text:
                quotes.append(text)
    return quotes


def wikiquote_pages(source: dict, rules: dict, web: Web) -> List[Raw]:
    host = f"{source['language']}.wikiquote.org"
    pages, found, moved = source["pages"], {}, {}
    before = datetime.datetime.now(datetime.timezone.utc) - datetime.timedelta(rules["wait_days"])
    before = before.strftime("%Y-%m-%dT%H:%M:%SZ")
    names = list(pages)
    for start in range(0, len(names), 50):
        answer = web.wiki(host, action="query", prop="revisions", rvprop="content|timestamp",
                          rvslots="main", redirects="1", titles="|".join(names[start:start + 50]))["query"]
        for change in answer.get("normalized", []) + answer.get("redirects", []):
            moved[change["from"]] = change["to"]
        for page in answer["pages"]:
            if "revisions" in page:
                found[page["title"]] = page["revisions"][0]
    raws, lost = [], []
    for name, author in pages.items():
        title = moved.get(name, name)
        revision = found.get(moved.get(title, title))
        if revision is None:
            lost.append(name)
            continue
        if revision["timestamp"] > before:
            answer = web.wiki(host, action="query", prop="revisions", rvprop="content|timestamp", rvslots="main",
                              redirects="1", titles=name, rvstart=before, rvdir="older", rvlimit="1")
            older = answer["query"]["pages"][0].get("revisions")
            if not older:
                continue  # The whole page is newer than the waiting time.
            revision = older[0]
        raws += [Raw(text, author) for text in parse_bullets(revision["slots"]["main"]["content"])]
    if lost:
        raise SourceError("không thấy trang " + ", ".join(lost))
    return raws


def dig(value, path: Optional[str]):
    for key in filter(None, (path or "").split(".")):
        value = value[int(key)] if isinstance(value, list) else (value or {}).get(key)
    return value


def json_source(source: dict, rules: dict, web: Web) -> List[Raw]:
    try:
        items = dig(json.loads(web.page(source["fetch"])), source.get("items"))
        return [Raw(tidy(str(dig(item, source["text"]) or "")), tidy(str(dig(item, source.get("author", "")) or "")) or None)
                if source.get("author") else Raw(tidy(str(dig(item, source["text"]) or "")), None) for item in items]
    except (ValueError, TypeError, AttributeError, IndexError) as error:
        raise SourceError(f"JSON không đúng như đã khai: {error}")


def html_source(source: dict, rules: dict, web: Web) -> List[Raw]:
    from bs4 import BeautifulSoup
    raws, first = [], source.get("from_page", 1)
    for number in range(first, source.get("to_page", first) + 1):
        page = BeautifulSoup(web.page(source["fetch"].replace("{page}", str(number))), "html.parser")
        for item in page.select(source["item"]):
            text = item.select_one(source["text"])
            author = item.select_one(source["author"]) if source.get("author") else None
            if text:
                name = tidy(author.get_text(" ")).lstrip("-–— ") if author else ""
                raws.append(Raw(tidy(text.get_text("\n")), name or None))
    return raws


def text_source(source: dict, rules: dict, web: Web) -> List[Raw]:
    path = (ROOT / source["file"]).resolve()
    if ROOT not in path.parents:
        raise SourceError("file phải nằm trong thư mục này")
    raws = []
    for line in read_list(path.name) if path.parent == ROOT / "lists" else path.read_text("utf-8").splitlines():
        text, _, author = line.rpartition("|") if "|" in line else (line, "", "")
        proverb = author.strip().casefold() in ("tục ngữ", "ca dao", "proverb")
        raws.append(Raw(tidy(re.sub(r"\s+/\s+", "\n", text)), None if proverb else author.strip() or None,
                        "proverb" if proverb else None))
    return raws


READERS = {"wikiquote_daily": wikiquote_daily, "wikiquote_pages": wikiquote_pages,
           "json": json_source, "html": html_source, "text": text_source}


# --- Rules -----------------------------------------------------------------

def look_up_authors(names: List[str], web: Web) -> Dict[str, Optional[dict]]:
    """Birth, death and occupation from Wikidata; None when the person is not found."""
    path = ROOT / "cache/authors.json"
    known = json.loads(path.read_text("utf-8")) if path.exists() else {}
    unknown = sorted(set(names) - set(known))
    for start in range(0, len(unknown), 150):
        group = unknown[start:start + 150]
        values = " ".join(json.dumps(name, ensure_ascii=False) + "@en" for name in group)
        rows = web.sparql(f"""
            SELECT ?name (MIN(YEAR(?b)) AS ?born) (MAX(YEAR(?d)) AS ?died) (GROUP_CONCAT(DISTINCT ?o) AS ?jobs) WHERE {{
              VALUES ?name {{ {values} }}
              VALUES ?site {{ <https://en.wikiquote.org/> <https://en.wikipedia.org/> }}
              ?article schema:name ?name; schema:isPartOf ?site; schema:about ?person.
              ?person wdt:P31 wd:Q5.
              OPTIONAL {{ ?person wdt:P569 ?b }} OPTIONAL {{ ?person wdt:P570 ?d }} OPTIONAL {{ ?person wdt:P106 ?o }}
            }} GROUP BY ?name""")
        found = {row["name"]["value"]: {
            "born": int(row["born"]["value"]) if "born" in row else None,
            "died": int(row["died"]["value"]) if "died" in row else None,
            "politician": POLITICIAN in re.findall(r"Q\d+", row.get("jobs", {}).get("value", "")),
        } for row in rows}
        known.update({name: found.get(name) for name in group})
        write_json(path, dict(sorted(known.items())))
    return known


def author_problem(name: Optional[str], authors: Dict[str, Optional[dict]], allowed: List[str], year: int) -> Optional[str]:
    person = authors.get(name)
    if person is None:
        return "không tra được tác giả"
    born, died = person["born"], person["died"]
    if died is None and (born is None or born > 1850):
        return "tác giả còn sống hoặc không rõ năm mất"
    if died is not None and died + COPYRIGHT_YEARS >= year:
        return "tác giả mất chưa quá 70 năm"
    if person["politician"] and (born or 0) >= 1850 and name not in allowed:
        return "chính khách"
    return None


def word_pattern(words: List[str]) -> Optional["re.Pattern"]:
    parts = [re.escape(w[:-1]) + r"\w*" if w.endswith("*") else re.escape(w) for w in words]
    return re.compile(r"(?<!\w)(?:" + "|".join(parts) + r")(?!\w)", re.I) if parts else None


FOREIGN_SCRIPT = re.compile(r"[\u0370-\u03ff\u0400-\u04ff\u0590-\u06ff\u0900-\u097f\u3040-\u30ff\u4e00-\u9fff~]")
VIETNAMESE = re.compile(r"[ăâđêôơưàáảãạằắẳẵặầấẩẫậèéẻẽẹềếểễệìíỉĩịòóỏõọồốổỗộờớởỡợùúủũụừứửữựỳýỷỹỵ]", re.I)


def fits(text: str, source: dict, rules: dict) -> bool:
    return (len(text) <= source.get("max_length", rules["max_length"])
            and text.count("\n") <= (0 if source.get("single_line") else 3))


def text_problem(text: str, source: dict, rules: dict, blocked: Dict[str, Optional["re.Pattern"]], banned: set) -> Optional[str]:
    if len(text) < rules["min_length"] or len(text.split()) < source.get("min_words", 1):
        return "quá ngắn"
    if not fits(text, source, rules):
        return "quá dài hoặc quá nhiều dòng"
    if re.search(r"[/=(){}\[\]|<>]|https?:|\bISBN\b", text) or text.endswith((":", ",", "...", "…")):
        return "ghi nhiều dị bản hoặc không trọn câu"
    if FOREIGN_SCRIPT.search(text) or (source["language"] == "vi" and not VIETNAMESE.search(text)):
        return "không phải tiếng " + ("Việt" if source["language"] == "vi" else "Anh")
    if fingerprint(source["language"], text) in banned:
        return "nằm trong block-quotes.txt"
    pattern = blocked[source["language"]]
    if pattern and pattern.search(text):
        return "có từ trong block-words"
    return None


# --- Build -----------------------------------------------------------------

def write_json(path: Path, value):
    path.parent.mkdir(parents=True, exist_ok=True)
    temporary = path.with_suffix(".tmp")
    temporary.write_text(json.dumps(value, ensure_ascii=False, indent=1) + "\n", "utf-8")
    temporary.replace(path)


def check_source(source: dict) -> Optional[str]:
    needed = {"json": ("fetch", "text"), "html": ("fetch", "item", "text"), "text": ("file",)}
    needed["wikiquote_pages"] = ("pages",)
    if source.get("type") not in READERS:
        return f"type không hợp lệ: {source.get('type')}"
    if source.get("language") not in LANGUAGES:
        return "language phải là vi hoặc en"
    if source.get("kind", "quote") not in KINDS:
        return "kind phải là quote hoặc proverb"
    if not str(source.get("license") or "").strip():
        return "chưa ghi license"
    lost = [key for key in ("name",) + needed.get(source["type"], ()) if not source.get(key)]
    return "thiếu " + ", ".join(lost) if lost else None


def build(config: dict, previous: dict, state: dict, web: Web, today: datetime.date):
    rules = {"min_length": 15, "max_length": 200, "wait_days": 30, "allow_authors": [], "block_authors": [], **(config.get("rules") or {})}
    blocked = {lang: word_pattern(read_list(f"block-words-{lang}.txt")) for lang in LANGUAGES}
    banned = {fingerprint(lang, line) for line in read_list("block-quotes.txt") for lang in LANGUAGES}
    quotes, credits, lines, errors, seen, ids = [], [], [], [], set(), set()
    old = {}
    for quote in previous.get("quotes", []):
        old.setdefault(quote["sourceId"], []).append(quote)

    for source in config["sources"]:
        name = str(source.get("id") or "")
        if not re.fullmatch(r"[a-z0-9-]+", name) or name in ids:
            errors.append(f"{name or '(không có id)'}: id trống, trùng, hoặc có ký tự lạ")
            continue
        ids.add(name)
        if not source.get("enabled"):
            lines.append(f"| {name} | tắt | 0 | 0 | |")
            continue
        problem, raws = check_source(source), []
        if not problem:
            try:
                raws = READERS[source["type"]](source, rules, web)
                last = state.get(name, 0)
                if source["type"] != "text" and (not raws or len(raws) < last * 0.7):
                    problem = f"chỉ đọc được {len(raws)} câu, lần trước {last}"
                authors = {}
                if not problem and source.get("author_check", True) and source.get("kind") != "proverb":
                    authors = look_up_authors([r.author for r in raws if r.author], web)
            except SourceError as error:
                problem = str(error)
        reasons, kept = Counter(), []
        if problem:
            errors.append(f"{name}: {problem}")
            raws = [Raw(q["text"], q["author"], q["kind"]) for q in old.get(name, [])]
        else:
            state[name] = len(raws)
        for raw in raws:
            kind = raw.kind or source.get("kind", "quote")
            reason = text_problem(raw.text, source, rules, blocked, banned)
            if not reason and kind == "quote":
                if not raw.author:
                    reason = "không có tác giả"
                elif raw.author in rules["block_authors"]:
                    reason = "nằm trong block_authors"
                elif not problem and source.get("author_check", True):
                    reason = author_problem(raw.author, authors, rules["allow_authors"], today.year)
            key = fingerprint(source["language"], raw.text)
            if not reason and key in seen:
                reason = "trùng"
            if reason:
                reasons[reason] += 1
                continue
            if len(kept) >= source.get("max_items", 5000):
                reasons["vượt max_items"] += 1
                continue
            seen.add(key)
            kept.append({"id": key, "language": source["language"], "text": raw.text,
                         # Wiki names carry a hint such as "Karl Kraus (writer)".
                         "author": re.sub(r"\s*\([^()]*\)$", "", raw.author) if kind == "quote" else None,
                         "kind": kind, "sourceId": name})
        quotes += kept
        if kept:
            credits.append({"id": name, "name": source["name"], "url": source.get("url") or None,
                            "license": source["license"]})
        why = ", ".join(f"{text} {count}" for text, count in reasons.most_common())
        lines.append(f"| {name} | {'LỖI, giữ câu cũ' if problem else 'tốt'} | {len(raws)} | {len(kept)} | {why} |")
    return quotes, credits, lines, errors


def credits_page(credits: List[dict]) -> str:
    rows = "".join(
        f"<li>{'<a href=%s>%s</a>' % (html.escape(json.dumps(urllib.parse.quote(c['url'], safe=':/?=&%#')), quote=False), html.escape(c['name'])) if c['url'] else html.escape(c['name'])}"
        f" ({html.escape(c['license'])})</li>" for c in credits)
    return ("<!doctype html><html lang=vi><meta charset=utf-8><meta name=viewport content='width=device-width'>"
            "<title>Nguồn trích dẫn</title><body style='font:16px/1.6 system-ui;max-width:40em;margin:2em auto;padding:0 1em'>"
            f"<h1>Nguồn trích dẫn / Quote sources</h1><ul>{rows}</ul>"
            "<p>Các câu từ Wikiquote đã được chọn lọc và bỏ định dạng, phát hành theo "
            "<a href='https://creativecommons.org/licenses/by-sa/4.0/deed.vi'>CC BY-SA 4.0</a>.<br>"
            "Quotes from Wikiquote were selected and stripped of formatting, and are shared under CC BY-SA 4.0.</p>")


def main() -> int:
    if "--check-report" in sys.argv:
        broken = re.findall(r"^- LỖI: (.*)$", REPORT.read_text("utf-8"), re.M)
        print("\n".join(broken) or "Mọi nguồn đều tốt.")
        return 1 if broken else 0
    config = yaml.safe_load((ROOT / "sources.yaml").read_text("utf-8"))
    previous = json.loads(OUTPUT.read_text("utf-8")) if OUTPUT.exists() else {}
    state = json.loads(STATE.read_text("utf-8")) if STATE.exists() else {}
    now = datetime.datetime.now(datetime.timezone.utc).replace(microsecond=0)
    quotes, credits, lines, errors = build(config, previous, state, Web(), now.date())
    if not quotes:
        print("Không có câu nào, giữ nguyên file cũ.", *errors, sep="\n")
        return 1
    old_ids = {q["id"] for q in previous.get("quotes", [])}
    new = [q for q in quotes if q["id"] not in old_ids]
    if quotes != previous.get("quotes") or credits != previous.get("sources"):
        write_json(OUTPUT, {"version": FORMAT_VERSION, "updatedAt": now.isoformat().replace("+00:00", "Z"),
                            "sources": credits, "quotes": quotes})
    CREDITS.write_text(credits_page(credits), "utf-8")
    write_json(STATE, state)
    count = Counter(q["language"] for q in quotes)
    report = [f"# Lần chạy {now:%d/%m/%Y %H:%M} UTC", "",
              f"Tổng {len(quotes)} câu: {count['vi']} tiếng Việt, {count['en']} tiếng Anh. "
              f"Mới {len(new)}, bỏ {len(old_ids - {q['id'] for q in quotes})}.", ""]
    report += [f"- LỖI: {error}" for error in errors] + ([""] if errors else [])
    report += ["| Nguồn | Tình trạng | Đọc được | Vào app | Bị bỏ vì |", "|---|---|---|---|---|", *lines, ""]
    if new and old_ids:
        report += ["## Câu mới", ""] + [f"- {q['text']!r} ({q['author'] or 'tục ngữ'})" for q in new[:200]] + [""]
    REPORT.write_text("\n".join(report), "utf-8")
    print("\n".join(report[:14]))
    return 0


if __name__ == "__main__":
    sys.exit(main())
