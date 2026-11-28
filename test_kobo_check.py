from io import BytesIO
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest
from xml.sax.saxutils import escape
import zipfile

from kobo_check import compare, read_book


def epub(chapters):
    """A small EPUB with real OPF paths, reading order and XHTML content."""
    stream = BytesIO()
    manifest, spine = [], []
    with zipfile.ZipFile(stream, "w") as archive:
        archive.writestr("mimetype", "application/epub+zip")
        archive.writestr("META-INF/container.xml", """
            <container xmlns="urn:oasis:names:tc:opendocument:xmlns:container">
              <rootfiles><rootfile full-path="OPS/book.opf"
                 media-type="application/oebps-package+xml"/></rootfiles>
            </container>""")
        for n, (title, body) in enumerate(chapters):
            manifest.append(f'<item id="x{n}" href="../Text/part%20{n}.xhtml" '
                            'media-type="application/xhtml+xml"/>')
            spine.append(f'<itemref idref="x{n}"/>')
            archive.writestr(f"Text/part {n}.xhtml", '<html xmlns="http://www.w3.org/1999/xhtml">'
                             f'<head><title>Book</title></head><body>{title}{body}</body></html>')
        archive.writestr("OPS/book.opf", '<package xmlns="http://www.idpf.org/2007/opf">'
                         f'<manifest>{"".join(reversed(manifest))}</manifest>'
                         f'<spine>{"".join(spine)}</spine></package>')
    stream.seek(0)
    return stream


def chapter(title, text):
    return f"<h1>{escape(title)}</h1>", f"<p>{escape(text)}</p>"


class KoboCheckTests(unittest.TestCase):
    def setUp(self):
        self.one = chapter("The beginning", "It was late.")
        self.two = chapter("On the road", "They set out.")
        self.three = chapter("Arrival", "They had arrived.")

    def result(self, source, device, cache=None):
        books = [read_book(epub(chapters)) for chapters in (source, device, cache) if chapters is not None]
        code, lines = compare(*books)
        return code, "\n".join(lines)

    def test_normalizes_kobo_spans_without_inventing_spaces(self):
        wrapped = ('<h1><span class="koboSpan">The beginning</span></h1>',
                   '<div><p><span>It was </span><span>late</span><span>.</span></p></div>')
        code, message = self.result([self.one], [wrapped])
        self.assertEqual(code, 0)
        self.assertIn("match in reading order", message)

    def test_changed_cache_and_missing_chapter(self):
        old = [self.one, self.two]
        code, message = self.result(old + [self.three], old, old)
        self.assertEqual(code, 1)
        self.assertIn("Only on source as a complete chapter: 3  Arrival", message)
        self.assertIn("Cache matches the device", message)

    def test_same_heading_but_different_text(self):
        code, message = self.result([self.one], [chapter("The beginning", "Daylight.")], [self.one])
        self.assertEqual(code, 1)
        self.assertIn("Different text under the same label", message)
        self.assertIn("Cache matches the source", message)

    def test_reorder_and_repeated_chapter(self):
        code, message = self.result([self.one, self.two], [self.two, self.one])
        self.assertEqual(code, 1)
        self.assertIn("different order", message)
        _, message = self.result([self.one, self.one], [self.one])
        self.assertIn("Repeated chapter count differs: source 2, device 1", message)

    def test_changed_chapter_boundaries(self):
        split = [("", "<p>First</p>"), ("", "<p>Second</p>")]
        code, message = self.result([("", "<p>First</p><p>Second</p>")], split, split)
        self.assertEqual(code, 1)
        self.assertIn("Continuous text matches", message)
        self.assertNotIn("Only on source", message)
        self.assertNotIn("stale copy", message)

    def test_different_cache_does_not_imply_old_device(self):
        _, message = self.result([self.one, self.two], [self.two], [self.three])
        self.assertIn("All three text sequences differ", message)
        code, message = self.result([self.one], [self.one], [self.three])
        self.assertEqual(code, 0)
        self.assertIn("cache differs", message)

    def test_cli_exit_codes_and_input_integrity(self):
        script = Path(__file__).with_name("kobo_check.py")
        with tempfile.TemporaryDirectory(dir=os.environ.get("KOBO_TEST_TMPDIR")) as directory:
            library = Path(directory, "Source Book.epub")
            device = Path(directory, "Device Copy.kepub.epub")
            library_bytes = epub([self.one, self.two]).getvalue()
            older_bytes = epub([self.one]).getvalue()
            library.write_bytes(library_bytes)
            for content, status in [(library_bytes, 0), (older_bytes, 1), (b"not a ZIP archive", 2)]:
                with self.subTest(status=status):
                    device.write_bytes(content)
                    command = [sys.executable, "-B", str(script), str(library), str(device), "--cache", str(library)]
                    run = subprocess.run(command, text=True, capture_output=True)
                    self.assertEqual(run.returncode, status, run.stderr)
                    if status == 2:
                        self.assertIn("Cannot compare", run.stderr)
                        self.assertNotIn("Traceback", run.stderr)
                    self.assertEqual(library.read_bytes(), library_bytes)
                    self.assertEqual(device.read_bytes(), content)


if __name__ == "__main__":
    unittest.main()
