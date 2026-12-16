"""Leitor de projetos do CapCut (testado na 9.9). Só lê, nunca escreve.

Tudo o que depende do formato do CapCut fica aqui. O resto do motor usa motor.modelo.
"""
from __future__ import annotations

import json
import os
import re
from dataclasses import dataclass
from fractions import Fraction

from .modelo import Clipe, Mascara, Midia, Timeline, Transformacao, Trilha

PASTA_PADRAO = os.path.join(os.environ.get("LOCALAPPDATA", ""), "CapCut", "User Data",
                            "Projects", "com.lveditor.draft")

# Materiais que o CapCut cria em todo clipe e que não mudam a imagem nem o som
# quando estão no valor padrão. Os demais tipos viram "não suportado" no relatório.
_NEUTROS = {"speeds", "canvases", "placeholder_infos", "sound_channel_mappings",
            "material_colors", "vocal_separations", "material_animations", "beats",
            "time_marks"}       # marcadores não aparecem no vídeo

_NOMES = {
    "material_animations": "animação", "video_effects": "efeito de vídeo", "effects": "efeito",
    "transitions": "transição", "filters": "filtro", "common_mask": "máscara", "masks": "máscara",
    "hsl": "ajuste HSL", "loudnesses": "normalizar volume", "audio_fades": "fade de áudio",
    "smart_crops": "corte inteligente", "texts": "texto", "stickers": "sticker",
    "audio_effects": "efeito de áudio", "chromas": "chroma key", "color_curves": "curvas de cor",
    "primary_color_wheels": "rodas de cor", "log_color_wheels": "rodas de cor (log)",
    "canvas_blur": "fundo desfocado", "canvas_image": "fundo com imagem", "canvas_color": "fundo colorido",
    "realtime_denoises": "redução de ruído", "time_marks": "marcadores",
}


def _fps(valor: float) -> Fraction:
    for ntsc, fr in ((23.976, Fraction(24000, 1001)), (29.97, Fraction(30000, 1001)),
                     (59.94, Fraction(60000, 1001)), (119.88, Fraction(120000, 1001))):
        if abs(valor - ntsc) < 0.01:
            return fr
    return Fraction(valor).limit_denominator(1001)


@dataclass
class InfoTimeline:
    id: str
    nome: str
    arquivo: str


@dataclass
class InfoProjeto:
    nome: str
    pasta: str
    capa: str | None
    modificado: float
    timelines: list[InfoTimeline]


def listar_projetos(pasta: str = PASTA_PADRAO) -> list[InfoProjeto]:
    projetos = []
    for nome in os.listdir(pasta):
        p = os.path.join(pasta, nome)
        if not os.path.isdir(p) or nome.startswith("."):
            continue
        tls = listar_timelines(p)
        if not tls:
            continue
        capa = os.path.join(p, "draft_cover.jpg")
        projetos.append(InfoProjeto(nome, p, capa if os.path.exists(capa) else None,
                                    os.path.getmtime(p), tls))
    projetos.sort(key=lambda x: x.modificado, reverse=True)
    return projetos


def listar_timelines(pasta_projeto: str) -> list[InfoTimeline]:
    idx = os.path.join(pasta_projeto, "Timelines", "project.json")
    if os.path.exists(idx):
        with open(idx, encoding="utf-8") as f:
            p = json.load(f)
        saida = []
        for t in p.get("timelines", []):
            arq = os.path.join(pasta_projeto, "Timelines", t["id"], "draft_content.json")
            if not t.get("is_marked_delete") and os.path.exists(arq):
                saida.append(InfoTimeline(t["id"], t.get("name") or t["id"], arq))
        return saida
    arq = os.path.join(pasta_projeto, "draft_content.json")
    return [InfoTimeline("principal", "Principal", arq)] if os.path.exists(arq) else []


def _resolver_caminho(caminho: str, pasta_projeto: str) -> str:
    # caminhos relativos ao projeto aparecem como ##_draftpath_placeholder_<id>_##
    caminho = re.sub(r"##_draftpath_placeholder_[^#]*_##", pasta_projeto.replace("\\", "/"), caminho)
    return os.path.normpath(caminho) if caminho else caminho


def _neutro(chave: str, m: dict) -> bool:
    """O material está no valor padrão (não altera o resultado)?"""
    if chave == "speeds":
        return not m.get("curve_speed")
    if chave == "canvases":
        return m.get("type") in (None, "canvas_color") and not m.get("color") and not m.get("blur")
    if chave == "vocal_separations":
        return not m.get("choice")
    if chave == "material_animations":
        return not m.get("animations")
    if chave == "sound_channel_mappings":
        return not m.get("audio_channel_mapping")
    if chave == "loudnesses":
        return not m.get("enable")
    if chave == "hsl":
        return not (m.get("hue") or m.get("saturation") or m.get("lightness"))
    if chave == "smart_crops":
        return m.get("crop_ratio") in (None, "", "original") and not m.get("cache_path")
    return chave in _NEUTROS


# keyframes: constantes viram ajuste fixo; os que variam animam a transformação do clipe
_KF_TRANSF = {"KFTypeScaleX": "escala_x", "KFTypeScaleY": "escala_y", "KFTypePositionX": "pos_x",
              "KFTypePositionY": "pos_y", "KFTypeRotation": "rotacao", "KFTypeAlpha": "opacidade"}


# efeitos de vídeo que o motor reproduz, pelo id do CapCut (o nome muda com o idioma)
_EFEITO_DESFOCAR = {"7399464929830423813"}

_TIPOS_MASCARA = {"line": "linha", "mirror": "espelho", "circle": "circulo", "rectangle": "retangulo"}


def _mascara(m: dict) -> Mascara | None:
    """Máscara do CapCut -> Mascara. None para os formatos que o motor ainda não desenha."""
    tipo = _TIPOS_MASCARA.get(m.get("resource_type", ""))
    cfg = m.get("config") or {}
    if tipo is None or cfg.get("expansion") or cfg.get("roundCorner"):
        return None
    return Mascara(tipo, float(cfg.get("centerX", 0.0)), float(cfg.get("centerY", 0.0)),
                   float(cfg.get("width", 1.0)), float(cfg.get("height", 1.0)),
                   float(cfg.get("rotation", 0.0)), float(cfg.get("feather", 0.0)),
                   bool(cfg.get("invert", False)))


def _aplicar_keyframes(s: dict, clipe: Clipe) -> None:
    for k in s.get("common_keyframes", []) or []:
        tipo = k.get("property_type", "")
        valores = [kf.get("values", [None])[0] for kf in k.get("keyframe_list", [])]
        valores = [v for v in valores if v is not None]
        if not valores:
            continue
        if max(valores) - min(valores) > 1e-6:
            if tipo not in _KF_TRANSF:
                clipe.nao_suportado.append(f"animação por keyframes ({tipo.replace('KFType', '')})")
                continue
            pontos = sorted((int(kf.get("time_offset", 0)), kf["values"][0])
                            for kf in k.get("keyframe_list", []) if kf.get("values"))
            clipe.animacao[_KF_TRANSF[tipo]] = pontos
            setattr(clipe.transf, _KF_TRANSF[tipo], pontos[0][1])
            if tipo == "KFTypeScaleX" and s.get("uniform_scale", {}).get("on", True):
                clipe.animacao["escala_y"] = pontos
                clipe.transf.escala_y = pontos[0][1]
            continue
        v = valores[0]
        if tipo in _KF_TRANSF:
            setattr(clipe.transf, _KF_TRANSF[tipo], v)
            if tipo == "KFTypeScaleX" and s.get("uniform_scale", {}).get("on", True):
                clipe.transf.escala_y = v
        elif tipo == "KFTypeSaturation":
            clipe.saturacao = v
        elif tipo == "KFTypeVolume":
            clipe.volume = v
        else:
            clipe.nao_suportado.append(f"ajuste por keyframe ({tipo.replace('KFType', '')})")


def ler_timeline(info_projeto: InfoProjeto | str, info_tl: InfoTimeline) -> Timeline:
    pasta = info_projeto.pasta if isinstance(info_projeto, InfoProjeto) else info_projeto
    nome_proj = info_projeto.nome if isinstance(info_projeto, InfoProjeto) else os.path.basename(pasta)
    with open(info_tl.arquivo, encoding="utf-8") as f:
        j = json.load(f)

    mats = j.get("materials", {})
    por_id: dict[str, tuple[str, dict]] = {}
    for chave, lista in mats.items():
        if isinstance(lista, list):
            for m in lista:
                if isinstance(m, dict) and "id" in m:
                    por_id[m["id"]] = (chave, m)

    midias: dict[str, Midia] = {}

    def midia(mid: str) -> Midia | None:
        if mid in midias:
            return midias[mid]
        if mid not in por_id:
            return None
        chave, m = por_id[mid]
        tipo = "audio" if chave == "audios" else ("foto" if m.get("type") == "photo" else "video")
        md = Midia(mid, _resolver_caminho(m.get("path", ""), pasta), tipo,
                   m.get("width") or 0, m.get("height") or 0,
                   tem_audio=(tipo == "audio" or m.get("has_audio", True)))
        midias[mid] = md
        return md

    canvas = j.get("canvas_config", {})
    tl = Timeline(nome_proj, info_tl.nome, canvas.get("width", 1920), canvas.get("height", 1080),
                  _fps(j.get("fps", 30.0)), j.get("duration", 0), [])

    for t in j.get("tracks", []):
        tipo = t.get("type")
        attr = t.get("attribute", 0) or 0
        if tipo not in ("video", "audio"):
            if t.get("segments"):
                tl.nao_suportado.append(f"trilha de {tipo} ({len(t['segments'])} itens)")
            continue
        trilha = Trilha(tipo, [], muda=bool(attr & 1), oculta=bool(attr & 2))
        for s in t.get("segments", []):
            if s.get("visible") is False:
                continue
            md = midia(s.get("material_id", ""))
            if md is None:
                tl.nao_suportado.append(f"clipe sem mídia ({s.get('material_id')})")
                continue
            src, dst = s["source_timerange"], s["target_timerange"]
            c = s.get("clip") or {}
            tr = Transformacao(
                escala_x=c.get("scale", {}).get("x", 1.0), escala_y=c.get("scale", {}).get("y", 1.0),
                pos_x=c.get("transform", {}).get("x", 0.0), pos_y=c.get("transform", {}).get("y", 0.0),
                rotacao=c.get("rotation", 0.0),
                espelhar_h=c.get("flip", {}).get("horizontal", False),
                espelhar_v=c.get("flip", {}).get("vertical", False),
                opacidade=c.get("alpha", 1.0))
            clipe = Clipe(s["id"], md, src["start"], src["duration"], dst["start"], dst["duration"],
                          velocidade=s.get("speed", 1.0) or 1.0, reverso=bool(s.get("reverse")),
                          volume=s.get("volume", 1.0), transf=tr,
                          mudar_tom=bool(s.get("is_tone_modify")))
            # recorte do material (cada clipe tem sua cópia do material)
            mat = por_id.get(s.get("material_id", ""), ("", {}))[1]
            cr = mat.get("crop") or {}
            if cr:
                x0, y0 = cr.get("upper_left_x", 0.0), cr.get("upper_left_y", 0.0)
                x1, y1 = cr.get("lower_right_x", 1.0), cr.get("lower_right_y", 1.0)
                if (x0, y0, x1, y1) != (0.0, 0.0, 1.0, 1.0) and x1 > x0 and y1 > y0:
                    clipe.recorte = (x0, y0, x1, y1)
            for ref in s.get("extra_material_refs", []):
                if ref not in por_id:
                    continue
                chave, m = por_id[ref]
                if chave == "audio_fades":
                    clipe.fade_in = int(m.get("fade_in_duration", 0) or 0)
                    clipe.fade_out = int(m.get("fade_out_duration", 0) or 0)
                elif chave == "video_effects" and m.get("effect_id") in _EFEITO_DESFOCAR:
                    ajustes = {a.get("name"): a.get("value") for a in m.get("adjust_params") or []}
                    clipe.desfoque = float(ajustes.get("effects_adjust_blur", 0.5) or 0) * float(m.get("value", 1.0))
                elif chave == "common_mask":
                    clipe.mascara = _mascara(m)
                    if clipe.mascara is None:
                        clipe.nao_suportado.append(f"máscara ({m.get('name') or m.get('resource_type')})")
                elif chave == "canvases" and not _neutro(chave, m):
                    if m.get("type") == "canvas_blur" and m.get("blur"):
                        clipe.fundo = ("desfoque", float(m["blur"]))
                    elif m.get("type") == "canvas_color" and m.get("color"):
                        clipe.fundo = ("cor", m["color"])
                    else:
                        clipe.nao_suportado.append(_NOMES.get(m.get("type"), "fundo"))
                elif not _neutro(chave, m):
                    clipe.nao_suportado.append(_NOMES.get(m.get("type"), _NOMES.get(chave, chave)))
            _aplicar_keyframes(s, clipe)
            if clipe.reverso and mat.get("reverse_path") and os.path.exists(mat["reverse_path"]):
                # o CapCut já gerou o arquivo invertido: usa ele (o trecho fica espelhado no tempo)
                dur_mat = mat.get("duration") or 0
                clipe.midia = Midia(md.id + "_rev", _resolver_caminho(mat["reverse_path"], pasta), "video",
                                    md.largura, md.altura, md.tem_audio)
                clipe.origem_inicio = max(0, dur_mat - clipe.origem_inicio - clipe.origem_duracao)
                clipe.reverso = False
            trilha.clipes.append(clipe)
        trilha.clipes.sort(key=lambda c: c.destino_inicio)
        tl.trilhas.append(trilha)
    return tl
