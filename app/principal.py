"""Inicia o CapCut Encoder: serviço em segundo plano + ícone na bandeja + janela.

  pythonw -m app.principal              abre (ou traz a janela, se já estiver rodando)
  pythonw -m app.principal --minimizado só a bandeja (para iniciar com o Windows)
"""
from __future__ import annotations

import argparse
import json
import logging
import os
import subprocess
import sys
import threading
import urllib.request

RAIZ = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, RAIZ)

from app.servidor import PASTA_WEB, Servico, criar_servidor  # noqa: E402

log = logging.getLogger("encoder")


def _achar_edge() -> str | None:
    for base in (os.environ.get("ProgramFiles(x86)"), os.environ.get("ProgramFiles"),
                 os.environ.get("LOCALAPPDATA")):
        if base:
            p = os.path.join(base, "Microsoft", "Edge", "Application", "msedge.exe")
            if os.path.exists(p):
                return p
    return None


def abrir_janela(url: str, pasta_dados: str) -> None:
    """Janela de app (sem abas nem barra de endereço) usando o Edge que já vem no Windows."""
    edge = _achar_edge()
    if not edge:
        os.startfile(url)
        return
    perfil = os.path.join(pasta_dados, "janela")
    subprocess.Popen([edge, f"--app={url}", f"--user-data-dir={perfil}", "--window-size=1320,860",
                      *_FLAGS_LEVES], creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))


# Medido: 15 processos / 504 MB com o padrão do Edge -> 6 processos / 107 MB com estes.
# O maior ganho é tirar a GPU (a interface é simples; a GPU fica toda para o render).
_FLAGS_LEVES = [
    "--no-first-run", "--no-default-browser-check", "--disable-extensions", "--disable-sync",
    "--disable-background-networking", "--disable-component-extensions-with-background-pages",
    "--disable-default-apps", "--no-pings", "--renderer-process-limit=1",
    "--disable-gpu", "--disable-gpu-compositing",
    "--disable-features=msEdgeEntityExtraction,msEntityExtraction,EdgeEntityExtraction,Translate,"
    "msEdgeSidebarV2,msUndersideButton,msShoppingTrigger,msEdgeShoppingUI,AutofillServerCommunication,"
    "OptimizationHints,MediaRouter,SpareRendererForSitePerProcess",
]


def _ja_rodando(arquivo: str) -> str | None:
    try:
        with open(arquivo, encoding="utf-8") as f:
            url = json.load(f)["url"]
        with urllib.request.urlopen(url + "api/ping", timeout=1) as r:
            if json.load(r).get("app") == "capcut-encoder":
                return url
    except Exception:  # noqa: BLE001
        return None
    return None


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--minimizado", action="store_true")
    ap.add_argument("--sem-bandeja", action="store_true")
    ap.add_argument("--pasta-dados", default=os.path.join(RAIZ, "dados"))
    ap.add_argument("--pasta-capcut")
    ap.add_argument("--porta", type=int, default=47821)
    a = ap.parse_args()

    os.makedirs(a.pasta_dados, exist_ok=True)
    logging.basicConfig(filename=os.path.join(a.pasta_dados, "app.log"), level=logging.INFO,
                        format="%(asctime)s %(levelname)s %(message)s", encoding="utf-8")
    instancia = os.path.join(a.pasta_dados, "instancia.json")
    url = _ja_rodando(instancia)
    if url:                       # já está aberto: só mostra a janela
        abrir_janela(url, a.pasta_dados)
        return

    servico = Servico(a.pasta_dados, a.pasta_capcut)
    srv = criar_servidor(servico, a.porta)
    url = f"http://127.0.0.1:{srv.server_address[1]}/"
    with open(instancia, "w", encoding="utf-8") as f:
        json.dump({"url": url, "pid": os.getpid()}, f)
    log.info("iniciado em %s", url)

    servico.abrir_janela = lambda: abrir_janela(url, a.pasta_dados)
    servico.vigia.comecar()
    bandeja = None

    def sair():
        log.info("saindo")
        servico.vigia.encerrar()
        servico.trabalhador.encerrar()
        if bandeja:
            bandeja.fechar()
        threading.Thread(target=srv.shutdown, daemon=True).start()

    if not a.sem_bandeja:
        from app.bandeja import Bandeja
        tr = servico.trabalhador
        bandeja = Bandeja(os.path.join(PASTA_WEB, "icone.ico"), "CapCut Encoder",
                          ao_abrir=servico.abrir_janela,
                          ao_alternar_fila=lambda: tr.parar_fila() if tr.ativo else tr.iniciar(),
                          ao_sair=sair, fila_ativa=lambda: tr.ativo)
        bandeja.iniciar()
        tr.notificar = bandeja.notificar

    if not a.minimizado:
        servico.abrir_janela()
    try:
        srv.serve_forever(poll_interval=1.0)
    finally:
        try:
            os.remove(instancia)
        except OSError:
            pass


if __name__ == "__main__":
    main()
