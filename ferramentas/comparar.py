"""Compara o nosso render com o export do CapCut (o gabarito).

  python ferramentas/comparar.py nosso.mp4 capcut.mp4

Confere: duração e nº de quadros, semelhança da imagem quadro a quadro (SSIM, em
resolução reduzida), atraso do áudio (correlação) e mostra os piores trechos.
SSIM: 1,00 = idêntico; acima de 0,95 = igual a olho nu; abaixo de 0,85 = algo diferente.
"""
from __future__ import annotations

import json
import re
import subprocess
import sys

import numpy as np


def info(p):
    j = json.loads(subprocess.run(["ffprobe", "-v", "error", "-show_streams", "-show_format", "-of", "json", p],
                                  capture_output=True, text=True).stdout)
    v = next(s for s in j["streams"] if s["codec_type"] == "video")
    num, den = map(int, v["r_frame_rate"].split("/"))
    return float(j["format"]["duration"]), num / den, v["width"], v["height"]


def ssim_por_quadro(a, b, largura=640):
    filtro = (f"[0:v]scale={largura}:-2,format=gray[a];[1:v]scale={largura}:-2,format=gray[b];"
              f"[a][b]ssim=stats_file=-")
    out = subprocess.run(["ffmpeg", "-v", "error", "-i", a, "-i", b, "-filter_complex", filtro,
                          "-f", "null", "-"], capture_output=True, text=True).stdout
    return [float(m) for m in re.findall(r"All:([\d.]+)", out)]


def audio(p, seg=120):
    raw = subprocess.run(["ffmpeg", "-v", "error", "-i", p, "-t", str(seg), "-ac", "1", "-ar", "8000",
                          "-f", "f32le", "-"], capture_output=True).stdout
    return np.frombuffer(raw, dtype=np.float32)


def atraso_audio_ms(a, b):
    x, y = audio(a), audio(b)
    n = min(len(x), len(y))
    if n < 8000:
        return None, None
    x, y = x[:n] - x[:n].mean(), y[:n] - y[:n].mean()
    tam = 1 << (2 * n - 1).bit_length()
    c = np.fft.irfft(np.fft.rfft(x, tam) * np.conj(np.fft.rfft(y, tam)), tam)
    c = np.concatenate((c[-(n - 1):], c[:n]))
    k = int(np.argmax(c)) - (n - 1)
    nivel = 20 * np.log10((np.sqrt(np.mean(x ** 2)) + 1e-9) / (np.sqrt(np.mean(y ** 2)) + 1e-9))
    return k / 8, nivel


def main():
    nosso, ref = sys.argv[1], sys.argv[2]
    dn, fn, wn, hn = info(nosso)
    dr, fr, wr, hr = info(ref)
    print(f"Duração:   nosso {dn:.3f}s  | CapCut {dr:.3f}s  | diferença {abs(dn - dr) * 1000:.0f} ms")
    print(f"Imagem:    nosso {wn}x{hn} @{fn:.3f} | CapCut {wr}x{hr} @{fr:.3f}")
    atraso, nivel = atraso_audio_ms(nosso, ref)
    if atraso is not None:
        print(f"Áudio:     atraso {atraso:+.1f} ms | volume {nivel:+.1f} dB em relação ao CapCut")
    s = ssim_por_quadro(nosso, ref)
    if not s:
        sys.exit("Não consegui calcular o SSIM.")
    s = np.array(s)
    print(f"SSIM:      média {s.mean():.4f} | mínimo {s.min():.4f} | quadros < 0,95: {(s < 0.95).sum()} de {len(s)}")
    piores = np.argsort(s)[:5]
    for i in sorted(piores):
        t = i / fn
        print(f"   pior: {int(t // 60):02d}:{t % 60:06.3f}  SSIM {s[i]:.4f}")


if __name__ == "__main__":
    main()
