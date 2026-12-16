"""Projetos vigiados: o 'watch folder' do Media Encoder adaptado ao CapCut.

O CapCut salva o projeto sozinho enquanto você edita. Quando uma timeline vigiada muda e
depois fica parada pelo tempo configurado (padrão 2 min), ela entra na fila sozinha. Se já
houver um trabalho dela esperando, ele só passa a usar a versão nova (não duplica).

O que já foi tratado fica guardado ('vistos'), então mudanças feitas com o app fechado
também são renderizadas na próxima vez que ele abrir. Só lê os projetos.
"""
from __future__ import annotations

import logging
import threading
import time
from typing import TYPE_CHECKING

from .trabalhador import assinatura

if TYPE_CHECKING:
    from .servidor import Servico

log = logging.getLogger("encoder")
INTERVALO_S = 10


class Vigia:
    def __init__(self, servico: Servico):
        self.s = servico
        self._mudancas: dict[tuple[str, str], tuple[str, float]] = {}   # (projeto, tl) -> (assinatura, desde)
        self._trava = threading.Lock()
        self._parar = threading.Event()
        self._t: threading.Thread | None = None

    # ---------- ciclo de vida ----------
    def comecar(self) -> None:
        if self._t is None:
            self._t = threading.Thread(target=self._laco, name="vigia", daemon=True)
            self._t.start()

    def encerrar(self) -> None:
        self._parar.set()

    def _laco(self) -> None:
        while not self._parar.wait(INTERVALO_S):
            try:
                self.verificar()
            except Exception:  # noqa: BLE001  (nunca derruba o app)
                log.exception("falha ao vigiar projetos")

    # ---------- comandos ----------
    def vigiar(self, projeto: str, timelines: list[str], preset: str | None) -> None:
        """Começa a vigiar. O estado atual conta como visto: só mudanças daqui em diante renderizam."""
        self.s.biblioteca.pasta(projeto)                         # KeyError se o projeto não existe
        if not timelines:
            timelines = [t.id for t in self.s.biblioteca.timelines(projeto)]
        vistos = {tl: assinatura(self.s.biblioteca.timeline(projeto, tl).arquivo) for tl in timelines}
        with self._trava:
            vig = self.s.fila.config()["vigiados"]
            vig[projeto] = {"timelines": list(timelines),
                            "preset": preset if preset in self.s.presets() else self.s.fila.config()["preset"],
                            "vistos": vistos}
            self.s.fila.salvar_config({"vigiados": vig})
        self.s.eventos.publicar("config", self.s.config())

    def parar(self, projeto: str) -> None:
        with self._trava:
            vig = self.s.fila.config()["vigiados"]
            vig.pop(projeto, None)
            self.s.fila.salvar_config({"vigiados": vig})
            for k in [k for k in self._mudancas if k[0] == projeto]:
                del self._mudancas[k]
        self.s.eventos.publicar("config", self.s.config())

    # ---------- verificação ----------
    def verificar(self, agora: float | None = None) -> list[int]:
        """Uma passada por todas as timelines vigiadas. Devolve os trabalhos criados ou atualizados."""
        agora = time.time() if agora is None else agora
        cfg = self.s.fila.config()
        espera = float(cfg.get("vigiar_espera_s", 120))
        acionados: list[int] = []
        with self._trava:
            vig = cfg["vigiados"]
            mudou_config = False
            for projeto, v in vig.items():
                for tl in v["timelines"]:
                    try:
                        arquivo = self.s.biblioteca.timeline(projeto, tl).arquivo
                    except (KeyError, OSError):
                        continue                                  # projeto ou timeline sumiu
                    ass = assinatura(arquivo)
                    chave = (projeto, tl)
                    if ass == v["vistos"].get(tl) or ass == "sumiu":
                        self._mudancas.pop(chave, None)
                        continue
                    anterior = self._mudancas.get(chave)
                    if not anterior or anterior[0] != ass:
                        self._mudancas[chave] = (ass, agora)      # ainda mexendo: recomeça a contar
                        continue
                    if agora - anterior[1] < espera:
                        continue
                    acionados += self._acionar(projeto, tl, v["preset"])
                    v["vistos"][tl] = ass
                    self._mudancas.pop(chave, None)
                    mudou_config = True
            if mudou_config:
                self.s.fila.salvar_config({"vigiados": vig})
        return acionados

    def _acionar(self, projeto: str, tl: str, preset: str) -> list[int]:
        for t in self.s.fila.todos():
            if t["projeto"] == projeto and t["timeline_id"] == tl and t["estado"] in ("espera", "erro"):
                self.s.atualizar_versao(t["id"])
                if t["estado"] == "erro":
                    self.s.trabalhador.repetir(t["id"])
                log.info("vigia: %s / %s atualizado na fila", projeto, tl)
                return [t["id"]]
        ids = self.s.adicionar(projeto, [tl], None, preset)
        log.info("vigia: %s / %s adicionado à fila", projeto, tl)
        if self.s.fila.config().get("notificar"):
            nome = self.s.biblioteca.timeline(projeto, tl).nome
            self.s.trabalhador.notificar("Projeto vigiado mudou", f"{projeto} - {nome} entrou na fila")
        return ids
