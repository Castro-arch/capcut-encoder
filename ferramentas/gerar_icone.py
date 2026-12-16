"""Gera web/icone.ico e web/icone.png a partir de web/icone.svg (o desenho do design).

Renderiza o SVG no Edge sem janela (já vem no Windows) e monta o .ico com o Pillow.
  python ferramentas/gerar_icone.py
"""
import os
import subprocess
import tempfile

from PIL import Image

WEB = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "web")
EDGE = r"C:\Program Files (x86)\Microsoft\Edge\Application\msedge.exe"

with tempfile.TemporaryDirectory() as tmp:
    html = os.path.join(tmp, "icone.html")
    svg = open(os.path.join(WEB, "icone.svg"), encoding="utf-8").read()
    with open(html, "w", encoding="utf-8") as f:
        f.write('<!doctype html><html><body style="margin:0;background:transparent">' + svg + "</body></html>")
    png = os.path.join(tmp, "icone512.png")
    subprocess.run([EDGE, "--headless=new", "--disable-gpu", "--default-background-color=00000000",
                    "--hide-scrollbars", "--window-size=512,512", f"--user-data-dir={os.path.join(tmp, 'perfil')}",
                    f"--screenshot={png}", "file:///" + html.replace("\\", "/")],
                   check=True, capture_output=True, timeout=60)
    grande = Image.open(png).convert("RGBA")

grande.save(os.path.join(WEB, "icone.ico"), sizes=[(16, 16), (20, 20), (24, 24), (32, 32), (40, 40),
                                                   (48, 48), (64, 64), (128, 128), (256, 256)])
grande.resize((128, 128), Image.LANCZOS).save(os.path.join(WEB, "icone.png"))
print("ok")
