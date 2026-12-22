"""Build the sidebar's private color glyphs with uv run --with fonttools python build/tree_font.py."""

import sys
from pathlib import Path
from subprocess import run
from tempfile import TemporaryDirectory

from fontTools.fontBuilder import FontBuilder
from fontTools.pens.ttGlyphPen import TTGlyphPen
from fontTools.ttLib import newTable
from fontTools.ttLib.tables.sbixGlyph import Glyph
from fontTools.ttLib.tables.sbixStrike import Strike

root = Path(__file__).resolve().parent

resources = Path.home() / "Applications/iTerm.app/Contents/Resources"
if not resources.is_dir():
    resources = Path("/Applications/iTerm.app/Contents/Resources")
name = "Statusline Tree"
fb = FontBuilder(1000, isTTF=True)
order = [".notdef", "codex", "claude", "shell"]
fb.setupGlyphOrder(order)
# Keep the previous range readable for tabs titled before an upgrade.
fb.setupCharacterMap({base + i: key for base in (0xF6C40, 0xF6C44) for i, key in enumerate(order[1:])})
fb.setupGlyf({g: TTGlyphPen(None).glyph() for g in order})
fb.setupHorizontalMetrics({g: (1250, 0) for g in order})
fb.setupHorizontalHeader(ascent=900, descent=-300)
fb.setupNameTable(
    dict(
        familyName=name,
        styleName="Regular",
        uniqueFontIdentifier=name + " Regular",
        fullName=name + " Regular",
        psName="StatuslineTree-Regular",
        version="Version 1.1",
    )
)
fb.setupOS2(sTypoAscender=900, sTypoDescender=-300, usWinAscent=900, usWinDescent=300)
fb.setupPost()
sbix = newTable("sbix")
st = Strike(ppem=58, resolution=72)
with TemporaryDirectory() as temp:
    run(["swift", root / "symbols.swift", temp], check=True)
    if "--app-icons" in sys.argv:
        apps = [Path.home() / "Applications", Path("/Applications")]
        chat = [
            a / "ChatGPT.app/Contents/Resources" / f
            for a in apps
            for f in ("chatgptTemplate@2x.png", "chatgptTemplate.png")
        ]
        claude = [a / "Claude.app/Contents/Resources/TrayIconTemplate@3x.png" for a in apps]
        for key, paths, color in [
            ("codex", chat, "#34E781"),
            ("claude", [*claude, resources / "graphic_claude_code.tiff"], "#D97757"),
            ("shell", [resources / "graphic_shell.tiff"], "#C5DB00"),
        ]:
            source = next((f for f in paths if f.is_file()), None)
            if source:
                run(
                    ["swift", root / "codex_badge.swift", source, color, Path(temp) / (key + ".png")],
                    check=True,
                )
    for key in order[1:]:
        icon = Path(temp) / (key + ".png")
        st.glyphs[key] = Glyph(
            glyphName=key,
            originOffsetX=0,
            originOffsetY=-15,
            graphicType="png ",
            imageData=icon.read_bytes(),
        )
sbix.strikes[st.ppem] = st
fb.font["sbix"] = sbix
out = root.parent / "assets" / "StatuslineTree.ttf"
if "--app-icons" in sys.argv:
    out = root.parent / "private" / "StatuslineTree.ttf"
    out.parent.mkdir(exist_ok=True)
fb.save(out)
