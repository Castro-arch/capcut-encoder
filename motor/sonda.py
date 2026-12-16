"""Informações reais das mídias (ffprobe), com cache em memória."""
from __future__ import annotations

import json
import subprocess
from dataclasses import dataclass
from functools import lru_cache

# formatos que o NVDEC da RTX 30 decodifica (4:2:0, 8 ou 10 bits)
_CODECS_GPU = {"h264", "hevc", "av1", "vp9", "vp8", "mpeg2video", "mpeg4"}
_PIXFMT_GPU = {"yuv420p", "yuvj420p", "nv12", "yuv420p10le", "p010le"}


@dataclass(frozen=True)
class InfoMidia:
    codec: str
    pix_fmt: str
    largura: int
    altura: int
    tem_audio: bool
    tem_alfa: bool
    duracao: float

    @property
    def decodifica_na_gpu(self) -> bool:
        return self.codec in _CODECS_GPU and self.pix_fmt in _PIXFMT_GPU


@lru_cache(maxsize=None)
def sondar(caminho: str) -> InfoMidia:
    out = subprocess.run(
        ["ffprobe", "-v", "error", "-show_streams", "-show_format", "-of", "json", caminho],
        capture_output=True, text=True, encoding="utf-8", errors="replace",
        creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0)).stdout
    j = json.loads(out or "{}")
    v = next((s for s in j.get("streams", []) if s.get("codec_type") == "video"
              and not s.get("disposition", {}).get("attached_pic")), {})
    a = any(s.get("codec_type") == "audio" for s in j.get("streams", []))
    w, h = v.get("width", 0), v.get("height", 0)
    rot = 0
    for sd in v.get("side_data_list", []):
        if "rotation" in sd:
            rot = int(sd["rotation"])
    if abs(rot) % 180 == 90:
        w, h = h, w
    pix = v.get("pix_fmt", "")
    return InfoMidia(v.get("codec_name", ""), pix, w, h, a,
                     tem_alfa=pix.startswith(("yuva", "rgba", "argb", "bgra", "abgr", "gbrap", "ya")),
                     duracao=float(j.get("format", {}).get("duration", 0) or 0))


def registrar(caminho: str, info: InfoMidia) -> None:
    """Informa a sonda sobre um arquivo que ainda vai ser gerado (ex.: reverso)."""
    _registrados[caminho] = info


_registrados: dict[str, InfoMidia] = {}
_sondar_real = sondar


def sondar(caminho: str) -> InfoMidia:  # noqa: F811
    return _registrados.get(caminho) or _sondar_real(caminho)
