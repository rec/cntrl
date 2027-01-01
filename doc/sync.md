# Bring pedal edits back to your files

Suppose you changed a channel on the pedal but also added a patch to `show.toml` on your computer. Copying one version over the other could lose an edit. Sync lets you decide which changes belong in your local files.

Connect by USB and save the changes on the pedal. In the project folder,
request a comparison of the whole State.

```sh
cntrl project sync
```

Both copies stay unchanged while you review. Open the reported
`review.toml`. **Base** is the last agreed version, **Host** is your project
and **Pedal** is the saved pedal version. Without a base, review every difference.

For the channel change, choose `"pedal"`. For the new patch, keep the
computer’s version with `"host"`. Edit the unresolved `choice` fields.
An accepted change to a shared instrument applies to all setups.

Use the actual review path printed by preview.

```sh
cntrl project sync --apply PATH
```

Apply saves your choices to the project’s State. Imported setups get new
config files under `setup/recovered/`. Check the result with
`cntrl project preview` and [copy the State](state.md#copy-the-whole-state-to-the-pedal)
when ready.

If applying a review is interrupted and CNTRL reports a pending journal,
preserve any later edits separately. Run `cntrl project sync --recover PENDING`
with the reported journal path before trying again.
