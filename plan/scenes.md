# Scene performance qualification

- Create and perform the Verse/Chorus example both standalone and in a set.
  Check the top and bottom captions against the physical buttons and check
  the center segments after advancing and going back.
- Configure dedicated forward and back buttons. Advance and go back directly
  on each scene, including scenes with competing bindings. Check that pressing
  a combination triggers its action once without firing a member button's
  click action.
- Override page navigation first in a song, then in one scene. Leave each
  scope and verify its predecessor takes effect. Return to the empty utility
  page and confirm the same scene and song step are still active.
- Exercise every row of the song presentation table. Verify the compiled
  bitmap dimensions against the target segment, and check that upload,
  download, and emulator playback retain the artwork and display name.
- Check the scene and song placement on one-, two-, and three-display targets.
  Test an unnamed song in its own file, a duplicate filename-derived name,
  and an unnamed entry in a multi-song library.

See [Patch bindings](../doc/control-bindings.md#create-a-song-from-scenes).
