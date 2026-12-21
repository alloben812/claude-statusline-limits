"""Build with uv run --no-project --with fonttools python build/section_font.py."""

from pathlib import Path
from subprocess import check_output
from tempfile import TemporaryDirectory

from fontTools.fontBuilder import FontBuilder
from fontTools.pens.ttGlyphPen import TTGlyphPen
from fontTools.ttLib import newTable
from fontTools.ttLib.tables.sbixGlyph import Glyph
from fontTools.ttLib.tables.sbixStrike import Strike

root = Path(__file__).resolve().parent
name = "Statusline Bands"
fb = FontBuilder(1000, isTTF=True)
order = [".notdef"] + [kind + str(i) for i in range(6) for kind in ("wide", "short")]
fb.setupGlyphOrder(order)
fb.setupCharacterMap({0xF6C70 + i: g for i, g in enumerate(order[1:])})
fb.setupGlyf({g: TTGlyphPen(None).glyph() for g in order})
fb.setupHorizontalHeader(ascent=1100, descent=-400)
fb.setupNameTable(
    dict(
        familyName=name,
        styleName="Regular",
        uniqueFontIdentifier=name + " Regular",
        fullName=name + " Regular",
        psName="StatuslineBands-Regular",
        version="Version 1.1",
    )
)
sbix = newTable("sbix")
st = Strike(ppem=64, resolution=72)
metrics = {".notdef": (1000, 0)}
with TemporaryDirectory() as tmp:
    rows = check_output(["swift", root / "sections.swift", tmp], text=True)
    for row in rows.splitlines():
        g, w, offset = row.split()
        metrics[g] = (round((int(w) - int(offset)) * 1000 / 64), 0)
        st.glyphs[g] = Glyph(
            glyphName=g,
            originOffsetX=-int(offset),
            originOffsetY=-31,
            graphicType="png ",
            imageData=(Path(tmp) / (g + ".png")).read_bytes(),
        )
fb.setupHorizontalMetrics(metrics)
fb.setupOS2(sTypoAscender=1100, sTypoDescender=-400, usWinAscent=1100, usWinDescent=400)
fb.setupPost()
fb.font["head"].fontRevision = 1.1
sbix.strikes[st.ppem] = st
fb.font["sbix"] = sbix
fb.save(root.parent / "assets" / "StatuslineBands.ttf")
