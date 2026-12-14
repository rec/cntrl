import sys
from pathlib import Path

import pytest

from cntrl.browser import cli
from cntrl.fonts.catalogue import bundled_sources


@pytest.mark.parametrize('terminal', [True, False])
def test_font_book_writes_html_to_the_selected_destination(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
    terminal: bool,
) -> None:
    monkeypatch.chdir(tmp_path)
    monkeypatch.setattr(sys.stdout, 'isatty', lambda: terminal)
    size_args = [] if terminal else ['--font-size', '24']
    monkeypatch.setattr(
        sys, 'argv', ['cntrl', 'font-book', *size_args, 'Café', '&', '<Piano>']
    )

    cli.main()

    captured = capsys.readouterr()
    path = tmp_path / 'font-book.html'
    if terminal:
        html = path.read_text(encoding='utf-8')
        assert captured.out == 'Wrote font-book.html\n'
    else:
        html = captured.out
        assert not path.exists()
    assert not captured.err
    assert html.startswith('<!doctype html>')
    assert 'Café &amp; &lt;Piano&gt;' in html
    size = 16 if terminal else 24
    for name in bundled_sources():
        assert f'<h2>{name} · {size} px</h2>' in html
    assert '<h2>TamzenBold7x13 · 13 px (native bitmap)</h2>' in html
    assert 'data:image/png;base64,iVBORw0KGgo' in html


def test_font_book_rejects_empty_text_without_writing_a_file(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.chdir(tmp_path)
    monkeypatch.setattr(sys.stdout, 'isatty', lambda: True)
    monkeypatch.setattr(sys, 'argv', ['cntrl', 'font-book', ' '])

    with pytest.raises(SystemExit, match='Enter some text to render'):
        cli.main()

    assert not (tmp_path / 'font-book.html').exists()
