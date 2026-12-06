import numpy as np
from PIL import Image, ImageDraw

from growpy.tools.stylized_reference import extract


def test_synthetic_crown(tmp_path):
    im = Image.new("RGB", (400, 400), (230, 230, 230))
    d = ImageDraw.Draw(im)
    d.rectangle([194, 300, 206, 380], fill=(110, 80, 60))  # stick, ground at y=380
    d.polygon([(200, 20), (120, 300), (280, 300)], fill=(40, 120, 50))  # crown y 20..300
    p = tmp_path / "t.png"
    im.save(p)
    r = extract(p)
    assert abs(r["height_px"] - 361) <= 3
    assert abs(r["crown_base_frac"] - 80 / 361) < 0.03
    assert abs(r["trunk_width_frac"] - 13 / 361) < 0.015
    assert max(r["bands"]) > 0.4 and r["bands"][0] == 0 and r["bands"][-1] < 0.06
    assert len(r["palette"]["foliage"]) == 4
