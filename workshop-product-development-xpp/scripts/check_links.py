"""Check local HTML/Markdown links and HTML anchors without opening a browser or the network."""
import argparse
from collections import Counter
from html.parser import HTMLParser
from pathlib import Path
import re
import sys
from urllib.parse import unquote, urlsplit


class Links(HTMLParser):
    def __init__(self):
        super().__init__()
        self.targets = []
        self.ids = []

    def handle_starttag(self, tag, attrs):
        attrs = dict(attrs)
        if attrs.get('id'):
            self.ids.append(attrs['id'])
        if tag == 'a' and attrs.get('href'):
            self.targets.append((attrs['href'], False))
        if tag in ('img','source') and attrs.get('src'):
            self.targets.append((attrs['src'], True))


def inspect_html(path, cache):
    if path not in cache:
        parsed = Links()
        parsed.feed(path.read_text(encoding='utf-8-sig'))
        parsed.close()
        cache[path] = parsed
    return cache[path]


def markdown_links(text):
    # Only inline links and images. Strip fenced code before matching conventional Markdown targets.
    code_free = re.sub(r'^([ 	]{0,3})(`{3,}|~{3,})[^\n]*\n.*?^\1\2[ 	]*$', '', text, flags=re.M|re.S)
    pattern = r'(!?)\[[^\]\n]*\]\(\s*(?:<([^>\n]+)>|([^\s()]+))(?:\s+["\'][^\n]*?["\'])?\s*\)'
    for match in re.finditer(pattern, code_free):
        yield match.group(2) or match.group(3), bool(match.group(1))


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('files', nargs='+', type=Path)
    args = parser.parse_args()
    counts = Counter()
    problems = []
    html_cache = {}
    try:
        for file in args.files:
            file = file.resolve(strict=True)
            if file.suffix.lower() in ('.html','.htm'):
                page = inspect_html(file, html_cache)
                duplicates = [k for k,n in Counter(page.ids).items() if n>1]
                if duplicates:
                    problems.append(f'{file.name}: duplicate anchors {duplicates}')
                links = page.targets
            elif file.suffix.lower() in ('.md','.markdown'):
                links = markdown_links(file.read_text(encoding='utf-8-sig'))
            else:
                raise ValueError(f'Unsupported input type: {file.name}')
            for link, needs_file in links:
                parts = urlsplit(link)
                if parts.scheme or parts.netloc:
                    counts['external_unchecked'] += 1
                    continue
                dest = (file.parent/unquote(parts.path)).resolve() if parts.path else file
                if dest.is_dir() and not needs_file and not parts.fragment:
                    counts['local_targets'] += 1
                    counts['directory_links'] += 1
                    continue
                if not dest.is_file():
                    problems.append(f'{file.name}: missing local target {link}')
                    continue
                counts['local_targets'] += 1
                if parts.fragment and dest.suffix.lower() in ('.html','.htm'):
                    counts['html_anchors'] += 1
                    if unquote(parts.fragment) not in inspect_html(dest,html_cache).ids:
                        problems.append(f'{file.name}: missing anchor {link}')
    except (OSError, ValueError) as exc:
        problems.append(str(exc))
    for key,value in sorted(counts.items()):
        print(f'{key}: {value}')
    for problem in problems:
        print(problem,file=sys.stderr)
    return 1 if problems else 0


if __name__=='__main__':
    sys.exit(main())
