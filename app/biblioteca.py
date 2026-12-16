"""Biblioteca: projetos do CapCut, suas timelines, capas e relatório de compatibilidade.

Só lê os projetos. Tudo o que é caro (abrir o JSON da timeline, gerar capa, conferir
mídia) é feito sob demanda e guardado em cache pela data do arquivo.
"""
from __future__ import annotations

import hashlib
import json
import os
import subprocess
import threading
import time

from motor import leitor
from motor.verificador import verificar

from .trabalhador import resumir_avisos

_SEM_JANELA = getattr(subprocess, "CREATE_NO_WINDOW", 0)
_OCIOSO = 0x00000040


class Biblioteca:
    def __init__(self, pasta_dados: str, pasta_capcut: str = leitor.PASTA_PADRAO):
        self.raiz = pasta_capcut
        self.pasta_capas = os.path.join(pasta_dados, "capas")
        os.makedirs(self.pasta_capas, exist_ok=True)
        self._cache_lista: tuple[float, list] = (0.0, [])
        self._cache_tl: dict[str, tuple[str, dict]] = {}
        self._cache_rel: dict[str, tuple[str, dict]] = {}
        self._trava_capa = threading.Lock()
        self._trava = threading.Lock()

    # ---------- caminhos seguros ----------
    def pasta(self, nome_projeto: str) -> str:
        """Só aceita pastas que estão dentro da pasta de projetos do CapCut."""
        p = os.path.normpath(os.path.join(self.raiz, nome_projeto))
        if os.path.dirname(p) != os.path.normpath(self.raiz) or not os.path.isdir(p):
            raise KeyError(nome_projeto)
        return p

    def timelines(self, nome_projeto: str) -> list[leitor.InfoTimeline]:
        return leitor.listar_timelines(self.pasta(nome_projeto))

    def timeline(self, nome_projeto: str, tl_id: str) -> leitor.InfoTimeline:
        for t in leitor.listar_timelines(self.pasta(nome_projeto)):
            if t.id == tl_id:
                return t
        raise KeyError(tl_id)

    # ---------- lista ----------
    def projetos(self, forcar: bool = False) -> list[dict]:
        with self._trava:
            quando, lista = self._cache_lista
            if forcar or time.time() - quando > 3:
                lista = [{
                    "nome": p.nome,
                    "modificado": p.modificado,
                    "timelines": [{"id": t.id, "nome": t.nome} for t in p.timelines],
                } for p in leitor.listar_projetos(self.raiz)]
                self._cache_lista = (time.time(), lista)
            return lista

    def detalhes(self, nome_projeto: str, tl_id: str) -> dict:
        """Duração, tamanho e fps lidos direto do JSON (rápido, sem abrir mídia)."""
        info = self.timeline(nome_projeto, tl_id)
        ass = _assinatura(info.arquivo)
        c = self._cache_tl.get(info.arquivo)
        if c and c[0] == ass:
            return c[1]
        with open(info.arquivo, encoding="utf-8") as f:
            j = json.load(f)
        canvas = j.get("canvas_config", {})
        n_clipes = sum(len(t.get("segments", [])) for t in j.get("tracks", []))
        d = {"duracao_s": (j.get("duration") or 0) / 1e6,
             "largura": canvas.get("width", 0), "altura": canvas.get("height", 0),
             "fps": j.get("fps", 30), "clipes": n_clipes,
             "modificado": os.path.getmtime(info.arquivo)}
        self._cache_tl[info.arquivo] = (ass, d)
        return d

    def relatorio(self, nome_projeto: str, tl_id: str) -> dict:
        """O que o motor reproduz e o que falta. Pode demorar (confere se a mídia existe)."""
        info = self.timeline(nome_projeto, tl_id)
        ass = _assinatura(info.arquivo)
        c = self._cache_rel.get(info.arquivo)
        if c and c[0] == ass:
            return c[1]
        tl = leitor.ler_timeline(self.pasta(nome_projeto), info)
        rel = verificar(tl)
        d = {"vazia": tl.duracao <= 0, "fiel": rel.fiel, "pode_renderizar": rel.pode_renderizar,
             "avisos": resumir_avisos(rel.avisos), "offline": rel.midia_offline[:50],
             "n_offline": len(rel.midia_offline)}
        self._cache_rel[info.arquivo] = (ass, d)
        return d

    # ---------- capa ----------
    def capa(self, nome_projeto: str) -> str | None:
        pasta = self.pasta(nome_projeto)
        propria = os.path.join(pasta, "draft_cover.jpg")
        if os.path.exists(propria):
            return propria
        # sem capa do CapCut: um quadro do primeiro vídeo da timeline principal
        tls = leitor.listar_timelines(pasta)
        if not tls:
            return None
        chave = hashlib.sha1((tls[0].arquivo + _assinatura(tls[0].arquivo)).encode()).hexdigest()[:16]
        destino = os.path.join(self.pasta_capas, chave + ".jpg")
        if os.path.exists(destino):
            return destino
        falhou = destino + ".falhou"
        if os.path.exists(falhou):
            return None
        with self._trava_capa:        # uma capa por vez, em prioridade ociosa
            if os.path.exists(destino):
                return destino
            try:
                tl = leitor.ler_timeline(pasta, tls[0])
                clipe = next((c for t in tl.trilhas if t.tipo == "video" for c in t.clipes
                              if os.path.exists(c.midia.caminho)), None)
                if clipe:
                    inicio = clipe.origem_inicio / 1e6 if clipe.midia.tipo == "video" else 0
                    subprocess.run(["ffmpeg", "-v", "error", "-y", "-ss", f"{inicio + 0.5:.3f}",
                                    "-i", clipe.midia.caminho, "-frames:v", "1",
                                    "-vf", "scale=480:-2", "-q:v", "5", destino],
                                   creationflags=_SEM_JANELA | _OCIOSO, timeout=30,
                                   stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
            except Exception:  # noqa: BLE001
                pass
            if os.path.exists(destino):
                return destino
            open(falhou, "w").close()
            return None


def _assinatura(arquivo: str) -> str:
    try:
        st = os.stat(arquivo)
        return f"{st.st_size}:{st.st_mtime_ns}"
    except OSError:
        return "sumiu"
