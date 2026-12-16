"""Roda a fila: um render por vez, em segundo plano, com eventos para a interface."""
from __future__ import annotations

import logging
import os
import queue
import re
import shutil
import subprocess
import threading
import time


from motor import leitor
from motor.executor import Controle, ErroRender, renderizar
from motor.planejador import Codificacao, planejar
from motor.verificador import verificar

from .fila import Fila

log = logging.getLogger("encoder")
_SEM_JANELA = getattr(subprocess, "CREATE_NO_WINDOW", 0)
_OCIOSO = 0x00000040

PRESETS = {
    "h264": {"nome": "H.264 alta qualidade", "codec": "h264_nvenc"},
    "hevc": {"nome": "H.265 (arquivo 2,5x menor)", "codec": "hevc_nvenc"},
}


def assinatura(arquivo: str) -> str:
    try:
        st = os.stat(arquivo)
        return f"{st.st_size}:{int(st.st_mtime)}"
    except OSError:
        return "sumiu"


def resumir_avisos(avisos: list[str]) -> list[dict]:
    """'00:01:02  máscara não aplicado' x3 -> [{'item': 'máscara', 'vezes': 3, 'onde': [...]}]"""
    grupos: dict[str, list[str]] = {}
    for a in avisos:
        m = re.match(r"(\d\d:\d\d:\d\d)\s+(.*?)( não aplicado)?$", a)
        item, onde = (m.group(2), m.group(1)) if m else (a, "")
        grupos.setdefault(item, [])
        if onde:
            grupos[item].append(onde)
    return [{"item": k, "vezes": max(1, len(v)), "onde": v[:20]} for k, v in grupos.items()]


class Eventos:
    """Distribui eventos para cada janela conectada (Server-Sent Events)."""

    def __init__(self):
        self._ouvintes: set[queue.Queue] = set()
        self._trava = threading.Lock()

    def ouvir(self) -> queue.Queue:
        q: queue.Queue = queue.Queue(maxsize=200)
        with self._trava:
            self._ouvintes.add(q)
        return q

    def parar(self, q: queue.Queue) -> None:
        with self._trava:
            self._ouvintes.discard(q)

    def publicar(self, tipo: str, dados) -> None:
        with self._trava:
            for q in list(self._ouvintes):
                try:
                    q.put_nowait((tipo, dados))
                except queue.Full:
                    pass

    @property
    def janelas(self) -> int:
        return len(self._ouvintes)


class Trabalhador:
    def __init__(self, fila: Fila, pasta_dados: str, eventos: Eventos):
        self.fila = fila
        self.eventos = eventos
        self.pasta_trabalho = os.path.join(pasta_dados, "trabalho")
        self.pasta_previas = os.path.join(pasta_dados, "previas")
        os.makedirs(self.pasta_trabalho, exist_ok=True)
        os.makedirs(self.pasta_previas, exist_ok=True)
        self.ativo = False                 # a fila está "rodando" (botão Iniciar)
        self.atual: int | None = None      # id do trabalho renderizando
        self.ctl: Controle | None = None
        self._motivo_parada = ""           # cancelar | sair | remover
        self._acordar = threading.Event()
        self._fim = False
        self.notificar = lambda titulo, texto: None   # a bandeja troca isto
        self.desligamento_agendado = False
        self._fez_algo = False
        self._t = threading.Thread(target=self._laco, name="fila", daemon=True)
        self._t.start()

    # ---------- comandos ----------
    def iniciar(self):
        self.ativo = True
        self._acordar.set()
        self._estado()

    def parar_fila(self):
        """Não começa o próximo (o atual continua). É o 'Parar fila' do Media Encoder."""
        self.ativo = False
        self._estado()

    def pausar(self, tid: int):
        if tid == self.atual and self.ctl and not self.ctl.pausado:
            self.ctl.pausar()
            self.fila.atualizar(tid, estado="pausado", restante_s=None)
            self._mudou(tid)

    def retomar(self, tid: int):
        if tid == self.atual and self.ctl and self.ctl.pausado:
            self.ctl.retomar()
            self.fila.atualizar(tid, estado="renderizando")
            self._mudou(tid)

    def cancelar(self, tid: int):
        if tid == self.atual and self.ctl:
            self._motivo_parada = "cancelar"
            self.ctl.cancelar()
        else:
            t = self.fila.pegar(tid)
            if t and t["estado"] == "espera":
                self.fila.atualizar(tid, estado="cancelado", terminado=time.time(), etapa="")
                self._apagar_pecas(tid)
                self._mudou(tid)

    def repetir(self, tid: int):
        t = self.fila.pegar(tid)
        if t and t["estado"] in ("erro", "cancelado", "pronto"):
            # mesmas configurações -> reaproveita as peças que já estiverem prontas
            self.fila.atualizar(tid, estado="espera", fracao=0, etapa="", mensagem="",
                                restante_s=None, terminado=None,
                                ordem=time.time())   # vai para o fim da fila
            self._mudou(tid)
            self._acordar.set()

    def remover(self, tid: int):
        if tid == self.atual and self.ctl:
            self._motivo_parada = "remover"
            self.ctl.cancelar()
            return
        self.fila.remover(tid)
        self._apagar_pecas(tid)
        self.eventos.publicar("removido", {"id": tid})

    def encerrar(self):
        """Sair do app: interrompe o render atual sem perder as peças prontas."""
        self._fim = True
        if self.ctl and self.atual is not None:
            self._motivo_parada = "sair"
            self.ctl.cancelar()
        self._acordar.set()
        self._t.join(timeout=10)

    def cancelar_desligamento(self):
        subprocess.run(["shutdown", "/a"], creationflags=_SEM_JANELA)
        self.desligamento_agendado = False
        self._estado()

    # ---------- informação ----------
    def pasta_pecas(self, tid: int) -> str:
        return os.path.join(self.pasta_trabalho, str(tid))

    def previa(self, tid: int) -> str | None:
        for p in (os.path.join(self.pasta_pecas(tid), "previa.jpg"),
                  os.path.join(self.pasta_previas, f"{tid}.jpg")):
            if os.path.exists(p):
                return p
        return None

    def estado(self) -> dict:
        return {"ativo": self.ativo, "atual": self.atual,
                "desligamento_agendado": self.desligamento_agendado}

    def _estado(self):
        self.eventos.publicar("fila", self.estado())

    def _mudou(self, tid: int):
        t = self.fila.pegar(tid)
        if t:
            self.eventos.publicar("trabalho", t)

    def _apagar_pecas(self, tid: int):
        shutil.rmtree(self.pasta_pecas(tid), ignore_errors=True)

    def apagar_previa(self, tid: int):
        try:
            os.remove(os.path.join(self.pasta_previas, f"{tid}.jpg"))
        except OSError:
            pass

    # ---------- laço ----------
    def _laco(self):
        while not self._fim:
            self._acordar.wait(timeout=5)
            self._acordar.clear()
            while self.ativo and not self._fim:
                t = self.fila.proximo()
                if not t:
                    self._fila_vazia()
                    break
                self._fez_algo = True
                try:
                    self._renderizar(t)
                except Exception:  # noqa: BLE001  (nunca derruba o laço)
                    log.exception("erro inesperado no trabalho %s", t["id"])
                    self.fila.atualizar(t["id"], estado="erro", mensagem="Erro inesperado (veja app.log)",
                                        terminado=time.time())
                    self._mudou(t["id"])

    def _fila_vazia(self):
        self.ativo = False
        self._estado()
        if self._fez_algo:
            self._fez_algo = False
            cfg = self.fila.config()
            if cfg.get("desligar_ao_terminar"):
                subprocess.run(["shutdown", "/s", "/t", "120", "/c",
                                "CapCut Encoder terminou a fila. O PC desliga em 2 minutos."],
                               creationflags=_SEM_JANELA)
                self.desligamento_agendado = True
                self._estado()
                self.notificar("Fila concluída", "O PC desliga em 2 minutos. Abra o app para cancelar.")

    def _renderizar(self, t: dict):
        tid = t["id"]
        self.atual = tid
        self._motivo_parada = ""
        self.ctl = Controle()
        inicio = time.time()
        self.fila.atualizar(tid, estado="renderizando", etapa="lendo o projeto", iniciado=inicio,
                            mensagem="", fracao=0, restante_s=None)
        self._mudou(tid)
        self._estado()
        temporario = ""
        try:
            info = leitor.InfoTimeline(t["timeline_id"], t["timeline"], t["copia"])
            tl = leitor.ler_timeline(t["pasta_projeto"], info)
            rel = verificar(tl)
            self.fila.atualizar(tid, avisos=rel.avisos, offline=rel.midia_offline,
                                duracao_s=tl.duracao / 1e6, largura=tl.largura, altura=tl.altura,
                                fps=float(tl.fps))
            if tl.duracao <= 0:
                raise ErroRender("A timeline está vazia.")
            if not rel.pode_renderizar:
                raise ErroRender(f"Mídia offline ({len(rel.midia_offline)} arquivo(s)). "
                                 f"Primeiro: {rel.midia_offline[0]}")
            cod = Codificacao(codec=PRESETS.get(t["preset"], PRESETS["h264"])["codec"])
            pasta = self.pasta_pecas(tid)
            self.fila.atualizar(tid, etapa="planejando")
            self._mudou(tid)
            plano = planejar(tl, pasta, cod)

            os.makedirs(os.path.dirname(t["saida"]), exist_ok=True)
            raiz, ext = os.path.splitext(t["saida"])
            temporario = raiz + " (renderizando)" + ext
            ultimo = [0.0, 0.0]

            def progresso(pr):
                agora = time.time()
                if agora - ultimo[0] < 0.5 and pr.etapa not in ("pronto", "juntando"):
                    return
                ultimo[0] = agora
                campos = dict(fracao=round(pr.fracao, 4), etapa=pr.etapa)
                if not (self.ctl and self.ctl.pausado):
                    campos["restante_s"] = pr.restante_s
                self.eventos.publicar("progresso", {"id": tid, **campos})
                if agora - ultimo[1] > 3:        # o banco só a cada 3 s
                    ultimo[1] = agora
                    self.fila.atualizar(tid, **campos)

            def peca_pronta(peca):
                threading.Thread(target=self._tirar_previa, args=(tid, peca.caminho_saida),
                                 daemon=True).start()

            renderizar(plano, temporario, progresso, self.ctl, peca_pronta)
            if os.path.exists(t["saida"]):
                os.replace(temporario, t["saida"])
            else:
                os.rename(temporario, t["saida"])
            gasto = time.time() - inicio
            self.fila.atualizar(tid, estado="pronto", fracao=1, etapa="pronto", restante_s=0,
                                terminado=time.time(), gasto_s=gasto)
            previa = os.path.join(self.pasta_pecas(tid), "previa.jpg")
            if os.path.exists(previa):        # a miniatura do histórico é o vídeo pronto
                os.replace(previa, os.path.join(self.pasta_previas, f"{tid}.jpg"))
            self._apagar_pecas(tid)
            self._mudou(tid)
            if self.fila.config().get("notificar"):
                extra = f" ({len(rel.avisos)} aviso(s))" if rel.avisos else ""
                self.notificar("Vídeo pronto", f"{t['projeto']} - {t['timeline']}{extra}")
        except ErroRender as e:
            motivo = self._motivo_parada
            if temporario and os.path.exists(temporario):
                try:
                    os.remove(temporario)
                except OSError:
                    pass
            if motivo == "sair":
                self.fila.atualizar(tid, estado="espera", etapa="interrompido", restante_s=None)
            elif motivo == "remover":
                self.fila.remover(tid)
                self._apagar_pecas(tid)
                self.eventos.publicar("removido", {"id": tid})
            elif motivo == "cancelar":
                self.fila.atualizar(tid, estado="cancelado", etapa="", restante_s=None,
                                    terminado=time.time())
                self._apagar_pecas(tid)
                self._mudou(tid)
            else:
                msg = str(e)
                log.error("trabalho %s falhou: %s", tid, msg)
                self.fila.atualizar(tid, estado="erro", mensagem=msg[:4000], restante_s=None,
                                    terminado=time.time())
                self._mudou(tid)
                if self.fila.config().get("notificar"):
                    self.notificar("Render com erro", f"{t['projeto']} - {t['timeline']}")
        finally:
            self.atual = None
            self.ctl = None
            self._estado()

    def _tirar_previa(self, tid: int, peca: str):
        destino = os.path.join(self.pasta_pecas(tid), "previa.jpg")
        tmp = destino + ".tmp.jpg"
        try:
            subprocess.run(["ffmpeg", "-v", "error", "-y", "-sseof", "-0.1", "-i", peca,
                            "-frames:v", "1", "-vf", "scale=640:-2", "-q:v", "4", tmp],
                           creationflags=_SEM_JANELA | _OCIOSO, timeout=30,
                           stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
            if os.path.exists(tmp):
                os.replace(tmp, destino)
                self.eventos.publicar("previa", {"id": tid, "v": int(time.time() * 1000)})
        except (OSError, subprocess.SubprocessError):
            pass


