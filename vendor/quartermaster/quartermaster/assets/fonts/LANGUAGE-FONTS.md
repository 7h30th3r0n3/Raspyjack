# Language font assets

The ordinary Latin UI continues to use the existing Inter and JetBrains Mono
assets. `QuartermasterUI-Regular.ttf` and `QuartermasterUI-Bold.ttf` are loaded
only for text containing Arabic, Devanagari, Bengali or CJK characters. They are
derived from Noto Sans, Noto Sans Arabic, Noto Sans Devanagari, Noto Sans Bengali
and Noto Sans CJK. Their font license remains the SIL Open Font License 1.1;
see the adjacent `Noto*-OFL.txt` files. Original copyright notices are retained
in the font name tables. The modified family is named **Quartermaster UI**.

The fonts keep the source outlines and OpenType shaping tables. FontTools
merging retains the primary Latin font's hint programs and removes the other
fonts' incompatible hint programs. The additional scripts are rasterized from
their original outlines by FreeType. Font size and compact UI layout therefore
need visual review, particularly at 8–11 pixels.

Pillow must have RAQM support for the Arabic, Farsi, Hindi, Bengali and Chinese
language packs. RAQM combines HarfBuzz shaping and bidirectional layout. A
font's glyphs alone are insufficient for these packs. The renderer uses the
same face, language and direction for measurements, cached masks and drawing.
It never reverses strings manually.

The CJK subset includes every Han character in the shipped language catalogs
and the native language names, plus three characters used to check regional
forms in the rendering tests. Noto's OpenType `locl` substitutions remain in
the font. The tags `zh-Hans-CN`, `zh-Hant-TW` and `zh-Hant-HK` select the mainland
China, Taiwan and Hong Kong glyph forms respectively. The three catalogs
remain separate translations.

These bundled fonts are UI subsets, not complete CJK fonts. An uncommon Han
character received in an SSID or device name may be absent. On Debian systems
with the optional `fonts-noto-cjk` package, a lazily loaded Noto Sans CJK
collection supplies such CJK-only strings. That fallback does not apply to a
line mixing uncommon Han characters with Arabic or Indic text, because a
single Pillow text run uses one font. Missing glyphs affect display only;
names and other received data are not changed in storage or export.

`language-font-sources.json` records the pinned upstream URLs and SHA256 of
each original font and license. `language-fonts.json` records the resulting
file hashes, coverage ranges, CJK codepoints and FontTools version. To rebuild,
download those original files to a local source directory, install the
recorded FontTools version in a build environment, then run:

```sh
python tools/build_language_fonts.py --sources /path/to/noto-originals
```

The builder reads all `quartermaster/assets/languages/*.json` catalogs and
checks original-file hashes before generating the assets. FontTools is a
build dependency only. Rebuild after adding a new CJK character to a catalog.

Authoritative background:

- [Noto font distribution](https://notofonts.github.io/)
- [Noto CJK deployment formats and localized forms](https://github.com/notofonts/noto-cjk/blob/main/Sans/README.md)
- [Pillow text direction and language options](https://pillow.readthedocs.io/en/stable/reference/ImageDraw.html)
- [Unicode bidirectional isolates](https://www.unicode.org/reports/tr9/)
