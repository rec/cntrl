# Make patch names readable

If you have Piano in several lists, knowing which list you’re in can be as useful as seeing the sound name. A **style** chooses how text looks. A **patch view** chooses what it says.

In [show.toml](patches.md), remove the `style` line at the top. Add these tables at the end of the file.

```toml
[style]
font_name = 'Arimo'
foreground_color = 'black'
background_color = 'white'

[patch_views.patch]
fields = ['patch_list.name', 'display_name']
```

Run `cntrl emulate show.toml`. You should see black text on white, with Live on the first line and Piano or Flute on the second. Set `display_name` on a patch to shorten its label without renaming references.

A tag lets you give related sounds the same color. In the instrument table, change the programs line to `programs = ['Piano', {name = 'Flute', tags = 'woodwind'}]`. Add this at the end of the file.

```toml
[tag_styles.woodwind]
foreground_color = '0x804000'
```

[Preview the result](emulator.md) and switch between Piano and Flute. Only Flute should pick up the new text color.

## Compare the bundled fonts

Use the name you want to put on the pedal as the sample text.

```sh
cntrl font-book Grand Piano
cntrl font-book --font-size 24 Grand Piano > large-fonts.html
```

In a terminal, the first command writes `font-book.html` in the current
directory. With redirection, the second writes the HTML to standard output.
Open the file in a browser to compare each sample at actual size and at 4×.
Outline fonts default to 16 px. Tamzen is shown at its native bitmap size.
