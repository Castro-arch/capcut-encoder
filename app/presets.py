"""Presets de exportação: os que já vêm no app e os que o usuário cria.

Um preset diz como o vídeo sai (codec, qualidade, resolução, fps, áudio). O motor
renderiza sempre no tamanho da tela da timeline; o preset ajusta essa tela antes do
plano, então posições e escalas do CapCut continuam certas em qualquer resolução.
"""
from __future__ import annotations

import re
import uuid
from fractions import Fraction

from motor.modelo import Timeline
from motor.planejador import Codificacao

CODECS = {"h264": "h264_nvenc", "hevc": "hevc_nvenc"}
QUALIDADES = {"maxima": 16, "alta": 19, "media": 23, "leve": 28}     # CQ do NVENC
RESOLUCOES = ("original", "2160", "1440", "1080", "720")              # lado menor
FPS = ("original", "24", "25", "30", "50", "60")
AUDIO_KBPS = (128, 192, 256, 320)
PADRAO = "h264"

EMBUTIDOS: dict[str, dict] = {
    "h264": {"nome": "H.264 alta qualidade", "codec": "h264", "qualidade": "alta",
             "resolucao": "original", "fps": "original", "audio_kbps": 320},
    "hevc": {"nome": "H.265 (arquivo 2,5x menor)", "codec": "hevc", "qualidade": "alta",
             "resolucao": "original", "fps": "original", "audio_kbps": 320},
    "redes": {"nome": "Redes sociais 1080p 30", "codec": "h264", "qualidade": "alta",
              "resolucao": "1080", "fps": "30", "audio_kbps": 256},
    "revisao": {"nome": "Revisão leve 720p", "codec": "h264", "qualidade": "leve",
                "resolucao": "720", "fps": "original", "audio_kbps": 128},
}


def todos(personalizados: dict | None) -> dict[str, dict]:
    """Embutidos primeiro, depois os do usuário. Cada um com 'embutido' marcado."""
    saida = {k: {**v, "embutido": True} for k, v in EMBUTIDOS.items()}
    for k, v in (personalizados or {}).items():
        if k not in EMBUTIDOS:
            saida[k] = {**v, "embutido": False}
    return saida


def pegar(preset_id: str, personalizados: dict | None) -> dict:
    """O preset pedido; se foi apagado, o padrão (o trabalho nunca fica sem formato)."""
    return todos(personalizados).get(preset_id) or {**EMBUTIDOS[PADRAO], "embutido": True}


def validar(dados: dict) -> dict:
    """Confere um preset vindo da interface. ValueError com a mensagem para o usuário."""
    nome = re.sub(r"\s+", " ", str(dados.get("nome", ""))).strip()
    if not nome:
        raise ValueError("Dê um nome ao preset.")
    if len(nome) > 60:
        raise ValueError("Nome muito longo (máximo 60 letras).")
    p = {"nome": nome,
         "codec": str(dados.get("codec", "h264")),
         "qualidade": str(dados.get("qualidade", "alta")),
         "resolucao": str(dados.get("resolucao", "original")),
         "fps": str(dados.get("fps", "original"))}
    try:
        p["audio_kbps"] = int(dados.get("audio_kbps", 320))
    except (TypeError, ValueError):
        raise ValueError("Taxa de áudio inválida.") from None
    if p["codec"] not in CODECS:
        raise ValueError("Codec inválido.")
    if p["qualidade"] not in QUALIDADES:
        raise ValueError("Qualidade inválida.")
    if p["resolucao"] not in RESOLUCOES:
        raise ValueError("Resolução inválida.")
    if p["fps"] not in FPS:
        raise ValueError("Taxa de quadros inválida.")
    if p["audio_kbps"] not in AUDIO_KBPS:
        raise ValueError("Taxa de áudio inválida.")
    return p


def novo_id() -> str:
    return "p" + uuid.uuid4().hex[:10]


def codificacao(p: dict) -> Codificacao:
    return Codificacao(codec=CODECS[p["codec"]], qualidade=QUALIDADES[p["qualidade"]],
                       audio_kbps=int(p["audio_kbps"]))


def tamanho(largura: int, altura: int, resolucao: str) -> tuple[int, int]:
    """Tamanho final: o lado menor vira a resolução pedida, mantendo a proporção (números pares)."""
    if resolucao == "original" or not largura or not altura:
        return largura, altura
    alvo = int(resolucao)
    k = alvo / min(largura, altura)
    par = lambda x: max(2, int(round(x / 2)) * 2)  # noqa: E731
    return par(largura * k), par(altura * k)


def aplicar_formato(tl: Timeline, p: dict) -> None:
    """Ajusta a tela e a taxa de quadros da timeline ao preset (antes de planejar)."""
    tl.largura, tl.altura = tamanho(tl.largura, tl.altura, p["resolucao"])
    if p["fps"] != "original":
        tl.fps = Fraction(int(p["fps"]))


def resumo(p: dict) -> str:
    """'H.264 · 1080p · 30 fps' para mostrar na interface."""
    partes = ["H.264" if p["codec"] == "h264" else "H.265"]
    if p["resolucao"] != "original":
        partes.append(p["resolucao"] + "p")
    if p["fps"] != "original":
        partes.append(p["fps"] + " fps")
    return " · ".join(partes)
