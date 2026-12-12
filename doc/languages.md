# Change the display language

To change the pedal’s menus, press **F** to reach **Language** on the [default layout](pages.md). Browse the installed languages and press **C** to confirm. The green dot marks the active choice. Setup names and your own labels stay as written.

## Add a missing language

Connect the pedal to your computer by USB. In a terminal, run the first command to install French. Run the second to make French the pedal’s preference. Here `fr` is the language code for French.

```sh
cntrl language install fr
cntrl global set language fr
```

Open the menus again and check the labels. If a setup explicitly selects a language, that choice takes priority.

Use `cntrl global clear language` to return to the setup default. This also works on controllers without space for the Language page.
