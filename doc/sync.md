# Bring pedal edits back to your files

Save the changes on the pedal. From the project you uploaded, request a comparison. Substitute your [port and target](setup-sync.md).

```sh
cntrl setup sync show.toml --target target.toml --port COM4
```

Preview leaves both copies unchanged. Open the reported `review.toml`. **Base** is the last agreed version, **Host** is your file and **Pedal** is the saved pedal version. Without a base, review every difference.

Edit only unresolved `choice` fields. Choose `"host"` to keep your file or `"pedal"` to take the pedal edit. Include every affected setup when accepting a shared change. Inspect `pedal-choices.diff` before applying.

Use the actual review path printed by preview.

```sh
cntrl setup sync --apply setup-sync/review-EXAMPLE/review.toml
```

Apply changes local files only. [Copy the result](setup-sync.md) when ready. Keep `setup-sync/` with the project.

If interrupted, preserve later edits separately and run `cntrl setup sync --recover setup-sync/pending.toml` before continuing.
