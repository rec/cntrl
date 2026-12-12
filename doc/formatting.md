# Make patch names readable

In [show.toml](patches.md), replace the `style` line with these tables. Start with contrasting colors and check the smallest display you will use.

```toml
[style]
font_name = 'Arimo'
foreground_color = 'black'
background_color = 'white'

[patch_views.patch]
fields = ['patch_list.name', 'display_name']
```

The first line shows the list name and the second shows the patch label. Set `display_name` on a patch to shorten its label without renaming references.

To highlight a group of sounds, give the programs a common tag such as `brass` and add a matching style.

```toml
[tag_styles.brass]
foreground_color = '0x804000'
```

[Preview the result](emulator.md) before uploading.
