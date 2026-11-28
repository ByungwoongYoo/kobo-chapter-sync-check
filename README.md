# Kobo Chapter Sync Check

If Calibre shows a new chapter but your Kobo still opens the old book, compare the files before resending it. This offline tool reads the EPUB in your library and the EPUB or KEPUB copied to your Kobo. If you also have a converted KEPUB in Calibre, include it to see whether its chapter text matches the device copy.

Run with Python 3.10 or later. All three inputs stay on your computer.

```sh
python kobo_check.py "My Book.epub" "Kobo/My Book.kepub.epub"
python kobo_check.py "My Book.epub" "Kobo/My Book.kepub.epub" --cache "Calibre/My Book.kepub"
```

When the report shows a content difference beyond chapter order or boundaries, use the cache to narrow the search. If the device and cache match, check which format Calibre is sending. If the source and cache match, check the file you sent and the copy you opened. The checker leaves the files untouched.

Each reported chapter is one XHTML document in the EPUB reading order. Differences in chapter boundaries, repeated passages, and reordered chapters can make a match uncertain. Results cover text in DRM-free books. Covers, illustrations, styles, Kobo's on-device index, and annotations are outside the comparison.

The command exits with `0` when the source and device have identical normalized text in each corresponding spine document. It exits with `1` when those sequences differ, including a change in document boundaries, and `2` for unreadable or unsupported input. Run the synthetic checks with `python -B -m unittest -v`.
