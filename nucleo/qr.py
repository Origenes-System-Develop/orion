"""Gera QR codes em SVG (sem precisar de internet)."""

import io

import qrcode
import qrcode.image.svg
from markupsafe import Markup


def qr_svg(texto: str, tamanho: int = 220) -> Markup:
    q = qrcode.QRCode(border=2, error_correction=qrcode.constants.ERROR_CORRECT_M)
    q.add_data(texto)
    q.make(fit=True)
    img = q.make_image(image_factory=qrcode.image.svg.SvgPathFillImage)
    buf = io.BytesIO()
    img.save(buf)
    svg = buf.getvalue().decode()
    svg = svg[svg.index("<svg"):]  # tira o cabeçalho XML
    svg = svg.replace("<svg ", f'<svg width="{tamanho}" height="{tamanho}" ', 1)
    return Markup(svg)
