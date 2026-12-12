# Bring pedal edits back to your files

Suppose you changed a channel on the pedal but also added a patch to `show.toml` on your computer. Copying one version over the other could lose an edit. Sync lets you decide which changes belong in your local files.

Connect by USB and save the changes on the pedal. From the project you uploaded, request a comparison. Substitute your [port and target](setup-sync.md).

```sh
cntrl setup sync show.toml --target target.toml --port COM4
```

This first command is a preview. Both copies stay unchanged. Open the reported `review.toml`. **Base** is the last agreed version, **Host** is your file and **Pedal** is the saved pedal version. Without a base, review every difference.

For the channel change, choose `"pedal"`. For the new patch, keep the computer’s version with `"host"`. Edit only unresolved `choice` fields. Include every affected setup when accepting a shared change. Inspect `pedal-choices.diff` before applying.

Use the actual review path printed by preview.

```sh
cntrl setup sync --apply setup-sync/review-EXAMPLE/review.toml
```

Apply updates the files on your computer. Check the combined setup with `cntrl emulate show.toml`. [Copy the result](setup-sync.md) when ready. Keep `setup-sync/` with the project.

If interrupted, preserve later edits separately and run `cntrl setup sync --recover setup-sync/pending.toml` before continuing.
