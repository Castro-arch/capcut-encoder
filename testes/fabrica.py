"""Gera mídias e projetos sintéticos (formato do CapCut) com resposta conhecida."""
from __future__ import annotations

import json
import os
import subprocess
import uuid

import numpy as np

AQUI = os.path.dirname(os.path.abspath(__file__))
PASTA = os.path.join(AQUI, "_sintetico")
W, H, FPS, N_QUADROS = 320, 192, 30, 300
BITS = 10
TAXA = 48000


def _ffmpeg_de_numpy(frames, saida, extra_entrada, extra_saida, w=W, h=H, fps=FPS):
    p = subprocess.Popen(["ffmpeg", "-v", "error", "-y", "-f", "rawvideo", "-pix_fmt", "rgb24",
                          "-s", f"{w}x{h}", "-r", str(fps), "-i", "-"] + extra_entrada + extra_saida + [saida],
                         stdin=subprocess.PIPE)
    for f in frames:
        p.stdin.write(f.tobytes())
    p.stdin.close()
    assert p.wait() == 0, saida


def quadro_contador(n: int) -> np.ndarray:
    """Quadro com o número n em 10 barras verticais (branca = 1)."""
    img = np.zeros((H, W, 3), np.uint8)
    lb = W // BITS
    for b in range(BITS):
        if (n >> b) & 1:
            img[:, b * lb:(b + 1) * lb] = 255
    return img


def ler_contador(gray: np.ndarray) -> int:
    h, w = gray.shape
    lb = w / BITS
    n = 0
    for b in range(BITS):
        x0, x1 = int(b * lb + lb * 0.3), int((b + 1) * lb - lb * 0.3)
        if gray[h // 4: 3 * h // 4, x0:x1].mean() > 128:
            n |= 1 << b
    return n


def sinal_audio() -> np.ndarray:
    rng = np.random.default_rng(7)
    return (rng.uniform(-0.5, 0.5, size=(N_QUADROS * TAXA // FPS, 2)) * 32767).astype(np.int16)


def gerar_midias() -> dict:
    os.makedirs(PASTA, exist_ok=True)
    m = {"contador": os.path.join(PASTA, "contador.mov"), "wav": os.path.join(PASTA, "contador.wav"),
         "quadrado": os.path.join(PASTA, "quadrado.png"), "metades": os.path.join(PASTA, "metades.png")}
    if not os.path.exists(m["contador"]):
        sinal_audio().tofile(m["wav"] + ".raw")
        _ffmpeg_de_numpy((quadro_contador(i) for i in range(N_QUADROS)), m["contador"],
                         ["-f", "s16le", "-ar", str(TAXA), "-ac", "2", "-i", m["wav"] + ".raw"],
                         ["-map", "0:v", "-map", "1:a", "-c:v", "libx264", "-qp", "4", "-pix_fmt", "yuv420p",
                          "-g", "30", "-c:a", "pcm_s16le"])
    if not os.path.exists(m["quadrado"]):
        q = np.full((40, 40, 3), 255, np.uint8)
        _ffmpeg_de_numpy([q], m["quadrado"], [], ["-frames:v", "1"], 40, 40, 1)
        meio = np.zeros((100, 200, 3), np.uint8)
        meio[:, :100] = (255, 0, 0)       # esquerda vermelha
        meio[:, 100:] = (0, 0, 255)       # direita azul
        _ffmpeg_de_numpy([meio], m["metades"], [], ["-frames:v", "1"], 200, 100, 1)
    return m


def us(segundos: float) -> int:
    return int(round(segundos * 1_000_000))


class Projeto:
    """Monta um draft_content.json mínimo no formato do CapCut 9.x."""

    def __init__(self, nome: str, w=W, h=H, fps=FPS):
        self.nome, self.w, self.h, self.fps = nome, w, h, fps
        self.tracks = []
        self.mats = {k: [] for k in ("videos", "audios", "speeds", "canvases", "audio_fades", "common_mask",
                                               "video_effects")}

    def trilha(self, tipo="video", attr=0):
        t = {"id": uuid.uuid4().hex, "type": tipo, "attribute": attr, "flag": 0, "segments": []}
        self.tracks.append(t)
        return t

    def clipe(self, trilha, caminho, origem_ini, origem_dur, destino_ini, destino_dur=None, tipo="video",
              velocidade=1.0, volume=1.0, mw=W, mh=H, escala=1.0, pos=(0.0, 0.0), rotacao=0.0,
              recorte=None, fundo=None, reverso=False, fade=(0, 0), keyframes=None, alfa=1.0,
              mascara=None, desfocar=None):
        mid = uuid.uuid4().hex
        destino_dur = destino_dur if destino_dur is not None else origem_dur / velocidade
        mat = {"id": mid, "type": tipo, "path": caminho, "width": mw, "height": mh, "has_audio": tipo != "photo",
               "duration": us(10)}
        if recorte:
            x0, y0, x1, y1 = recorte
            mat["crop"] = {"upper_left_x": x0, "upper_left_y": y0, "upper_right_x": x1, "upper_right_y": y0,
                           "lower_left_x": x0, "lower_left_y": y1, "lower_right_x": x1, "lower_right_y": y1}
        refs = []
        sp = {"id": uuid.uuid4().hex, "type": "speed", "mode": 0, "speed": velocidade, "curve_speed": None}
        self.mats["speeds"].append(sp)
        refs.append(sp["id"])
        cv = {"id": uuid.uuid4().hex, "type": "canvas_color", "color": "", "blur": 0.0}
        if fundo and fundo[0] == "cor":
            cv["color"] = fundo[1]
        elif fundo:
            cv.update(type="canvas_blur", blur=fundo[1])
        self.mats["canvases"].append(cv)
        refs.append(cv["id"])
        if any(fade):
            af = {"id": uuid.uuid4().hex, "type": "audio_fade", "fade_in_duration": us(fade[0]),
                  "fade_out_duration": us(fade[1])}
            self.mats["audio_fades"].append(af)
            refs.append(af["id"])
        if mascara:
            # mascara = ("mirror", {"height": 0.5, ...}): o resto do config fica no padrão do CapCut
            cfg = {"width": 1.0, "height": 1.0, "centerX": 0.0, "centerY": 0.0, "rotation": 0.0,
                   "feather": 0.0, "expansion": 0.0, "roundCorner": 0.0, "invert": False, "aspectRatio": 1.0}
            cfg.update(mascara[1])
            mk = {"id": uuid.uuid4().hex, "type": "mask", "name": mascara[0], "resource_type": mascara[0],
                  "config": cfg}
            self.mats["common_mask"].append(mk)
            refs.append(mk["id"])
        if desfocar is not None:
            ef = {"id": uuid.uuid4().hex, "type": "video_effect", "effect_id": "7399464929830423813",
                  "name": "Desfocar", "value": 1.0,
                  "adjust_params": [{"name": "effects_adjust_blur", "value": desfocar, "default_value": 0.5}]}
            self.mats["video_effects"].append(ef)
            refs.append(ef["id"])
        (self.mats["audios"] if trilha["type"] == "audio" else self.mats["videos"]).append(mat)
        trilha["segments"].append({
            "id": uuid.uuid4().hex, "material_id": mid,
            "source_timerange": {"start": us(origem_ini), "duration": us(origem_dur)},
            "target_timerange": {"start": us(destino_ini), "duration": us(destino_dur)},
            "speed": velocidade, "volume": volume, "reverse": reverso, "visible": True,
            "clip": {"scale": {"x": escala, "y": escala}, "rotation": rotacao,
                     "transform": {"x": pos[0], "y": pos[1]}, "flip": {"vertical": False, "horizontal": False},
                     "alpha": alfa},
            "uniform_scale": {"on": True, "value": 1.0},
            "extra_material_refs": refs, "common_keyframes": keyframes or []})

    def salvar(self) -> str:
        pasta = os.path.join(PASTA, "projetos", self.nome)
        os.makedirs(pasta, exist_ok=True)
        fim = max((s["target_timerange"]["start"] + s["target_timerange"]["duration"]
                   for t in self.tracks for s in t["segments"]), default=0)
        with open(os.path.join(pasta, "draft_content.json"), "w", encoding="utf-8") as f:
            json.dump({"fps": self.fps, "duration": fim, "canvas_config": {"width": self.w, "height": self.h},
                       "tracks": self.tracks, "materials": self.mats}, f)
        return pasta


def quadros_de(video: str, w=W, h=H) -> np.ndarray:
    raw = subprocess.run(["ffmpeg", "-v", "error", "-i", video, "-f", "rawvideo", "-pix_fmt", "rgb24",
                          "-s", f"{w}x{h}", "-"], capture_output=True).stdout
    return np.frombuffer(raw, np.uint8).reshape(-1, h, w, 3)


def sondar(video: str) -> dict:
    """Largura, altura, fps (arredondado) e número de quadros do vídeo de saída."""
    r = subprocess.run(["ffprobe", "-v", "error", "-select_streams", "v:0", "-count_frames",
                        "-show_entries", "stream=width,height,avg_frame_rate,nb_read_frames",
                        "-of", "json", video], capture_output=True, text=True, check=True)
    s = json.loads(r.stdout)["streams"][0]
    num, den = (int(x) for x in s["avg_frame_rate"].split("/"))
    return {"largura": s["width"], "altura": s["height"], "fps": round(num / den),
            "quadros": int(s["nb_read_frames"])}
