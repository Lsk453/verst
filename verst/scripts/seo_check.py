"""Read-only static HTML preflight. Python 3.10+."""
import argparse
from collections import defaultdict
from html.parser import HTMLParser
from pathlib import Path
import re
import sys
from urllib.parse import urljoin, urlsplit, unquote
import xml.etree.ElementTree as ET


class Page(HTMLParser):
    def __init__(self):
        super().__init__()
        self.fields = defaultdict(list)
        self.active = None

    def handle_starttag(self, tag, attrs):
        a = {k: v or "" for k, v in attrs}
        name = a.get("name", "").lower()
        if tag in ("title", "h1"):
            self.active = tag
            self.fields[tag].append("")
        if tag == "meta" and name == "description":
            self.fields[name].append(a.get("content", ""))
        if tag == "meta" and name in ("robots", "googlebot", "yandex"):
            if re.search(r"\b(noindex|none)\b", a.get("content", ""), re.I):
                self.fields["excluded"].append(name)
        if tag == "link" and "canonical" in a.get("rel", "").lower().split():
            self.fields["canonical"].append(a.get("href", "").strip())
        if tag == "img" and "alt" not in a:
            self.fields["alt"].append(1)

    def handle_data(self, data):
        if self.active:
            self.fields[self.active][-1] += data

    def handle_endtag(self, tag):
        if tag == self.active:
            self.active = None


def audit(root, base):
    issues = []
    groups = defaultdict(list)
    pages = set()
    count = 0
    for p in sorted(root.rglob("*")):
        if p.suffix.lower() not in (".htm", ".html") or not p.is_file():
            continue
        if not p.resolve().is_relative_to(root):
            continue
        route = "/" + p.relative_to(root).as_posix()
        if route.endswith("/index.html"):
            route = route[:-10]
        url = base + route
        count += 1
        parser = Page()
        parser.feed(p.read_text(encoding="utf-8-sig"))
        parser.close()
        f = parser.fields
        if f["excluded"]:
            issues.append(f"{route} noindex: {', '.join(f['excluded'])}")
        else:
            pages.add(url)
        for key in ("title", "h1", "description", "canonical"):
            values = f[key]
            if len(values) != 1 or not values[0].strip():
                issues.append(f"{route} check {key}: expected one nonempty value")
            elif key == "canonical":
                if unquote(values[0]) != url:
                    issues.append(f"{route} check canonical target")
            elif key != "h1":
                groups[key, " ".join(values[0].casefold().split())].append(route)
        if f["alt"]:
            issues.append(f"{route} missing alt: {len(f['alt'])}")
    if not count:
        issues.append("No HTML pages found")
    for (key, _), routes in groups.items():
        if len(routes) > 1:
            issues.append(f"duplicate {key}: {', '.join(routes)}")
    robots = root / "robots.txt"
    sitemap = root / "sitemap.xml"
    for path in (robots, sitemap):
        if not path.resolve().is_relative_to(root):
            raise ValueError("File outside build directory")
    if robots.is_file():
        lines = robots.read_text(encoding="utf-8-sig").splitlines()
        rules = [line.partition("#")[0].strip() for line in lines]
        if any(re.fullmatch(r"disallow:\s*/", line, re.I) for line in rules):
            issues.append("robots.txt: Disallow / found; check affected agents and exceptions")
        if not any(re.match("(?i)sitemap:", line) and line.partition(":")[2].strip()
                   == base + "/sitemap.xml" for line in rules):
            issues.append("robots.txt: check Sitemap URL")
    else:
        issues.append("robots.txt missing")
    if not sitemap.is_file():
        issues.append("sitemap.xml missing")
    elif sitemap.stat().st_size > 52428800:
        issues.append("sitemap.xml too large")
    else:
        xml = ET.parse(sitemap).getroot()
        if xml.tag.split("}")[-1] != "urlset":
            issues.append("Check sitemap index or unsupported root manually")
        else:
            urls = [unquote((n.text or "").strip()) for n in xml.findall("{*}url/{*}loc")]
            if len(set(urls)) < len(urls):
                issues.append("Duplicate sitemap URLs")
            if len(urls) > 50000:
                issues.append("Split sitemap")
            for url in sorted(pages - set(urls)):
                issues.append("Missing from sitemap: " + url)
            for url in sorted(set(urls) - pages):
                issues.append("Check sitemap entry (excluded or unmatched): " + url)
    print(f"HTML: {count}; review: {len(issues)}")
    for issue in issues:
        print(issue)
    return int(bool(issues))


if __name__ == "__main__":
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("directory", type=Path)
    cli.add_argument("origin")
    args = cli.parse_args()
    base = args.origin.rstrip("/")
    parts = urlsplit(base)
    if (not args.directory.is_dir() or parts.scheme not in ("http", "https")
            or not parts.hostname or parts.username or parts.path or parts.query or parts.fragment):
        cli.error("Expected a build directory and http(s) origin without path")
    try:
        sys.exit(audit(args.directory.resolve(), base))
    except (OSError, ValueError, ET.ParseError) as error:
        cli.error(str(error))
