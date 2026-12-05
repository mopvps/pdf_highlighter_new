"""
Smoke test: builds a small synthetic PDF covering bold, italic, a
superscript right after a bold word, an underlined word (drawn line),
a "Figure 1.2" reference split across two spans, and an HTML-entity
character ("é"). Runs build_page_data() and highlight_pdf() with all
toggles on and all toggles off, and checks nothing crashes and the
toggles behave as expected.
"""
import os
import sys
import tempfile

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import fitz
from pdf_processor import build_page_data, highlight_pdf, load_entities


def build_test_pdf(path):
    doc = fitz.open()
    page = doc.new_page(width=400, height=300)

    bold_font = "hebo"     # Helvetica-Bold
    italic_font = "heit"   # Helvetica-Oblique
    normal_font = "helv"

    # 1) bold word followed immediately by a superscript
    bold_x, bold_y = 50, 50
    page.insert_text((bold_x, bold_y), "Bold", fontname=bold_font, fontsize=14)
    bold_w = fitz.Font(bold_font).text_length("Bold", fontsize=14)
    page.insert_text((bold_x + bold_w, bold_y - 5), "1", fontname=normal_font, fontsize=7)

    # 2) italic text
    page.insert_text((50, 90), "Italic text", fontname=italic_font, fontsize=14)

    # 3) underlined word: draw a line right under "Underline"
    ul_x, ul_y = 50, 130
    page.insert_text((ul_x, ul_y), "Underline", fontname=normal_font, fontsize=14)
    ul_w = fitz.Font(normal_font).text_length("Underline", fontsize=14)
    page.draw_line((ul_x, ul_y + 3), (ul_x + ul_w, ul_y + 3), color=(0, 0, 0), width=1)

    # 4) "Figure 1.2" split across two spans (two different fonts back-to-back)
    ref_x, ref_y = 50, 170
    page.insert_text((ref_x, ref_y), "Figure 1.", fontname=normal_font, fontsize=14)
    ref_w = fitz.Font(normal_font).text_length("Figure 1.", fontsize=14)
    page.insert_text((ref_x + ref_w, ref_y), "2", fontname="tiro", fontsize=14)

    # 5) entity character
    page.insert_text((50, 210), "café", fontname=normal_font, fontsize=14)

    doc.save(path)
    doc.close()


def main():
    entity_map = load_entities()
    assert "é" in entity_map, "entities.json should still map 'é' after cleanup"

    tmpdir = tempfile.mkdtemp(prefix="pdf_smoke_")
    src_path = os.path.join(tmpdir, "test.pdf")
    build_test_pdf(src_path)

    doc = fitz.open(src_path)
    font_styles = {
        "Helvetica-Bold": {"bold": True, "italic": False},
        "Helvetica-Oblique": {"bold": False, "italic": True},
        "Helvetica": {"bold": False, "italic": False},
        "Times-Roman": {"bold": False, "italic": False},
    }

    toggles_on = {"entity": True, "underline": True, "sup": True, "sub": True, "reference": True}
    toggles_off = {"entity": False, "underline": False, "sup": False, "sub": False, "reference": False}

    pages = build_page_data(doc, entity_map, toggles_on)
    assert len(pages) == 1
    page_data = pages[0]
    assert any(s["sup"] for s in page_data["spans"]), "expected a superscript span"
    assert any(s["underline"] for s in page_data["spans"]), "expected an underlined span"
    assert page_data["entities"], "expected an entity bbox"
    assert page_data["references"], "expected a reference bbox"
    doc.close()

    out_on = os.path.join(tmpdir, "out_on.pdf")
    out_off = os.path.join(tmpdir, "out_off.pdf")

    stats_on = highlight_pdf(src_path, out_on, font_styles, entity_map, toggles_on)
    stats_off = highlight_pdf(src_path, out_off, font_styles, entity_map, toggles_off)

    print("stats (toggles on): ", stats_on)
    print("stats (toggles off):", stats_off)

    assert stats_on["bold"] >= 1, "bold word should get a bold highlight even next to the superscript"
    assert stats_on["sup"] >= 1
    assert stats_on["underline"] >= 1
    assert stats_on["entity"] >= 1
    assert stats_on["reference"] >= 1

    for key in ("entity", "underline", "sup", "sub", "reference"):
        assert stats_off[key] == 0, f"{key} should be 0 with all toggles off, got {stats_off[key]}"

    # bold must survive even with all other toggles off
    assert stats_off["bold"] >= 1, "bold highlight should not depend on the other toggles"

    print("OK: all smoke checks passed.")


if __name__ == "__main__":
    main()
