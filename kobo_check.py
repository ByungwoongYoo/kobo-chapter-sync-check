"""Compare chapter text in a source EPUB, a device copy and an optional cache."""

import argparse
from collections import Counter
from dataclasses import dataclass
from pathlib import Path
import posixpath
import sys
import unicodedata
from urllib.parse import unquote, urlsplit
import xml.etree.ElementTree as ET
import zipfile
import zlib


BLOCKS = set("address article aside blockquote br dd div dl dt figcaption figure footer "
             "h1 h2 h3 h4 h5 h6 header hr li main nav ol p pre section table td th tr ul".split())
HEADINGS = {"h1", "h2", "h3", "h4", "h5", "h6"}
SKIP = {"script", "style", "svg", "math"}
MAX_MEMBER = 12 * 1024 * 1024
MAX_BOOK = 96 * 1024 * 1024


class BookError(ValueError):
    pass


@dataclass(frozen=True)
class Chapter:
    label: str
    text: str


def local_name(tag):
    return tag.rsplit("}", 1)[-1]


def normalize(text):
    return " ".join(unicodedata.normalize("NFC", text).split())


def visible_label(text):
    return "".join(c if c.isprintable() else "?" for c in text)[:160]


def member_path(base, link):
    url = urlsplit(link)
    path = unquote(url.path, errors="strict")
    joined = posixpath.normpath(posixpath.join(base, path))
    if (url.scheme or url.netloc or url.query or not path or path.startswith("/")
            or "\\" in path or joined == ".." or joined.startswith("../")):
        raise BookError(f"unsupported package path: {link!r}")
    return joined


def extract_chapter(root, path):
    body = root.find("{*}body")
    if body is None or local_name(root.tag) != "html":
        raise BookError(f"expected an XHTML body in {path!r}")
    parts = []
    heading = ""
    # Preserve adjacent inline text, including punctuation split among Kobo spans.
    # Use an explicit stack so deeply nested but valid markup does not exhaust recursion.
    stack = [(body, False)]
    while stack:
        element, closing = stack.pop()
        tag = local_name(element.tag)
        if closing:
            if tag in BLOCKS:
                parts.append(" ")
            if element.tail:
                parts.append(element.tail)
            continue
        stack.append((element, True))
        if tag in SKIP:
            continue
        if not heading and tag in HEADINGS:
            heading = normalize("".join(element.itertext()))
        if tag in BLOCKS:
            parts.append(" ")
        if element.text:
            parts.append(element.text)
        stack.extend((child, False) for child in reversed(element))
    return Chapter(visible_label(heading or path), normalize("".join(parts)))


def read_book(path):
    with zipfile.ZipFile(path) as archive:
        names = Counter(archive.namelist())
        total = 0

        def read_xml(name):
            nonlocal total
            if names[name] != 1:
                raise BookError(f"missing or duplicate ZIP member {name!r}")
            info = archive.getinfo(name)
            total += info.file_size
            if info.file_size > MAX_MEMBER or total > MAX_BOOK:
                raise BookError("EPUB exceeds the XML size limit")
            if info.flag_bits & 1:
                raise BookError(f"encrypted ZIP member {name!r}")
            if info.compress_type not in (zipfile.ZIP_STORED, zipfile.ZIP_DEFLATED):
                raise BookError(f"unsupported EPUB compression in {name!r}")
            data = archive.read(info)
            if b"<!ENTITY" in data.replace(b"\0", b""):
                raise BookError(f"custom XML entities are unsupported in {name!r}")
            try:
                return ET.fromstring(data)
            except ET.ParseError as exc:
                raise BookError(f"invalid or encrypted XML in {name!r}: {exc}") from exc

        container = read_xml("META-INF/container.xml")
        rootfiles = container.findall("./{*}rootfiles/{*}rootfile")
        if len(rootfiles) != 1:
            raise BookError("expected one EPUB package rendition")
        package_name = member_path("", rootfiles[0].get("full-path", ""))
        package = read_xml(package_name)
        if any("{http://www.w3.org/XML/1998/namespace}base" in node.attrib for node in package.iter()):
            raise BookError("package paths using xml:base are unsupported")
        items = {}
        for item in package.findall("./{*}manifest/{*}item"):
            identifier = item.get("id")
            if not identifier or identifier in items:
                raise BookError("missing or repeated manifest identifier")
            items[identifier] = item
        chapters = []
        loaded = {}
        text_chars = 0
        for entry in package.findall("./{*}spine/{*}itemref"):
            item = items.get(entry.get("idref"))
            if item is None or item.get("media-type") != "application/xhtml+xml":
                raise BookError("missing or unsupported spine item; expected XHTML")
            name = member_path(posixpath.dirname(package_name), item.get("href", ""))
            if name not in loaded:
                loaded[name] = extract_chapter(read_xml(name), name)
            chapter = loaded[name]
            text_chars += len(chapter.text)
            if len(chapters) >= 4096 or text_chars > MAX_BOOK:
                raise BookError("EPUB exceeds the spine comparison limit")
            chapters.append(chapter)
        if not chapters or not any(ch.text for ch in chapters):
            raise BookError("no readable text in the EPUB spine")
        return chapters


def compare(source, device, cache=None):
    left = [ch.text for ch in source]
    right = [ch.text for ch in device]
    cached = None if cache is None else [ch.text for ch in cache]
    lines = [f"Spine documents: source {len(left)}, device {len(right)}"]
    if cached is not None:
        lines[0] += f", cache {len(cached)}"
    if left == right:
        lines.append("Source and device chapter text match in reading order.")
        if cached is not None:
            lines.append("Cache matches both copies." if cached == left
                         else "The supplied cache differs from both matching copies.")
        return 0, lines

    lines.append("Source and device chapter text differ.")
    continuous_match = " ".join(filter(None, left)) == " ".join(filter(None, right))
    left_counts, right_counts = Counter(left), Counter(right)
    structural_only = continuous_match or left_counts == right_counts
    if cached is not None:
        if cached == right:
            lines.append("Cache matches the device.")
            if not structural_only:
                lines.append("If the source is the latest revision, the cached conversion "
                             "is consistent with the stale copy.")
        elif cached == left:
            lines.append("Cache matches the source.")
            if not structural_only:
                lines.append("Check the transfer and the selected device copy.")
        else:
            lines.append("All three text sequences differ. The stale step is uncertain.")

    if continuous_match:
        lines.append("Continuous text matches. Document boundaries or empty spine items differ.")
        return 1, lines
    shared = {s for s in left_counts if s and left_counts[s] == right_counts[s] == 1}
    if [s for s in left if s in shared] != [s for s in right if s in shared]:
        lines.append("Possible reorder: unchanged chapters occur in a different order.")
    if left_counts == right_counts:
        lines.append("The same full chapter texts occur in both books in a different order.")
        return 1, lines

    labels_left = Counter(ch.label for ch in source)
    labels_right = Counter(ch.label for ch in device)
    device_by_label = {ch.label: (i, ch) for i, ch in enumerate(device, 1)}
    paired_labels = set()
    for i, ch in enumerate(source, 1):
        if labels_left[ch.label] == labels_right[ch.label] == 1:
            j, other = device_by_label[ch.label]
            if ch.text not in right_counts and other.text not in left_counts:
                lines.append(f"Different text under the same label: source {i} / device {j}  {ch.label}")
                paired_labels.add(ch.label)
    for side, chapters, other_counts in (("source", source, right_counts), ("device", device, left_counts)):
        for i, ch in enumerate(chapters, 1):
            if ch.label not in paired_labels and ch.text not in other_counts:
                lines.append(f"Only on {side} as a complete chapter: {i}  {ch.label}")
    for text in left_counts.keys() & right_counts.keys():
        if left_counts[text] != right_counts[text]:
            lines.append(f"Repeated chapter count differs: source {left_counts[text]}, "
                         f"device {right_counts[text]}  {visible_label(text[:60])}")
    lines.append("An unmatched chapter may be missing, edited, split or merged.")
    return 1, lines


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("source", type=Path, help="current library EPUB")
    parser.add_argument("device", type=Path, help="book file copied to the Kobo")
    parser.add_argument("--cache", type=Path, help="optional cached library KEPUB")
    args = parser.parse_args(argv)
    books = []
    for path in (args.source, args.device, args.cache):
        if path is None:
            continue
        try:
            books.append(read_book(path))
        except (OSError, ValueError, RuntimeError, LookupError, EOFError, zipfile.BadZipFile, zlib.error) as exc:
            print(f"Cannot compare {str(path)!r}: {exc}", file=sys.stderr)
            return 2
    code, lines = compare(*books)
    print("\n".join(lines))
    return code


if __name__ == "__main__":
    sys.stdout.reconfigure(errors="backslashreplace")
    sys.exit(main())
