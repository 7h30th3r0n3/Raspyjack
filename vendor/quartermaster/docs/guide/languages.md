# Interface languages

[Back to the guide](README.md)

Quartermaster 1.5.9 includes an optional translation preview. English is the default. Each language has its own JSON pack, so changes to one translation can be reviewed independently. Packs ship with the application and work offline; switching languages does not download software.

## Choose a language

1. Open **Settings** from the main menu.
2. Find **Screen > Language** and press **OK**. On CardputerZero or a USB keyboard, **L** opens the same list from anywhere in Settings.
3. Choose a language by its native name. The change applies immediately and is saved for the next launch.
4. To return to English, open the list again and choose its first entry, **English**. The list title remains **Language** in every locale.

On Waveshare hardware, select the Language setting with the normal joystick and confirm controls. A separate firmware image is not needed for each language. CardputerZero and DIY retain their existing separate application packages and platform boundaries.

| Pack | Native name | Convention |
| --- | --- | --- |
| `en` | English | Source interface and fallback |
| `zh-Hans-CN` | 简体中文 | Simplified Chinese, mainland conventions |
| `zh-Hant-TW` | 繁體中文（台灣） | Traditional Chinese, Taiwan wording and glyph forms |
| `zh-Hant-HK` | 繁體中文（香港） | Traditional Chinese, Hong Kong wording and glyph forms |
| `ar` | العربية | Modern Standard Arabic |
| `fr` | Français | French |
| `es` | Español | Spanish |
| `de` | Deutsch | German |
| `pl` | Polski | Polish |
| `hi` | हिन्दी | Hindi |
| `bn` | বাংলা | Bengali |
| `fa` | فارسی | Persian |
| `it` | Italiano | Italian |

Hong Kong has its own catalog. It is not an automatic character conversion of the mainland or Taiwan pack. Hindi and Bengali also have separate catalogs and fonts for their scripts. Japanese is not included in this first set.

## Coverage and review status

Each catalog contains 2,620 messages and 33 counted-phrase groups. Coverage includes the main menu, Settings, the live wardrive and saved summary, Hardware, Logs, Uploads and common dialogs, along with:

- Scout connection checks, GPIO link status, explicit recovery, detached USB flashing and node roles.
- Ordinary and wireless node setup, Biscuit and Dual Band Wardriver modes.
- Recon lists, detection categories, confidence and evidence, device details, signal finding, watch lists and reports.
- Aircraft lists and tracks, spectrum controls, receiver checks, audio listening and recordings.
- Stats, sign-in notices, host-radio choices and the shared Waveshare navigation controls.
- LoRa receiving, public messaging, packet and node details, and recording-protection notices.

Recognized application-owned statuses are translated when displayed. Raw operating-system, driver, external-service and firmware diagnostics may remain in English. Received names, identifiers, channel labels defined by another system and saved data retain their original values. Coverage counts refer to explicit source messages, not a promise to translate every possible external error.

All non-English packs are marked `draft` and shown as translation previews. Automated checks verify formatting fields, coverage of this source catalog, glyph availability and rendering. They cannot certify idiomatic terminology, readability on a physical display or every regional preference. Fluent-speaker review and device reading checks are still required. A catalog passing those checks is not automatically a reviewed translation.

Technical names including Quartermaster, Scout Cap, GPS, Wi-Fi, receiver models and actual keyboard keys are retained where they identify hardware, protocols or controls. Translators should keep instructions consistent with the labels visible in the relevant application. Names in another application's menus may remain in that application's original language.

## Screen examples

These are synthetic review screens from the application, with example observations and accounts. They show the preview layout, not a physical hardware or language-certification result.

![Simplified Chinese Scout Cap status](../screens/languages/zh-Hans-CN-scout.png)

![Arabic radio menu](../screens/languages/ar-radio.png)

![Hindi Recon screen](../screens/languages/hi-recon.png)

![Spanish Stats page on the 240-pixel Waveshare profile](../screens/languages/es-stats-240.png)

## What a language change affects

Language selection changes interface messages. It does not change Wi-Fi or Bluetooth scanning, monitor mode, Scout bands or roles, GPS configuration, receiver selection, radio timing or transmit settings. Existing scan settings keep their values. It does not translate SSIDs, device names, filenames, coordinates, timestamps, API keys or saved records. WiGLE, WDGWars and Wardrift files retain their original formats.

Missing individual translations use the original English message. A missing or invalid pack is rejected; an unsuccessful selection keeps the previous language. A saved language that cannot be rendered at startup falls back to English for that launch. The other saved settings remain intact.

## Fonts and text direction

Arabic and Persian need shaping and bidirectional layout. Hindi and Bengali need script shaping and combining marks. The application uses Pillow's RAQM layout support with bundled Noto-derived fonts. It never reverses a string to simulate right-to-left text, and it does not mirror graphs, physical controls, coordinates or radio data.

Interface fields use the selected text direction. Inserted numeric values and identifiers receive display-only bidi boundaries so addresses and mixed values stay together. These boundaries are not written into recordings. Labels are fitted at combining-character boundaries rather than cutting a character away from its marks.

The regular English fonts remain in use for ordinary Latin text. The script fallback fonts load only when needed and use bounded caches. The bundled Chinese subset covers the interface catalogs, including separate regional forms selected by language. It is not a promise to contain every character in an arbitrary network name. An installed full Noto CJK font can cover additional Han characters; the recorded name is preserved regardless of display coverage. Font sources, licenses and reproducible build instructions are in [the font notes](../../quartermaster/assets/fonts/LANGUAGE-FONTS.md).

The standard Debian `python3-pil` package includes a dependency on RAQM. Custom Python environments must have a Pillow build with RAQM support. The application checks support before enabling a complex-script language. See [Pillow's layout documentation](https://pillow.readthedocs.io/en/stable/reference/ImageFont.html) and [Debian's Pillow package dependencies](https://packages.debian.org/bookworm/python3-pil).

## Maintain a pack

Catalogs live in `quartermaster/assets/languages/`. They are data, not executable plugins. `schema`, `language`, `native_name` and `review_status` describe each pack. `messages` maps exact English source messages to translations. `plurals` holds complete counted phrases with the categories required by that language. Do not assemble translated plurals by adding an English `s`.

Preserve every `%s`, `%d`, `%.1f`, `%%` and brace-format field, including its type and formatting. Keep positional percent fields in their original order. Named brace fields can move as grammar requires. Keep advertised protocol identities, actual key names and hardware names accurate. Source strings with leading or trailing spaces can be fragments composed with a neighboring value; preserve the intended boundary.

Mark application-owned interface text with `ui_message(...)`. Do not apply translation lookup to arbitrary strings from a network, file, serial port or external service. The marker keeps the original English identity for routing and serialization and resolves the selected language when drawn.

From the source checkout:

```sh
python3 tools/language_catalog.py --extract
python3 tools/language_catalog.py
python3 -m pytest tests/test_language.py tests/test_language_rendering.py tests/test_language_recording.py tests/test_advanced_scout_language.py tests/test_advanced_recon_language.py tests/test_advanced_radio_language.py
python3 tools/render_languages.py --out build/language-review --advanced
```

The checker rejects invalid JSON, duplicated keys, unknown pack identities, unsafe formatting fields, oversized packs and mismatched placeholders. It also checks exact catalog coverage. Rebuild the fallback fonts after adding new script characters, then inspect the rendered CardputerZero, 240 × 240 and 128 × 128 screens. Review the meaning of stop, discard, erase, firmware flashing, power and upload instructions especially carefully. A translation should never turn a destructive action into an ambiguous label.

CardputerZero and DIY have the same catalog format. Scout hardware controls remain CardputerZero-only; a language selection does not make those controls available on another platform.
