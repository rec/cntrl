set windows-shell := ["cmd.exe", "/c"]

# Run the local tests. Use 0 to run Python tests in the main process.
test workers="auto": prepare-fonts
    uv run --locked --no-editable --extra emulator python -m pytest -n {{workers}} --dist loadfile test

# Install the same pinned rasterizer used in CI before starting pytest workers.
prepare-fonts:
    uv run --locked --no-editable --extra emulator python -m cntrl.fonts.provision
