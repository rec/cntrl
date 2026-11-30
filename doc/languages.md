# UI languages

CNTRL supplies 17 languages. The locale tags are `en`, `fr`, `de`, `es`,
`it`, `pt-PT`, `nl`, `pl`, `cs`, `sk`, `hu`, `ro`, `sv`, `da`, `nb`,
`fi`, and `tr`. Translations beyond English and French await native-speaker review.

Open **Language** and use **E** and **B** to browse installed languages by
their native names. Press **C** to apply the highlighted language. A green
dot marks the active language. Language is device-wide and changing it
preserves the setup, playback, and authored labels. The page uses two
displays. One-display targets can change language over USB.

Install and select a language over USB, or return to the default English UI:

```sh
cntrl language install fr --port PORT
cntrl global set language fr --port PORT
cntrl global clear language --port PORT
```

`cntrl global list` shows the saved preference. If a saved language pack is
missing or incompatible at boot, CNTRL uses its English recovery UI and
retains the saved preference. Reinstall the matching pack. Backups retain
installed packs. MC6 Pro updates can replace incompatible installed packs
with matching versions from the firmware export.

For translation work, use
[the English catalogue](../cntrl/localization/messages.toml) and
[locale files](../cntrl/localization/translations/). Keep message IDs and
placeholder names and types intact. Use `cntrl language build` to validate and
regenerate the packs. Test new scripts against the
[language qualification plan](../plan/18n.md).
