"""Linha de comando da Fase 0.

  python cli.py listar
  python cli.py verificar "<projeto>" "<timeline>"
  python cli.py renderizar "<projeto>" "<timeline>" saida.mp4 [--ate SEGUNDOS] [--hevc]
Projeto e timeline aceitam parte do nome.
"""
from __future__ import annotations

import argparse
import os
import sys
import time

from motor import leitor
from motor.executor import renderizar
from motor.planejador import Codificacao, planejar
from motor.verificador import verificar


def achar(projeto: str, timeline: str):
    for p in leitor.listar_projetos():
        if projeto.lower() in p.nome.lower():
            for t in p.timelines:
                if timeline.lower() in t.nome.lower():
                    return p, t
    sys.exit(f"Não achei projeto '{projeto}' com timeline '{timeline}'.")


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("cmd", choices=["listar", "verificar", "renderizar"])
    ap.add_argument("projeto", nargs="?")
    ap.add_argument("timeline", nargs="?")
    ap.add_argument("saida", nargs="?")
    ap.add_argument("--ate", type=float, help="renderiza só os primeiros N segundos")
    ap.add_argument("--hevc", action="store_true")
    a = ap.parse_args()

    if a.cmd == "listar":
        for p in leitor.listar_projetos():
            print(p.nome)
            for t in p.timelines:
                print("   -", t.nome)
        return

    proj, info = achar(a.projeto, a.timeline)
    tl = leitor.ler_timeline(proj, info)
    rel = verificar(tl)
    print(f"{tl.projeto} / {tl.nome}: {tl.largura}x{tl.altura} @ {float(tl.fps):.3f} fps, "
          f"{tl.duracao / 6e7:.1f} min, {sum(len(t.clipes) for t in tl.trilhas)} clipes")
    for x in rel.midia_offline:
        print("  MÍDIA OFFLINE:", x)
    for x in rel.avisos[:30]:
        print("  aviso:", x)
    if len(rel.avisos) > 30:
        print(f"  ... e mais {len(rel.avisos) - 30} avisos")
    if a.cmd == "verificar":
        return
    if not rel.pode_renderizar:
        sys.exit("Mídia offline: não dá para renderizar.")

    if a.ate:
        tl.duracao = min(tl.duracao, int(a.ate * 1_000_000))
    cod = Codificacao(codec="hevc_nvenc" if a.hevc else "h264_nvenc")
    trabalho = os.path.splitext(os.path.abspath(a.saida))[0] + "_pecas"
    t0 = time.time()
    plano = planejar(tl, trabalho, cod)
    rotas = {}
    for pc in plano.pecas_video:
        rotas[pc.rota] = rotas.get(pc.rota, 0) + 1
    print(f"Plano: {len(plano.pecas_video)} peças de vídeo {rotas}, {len(plano.pecas_audio)} de áudio "
          f"({time.time() - t0:.1f}s para planejar)")

    ultimo = [0.0]

    def mostrar(pr):
        if time.time() - ultimo[0] > 2 or pr.etapa == "pronto":
            ultimo[0] = time.time()
            r = pr.restante_s
            print(f"  {pr.fracao * 100:5.1f}%  {pr.etapa}  "
                  f"faltam {'?' if r is None else f'{r / 60:.1f} min'}", flush=True)

    pr = renderizar(plano, os.path.abspath(a.saida), mostrar)
    gasto = time.time() - pr.inicio
    dur = tl.duracao / 1e6
    print(f"Pronto em {gasto / 60:.1f} min para {dur / 60:.1f} min de vídeo "
          f"({dur / gasto:.2f}x tempo real) -> {a.saida}")


if __name__ == "__main__":
    main()
