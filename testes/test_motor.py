"""Testes do motor com projetos sintéticos de resposta conhecida.

  python -m unittest testes.test_motor -v
"""
from __future__ import annotations

import os
import random
import shutil
import threading
import time
import unittest

import numpy as np

from motor import leitor
from motor.executor import Controle, renderizar
from motor.planejador import planejar
from testes import fabrica as fb
from testes.fabrica import FPS, H, TAXA, W, Projeto

SAIDA = os.path.join(fb.PASTA, "saida")


def render(proj: Projeto, ctl=None, ao_progresso=None):
    pasta = proj.salvar()
    info = leitor.listar_timelines(pasta)[0]
    tl = leitor.ler_timeline(pasta, info)
    trabalho = os.path.join(SAIDA, proj.nome + "_pecas")
    shutil.rmtree(trabalho, ignore_errors=True)
    plano = planejar(tl, trabalho)
    saida = os.path.join(SAIDA, proj.nome + ".mp4")
    renderizar(plano, saida, ao_progresso, ctl)
    return saida, plano, tl


def audio_do_plano(plano) -> np.ndarray:
    partes = []
    for p in plano.pecas_audio:
        with open(p.caminho_saida, "rb") as f:
            dados = f.read()
        i = dados.find(b"data")
        partes.append(np.frombuffer(dados[i + 8:], np.float32).reshape(-1, 2))
    return np.concatenate(partes)


def caixa_branca(img: np.ndarray):
    ys, xs = np.where(img.min(axis=2) > 200)
    return xs.min(), xs.max(), ys.min(), ys.max()


class TesteMotor(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        os.makedirs(SAIDA, exist_ok=True)
        cls.m = fb.gerar_midias()
        cls.fonte_audio = fb.sinal_audio().astype(np.float32) / 32768

    def test_cortes_exatos_video_e_audio(self):
        """40 cortes aleatórios, com buracos: cada quadro e cada amostra no lugar certo."""
        rnd = random.Random(1)
        p = Projeto("cortes")
        t = p.trilha()
        esperado_v, esperado_a = [], []
        destino = 0
        for _ in range(40):
            buraco = rnd.choice([0, 0, 0, 3])
            esperado_v += [-1] * buraco
            esperado_a.append(np.zeros((buraco * TAXA // FPS, 2), np.float32))
            destino += buraco
            ini, n = rnd.randrange(0, 280), rnd.randrange(1, 15)
            n = min(n, 300 - ini)
            p.clipe(t, self.m["contador"], ini / FPS, n / FPS, destino / FPS)
            esperado_v += list(range(ini, ini + n))
            esperado_a.append(self.fonte_audio[ini * TAXA // FPS:(ini + n) * TAXA // FPS])
            destino += n
        saida, plano, _ = render(p)
        quadros = fb.quadros_de(saida)
        self.assertEqual(len(quadros), len(esperado_v), "número de quadros")
        lidos = [fb.ler_contador(q.mean(axis=2)) if e >= 0 else int(q.mean() > 20) - 1
                 for q, e in zip(quadros, esperado_v)]
        erros = [(i, e, l) for i, (e, l) in enumerate(zip(esperado_v, lidos)) if e != l]
        self.assertEqual(erros, [], "quadros fora do lugar (posição, esperado, lido)")
        a = audio_do_plano(plano)
        ea = np.concatenate(esperado_a)
        self.assertEqual(len(a), len(ea), "número de amostras")
        self.assertLess(np.abs(a - ea).max(), 1e-6, "áudio diferente do original")

    def test_60fps_e_velocidade(self):
        p = Projeto("velocidade", fps=60)
        t = p.trilha()
        p.clipe(t, self.m["contador"], 2.0, 1.0, 0.0)                       # 30 -> 60 fps
        p.clipe(t, self.m["contador"], 4.0, 2.0, 1.0, velocidade=2.0)       # 2x
        saida, plano, _ = render(p)
        lidos = [fb.ler_contador(q.mean(axis=2)) for q in fb.quadros_de(saida)]
        self.assertEqual(len(lidos), 120)
        for k in range(60):        # 1 s a 60 fps: cada quadro da origem aparece 2x
            self.assertLessEqual(abs(lidos[k] - (60 + k / 2)), 1, f"quadro {k}")
        for k in range(60):        # 2x: avança 1 quadro da origem por quadro de 60 fps
            self.assertLessEqual(abs(lidos[60 + k] - (120 + k)), 1, f"quadro {60 + k}")
        a = audio_do_plano(plano)
        self.assertEqual(len(a), 2 * TAXA)

    def test_reverso(self):
        p = Projeto("reverso")
        t = p.trilha()
        p.clipe(t, self.m["contador"], 2.0, 2.0, 0.0, reverso=True)
        saida, _, _ = render(p)
        lidos = [fb.ler_contador(q.mean(axis=2)) for q in fb.quadros_de(saida)]
        self.assertEqual(lidos, list(range(119, 59, -1)))

    def test_posicao_escala(self):
        p = Projeto("posicao")
        t = p.trilha()
        p.clipe(t, self.m["quadrado"], 0, 1.0, 0, tipo="photo", mw=40, mh=40, escala=0.25, pos=(0.5, 0.5))
        saida, _, _ = render(p)
        x0, x1, y0, y1 = caixa_branca(fb.quadros_de(saida)[15])
        lado = H * 0.25                          # encaixa 40x40 em 320x192 -> 192, x 0,25
        cx, cy = W / 2 + 0.5 * W / 2, H / 2 - 0.5 * H / 2
        self.assertAlmostEqual(x1 - x0 + 1, lado, delta=2)
        self.assertAlmostEqual((x0 + x1) / 2, cx, delta=2)
        self.assertAlmostEqual((y0 + y1) / 2, cy, delta=2, msg="y positivo = para cima")

    def test_camadas_e_opacidade(self):
        p = Projeto("camadas")
        base, topo = p.trilha(), p.trilha()
        p.clipe(base, self.m["contador"], 0, 1.0, 0)
        p.clipe(topo, self.m["quadrado"], 0, 0.5, 0.25, tipo="photo", mw=40, mh=40, escala=0.5, alfa=1.0)
        saida, _, _ = render(p)
        q = fb.quadros_de(saida)
        self.assertEqual(len(q), 30)
        self.assertGreater(q[15][H // 2, W // 2].min(), 200, "quadrado por cima no meio do tempo")
        self.assertEqual(fb.ler_contador(q[0].mean(axis=2)), 0, "antes do quadrado: vídeo de baixo")

    def test_recorte(self):
        p = Projeto("recorte")
        t = p.trilha()
        p.clipe(t, self.m["metades"], 0, 0.5, 0, tipo="photo", mw=200, mh=100, recorte=(0, 0, 0.5, 1))
        saida, _, _ = render(p)
        q = fb.quadros_de(saida)[5]
        r, g, b = q[H // 2, W // 2]
        self.assertGreater(r, 180)
        self.assertLess(b, 60, "só a metade vermelha deve aparecer")
        self.assertLess(q[H // 2, 10].max(), 30, "fora do clipe: preto")

    def test_fundo_cor_e_desfoque(self):
        p = Projeto("fundo")
        t = p.trilha()
        p.clipe(t, self.m["quadrado"], 0, 0.5, 0, tipo="photo", mw=40, mh=40, fundo=("cor", "#FF00FF00"))
        p.clipe(t, self.m["quadrado"], 0, 0.5, 0.5, tipo="photo", mw=40, mh=40, fundo=("desfoque", 0.5))
        saida, _, _ = render(p)
        q = fb.quadros_de(saida)
        r, g, b = q[5][H // 2, 10]
        self.assertTrue(g > 180 and r < 60 and b < 60, f"fundo verde esperado, veio {r, g, b}")
        self.assertGreater(q[20][H // 2, 10].min(), 120, "fundo desfocado do quadrado branco")

    def test_fade_volume_e_trilha_muda(self):
        p = Projeto("audio")
        muda = p.trilha(attr=1)
        p.clipe(muda, self.m["contador"], 0, 2.0, 0)
        a = p.trilha("audio")
        p.clipe(a, self.m["contador"], 0, 2.0, 0, tipo="extract_music", fade=(0.5, 0.5), volume=0.5)
        _, plano, _ = render(p)
        x = audio_do_plano(plano)
        fonte = self.fonte_audio[:2 * TAXA]
        meio = slice(TAXA, TAXA + 4800)
        self.assertAlmostEqual(float(np.std(x[meio]) / np.std(fonte[meio])), 0.5, delta=0.01,
                               msg="volume 0,5 e trilha de vídeo muda")
        ini = slice(int(0.25 * TAXA) - 480, int(0.25 * TAXA) + 480)
        self.assertAlmostEqual(float(np.std(x[ini]) / np.std(fonte[ini])), 0.25, delta=0.03,
                               msg="no meio do fade-in o ganho é metade")
        self.assertLess(float(np.abs(x[-48:]).max()), 0.01, "fim do fade-out em silêncio")

    def test_pausar_retomar(self):
        p = Projeto("pausa")
        t = p.trilha()
        for i in range(8):
            p.clipe(t, self.m["contador"], 0, 9.0, i * 9.0, escala=0.9)   # força composição (mais lenta)
        ctl = Controle()
        prog = {}
        th = threading.Thread(target=lambda: prog.update(r=render(p, ctl, lambda pr: prog.update(f=pr.fracao))))
        th.start()
        while prog.get("f", 0) < 0.1:
            time.sleep(0.05)
        ctl.pausar()
        time.sleep(0.5)
        f1 = prog["f"]
        time.sleep(1.5)
        self.assertEqual(prog["f"], f1, "progresso não anda pausado")
        ctl.retomar()
        th.join(timeout=300)
        self.assertIn("r", prog, "terminou depois de retomar")
        self.assertEqual(len(fb.quadros_de(prog["r"][0])), 8 * 9 * FPS)


    def test_retomar_so_com_mesmas_configuracoes(self):
        from motor.planejador import Codificacao
        p = Projeto("retomada")
        t = p.trilha()
        p.clipe(t, self.m["contador"], 0, 2.0, 0)
        pasta = p.salvar()
        tl = leitor.ler_timeline(pasta, leitor.listar_timelines(pasta)[0])
        trabalho = os.path.join(SAIDA, "retomada_pecas")
        shutil.rmtree(trabalho, ignore_errors=True)
        saida = os.path.join(SAIDA, "retomada.mp4")
        renderizar(planejar(tl, trabalho, Codificacao(preset="p1")), saida)
        peca = os.path.join(trabalho, "v00000.mp4")
        t1 = os.path.getmtime(peca)
        renderizar(planejar(tl, trabalho, Codificacao(preset="p1")), saida)
        self.assertEqual(os.path.getmtime(peca), t1, "mesmas configurações: reaproveita")
        renderizar(planejar(tl, trabalho, Codificacao(preset="p4")), saida)
        self.assertNotEqual(os.path.getmtime(peca), t1, "configuração mudou: refaz")

    def test_cancelar(self):
        from motor.executor import ErroRender
        p = Projeto("cancelar")
        t = p.trilha()
        for i in range(8):
            p.clipe(t, self.m["contador"], 0, 9.0, i * 9.0, escala=0.9)
        ctl = Controle()
        erro = {}
        meus: list = []          # só os FFmpeg deste render (o app pode estar rodando outros)
        entrou = ctl._entrou
        ctl._entrou = lambda proc: (meus.append(proc), entrou(proc))

        def rodar():
            try:
                render(p, ctl)
            except ErroRender as e:
                erro["e"] = str(e)

        th = threading.Thread(target=rodar)
        th.start()
        time.sleep(1.5)
        ctl.cancelar()
        th.join(timeout=30)
        self.assertFalse(th.is_alive(), "parou")
        self.assertEqual(erro.get("e"), "cancelado")
        self.assertTrue(meus)
        self.assertTrue(all(proc.poll() is not None for proc in meus), "nenhum FFmpeg ficou rodando")


if __name__ == "__main__":
    unittest.main(verbosity=2)
