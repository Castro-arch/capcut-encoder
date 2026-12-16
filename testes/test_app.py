"""Testes do serviço do app (fila, API, segurança) com projetos sintéticos.

  python -W ignore -m unittest testes.test_app -v
"""
from __future__ import annotations

import json
import os
import shutil
import tempfile
import threading
import time
import unittest
import urllib.error
import urllib.request

from app.servidor import Servico, criar_servidor
from testes import fabrica as fb
from testes.fabrica import Projeto


def _projeto(nome: str, segundos: float = 3) -> str:
    m = fb.gerar_midias()
    p = Projeto(nome)
    t = p.trilha()
    p.clipe(t, m["contador"], 0, segundos, 0)
    return p.salvar()


class TestApp(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.tmp = tempfile.mkdtemp(prefix="cce_")
        cls.capcut = os.path.join(cls.tmp, "capcut")
        os.makedirs(cls.capcut)
        for nome, seg in (("curto", 3), ("outro", 3), ("longo", 9)):
            shutil.copytree(_projeto("app_" + nome, seg), os.path.join(cls.capcut, nome))
        cls.serv = Servico(os.path.join(cls.tmp, "dados"), cls.capcut)
        cls.serv.fila.salvar_config({"pasta_saida": os.path.join(cls.tmp, "saida"),
                                     "iniciar_ao_adicionar": False})
        cls.srv = criar_servidor(cls.serv, 48100)
        cls.porta = cls.srv.server_address[1]
        threading.Thread(target=cls.srv.serve_forever, daemon=True).start()

    @classmethod
    def tearDownClass(cls):
        cls.serv.trabalhador.encerrar()
        cls.srv.shutdown()
        cls.srv.server_close()
        cls.serv.fila._db.close()
        shutil.rmtree(cls.tmp, ignore_errors=True)

    # ---------- ajudantes ----------
    def req(self, caminho, corpo=None, token=True, host=None):
        r = urllib.request.Request(f"http://127.0.0.1:{self.porta}{caminho}",
                                   data=None if corpo is None else json.dumps(corpo).encode(),
                                   method="GET" if corpo is None else "POST")
        if token:
            r.add_header("X-Token", self.serv.token)
        if corpo is not None:
            r.add_header("Content-Type", "application/json")
        if host:
            r.add_header("Host", host)
        with urllib.request.urlopen(r, timeout=30) as resp:
            return json.load(resp)

    def esperar(self, tid, estados, limite=60):
        fim = time.time() + limite
        while time.time() < fim:
            t = self.serv.fila.pegar(tid)
            if t and t["estado"] in estados:
                return t
            time.sleep(0.2)
        self.fail(f"trabalho {tid} não chegou a {estados}: {self.serv.fila.pegar(tid)}")

    def limpar(self):
        tr = self.serv.trabalhador
        tr.parar_fila()
        for t in self.serv.fila.todos():
            if t["id"] == tr.atual:
                tr.cancelar(t["id"])
                self.esperar(t["id"], ("cancelado",))
            self.serv.remover(t["id"])

    def setUp(self):
        self.limpar()

    # ---------- segurança ----------
    def test_sem_token_e_host_estranho_sao_recusados(self):
        with self.assertRaises(urllib.error.HTTPError) as e:
            self.req("/api/estado", token=False)
        self.assertEqual(e.exception.code, 403)
        with self.assertRaises(urllib.error.HTTPError) as e:   # site de fora tentando via DNS rebinding
            self.req("/api/estado", host=f"malicioso.com:{self.porta}")
        self.assertEqual(e.exception.code, 403)
        with self.assertRaises(urllib.error.HTTPError) as e:   # pasta fora da pasta do CapCut
            self.req("/api/adicionar", {"projeto": "..\\dados", "timelines": ["principal"]})
        self.assertEqual(e.exception.code, 404)

    # ---------- biblioteca ----------
    def test_biblioteca(self):
        nomes = {p["nome"] for p in self.req("/api/projetos?forcar=1")}
        self.assertEqual(nomes, {"curto", "outro", "longo"})
        d = self.req("/api/detalhes?p=curto&tl=principal")
        self.assertAlmostEqual(d["duracao_s"], 3, places=2)
        r = self.req("/api/relatorio?p=curto&tl=principal")
        self.assertTrue(r["fiel"])

    # ---------- fila ----------
    def test_render_completo_e_historico(self):
        ids = self.req("/api/adicionar", {"projeto": "curto", "timelines": ["principal"]})["ids"]
        self.req("/api/fila/iniciar", {})
        t = self.esperar(ids[0], ("pronto", "erro"))
        self.assertEqual(t["estado"], "pronto", t["mensagem"])
        self.assertTrue(os.path.exists(t["saida"]))
        self.assertFalse(os.path.exists(t["saida"].replace(".mp4", " (renderizando).mp4")))
        self.assertEqual(len(fb.quadros_de(t["saida"])), 3 * fb.FPS)
        self.assertIsNotNone(self.serv.trabalhador.previa(ids[0]), "miniatura do vídeo pronto")
        self.assertFalse(os.path.exists(self.serv.trabalhador.pasta_pecas(ids[0])), "peças apagadas")
        # mesmo projeto de novo: não sobrescreve, ganha (2)
        ids2 = self.req("/api/adicionar", {"projeto": "curto", "timelines": ["principal"]})["ids"]
        self.assertTrue(self.serv.fila.pegar(ids2[0])["saida"].endswith("curto (2).mp4"))

    def test_ordem_e_remover(self):
        a, = self.req("/api/adicionar", {"projeto": "curto", "timelines": ["principal"]})["ids"]
        b, = self.req("/api/adicionar", {"projeto": "outro", "timelines": ["principal"]})["ids"]
        self.assertEqual(self.serv.fila.proximo()["id"], a)
        self.req(f"/api/trabalho/{b}/subir", {})
        self.assertEqual(self.serv.fila.proximo()["id"], b)
        self.req(f"/api/trabalho/{b}/remover", {})
        self.assertIsNone(self.serv.fila.pegar(b))
        self.assertEqual(self.serv.fila.proximo()["id"], a)

    def test_arrastar_para_posicao(self):
        a, b, c = (self.req("/api/adicionar", {"projeto": n, "timelines": ["principal"]})["ids"][0]
                   for n in ("curto", "outro", "longo"))
        self.req(f"/api/trabalho/{c}/posicao", {"posicao": 0})
        ordem = [t["id"] for t in sorted(self.serv.fila.todos(), key=lambda t: t["ordem"])]
        self.assertEqual(ordem, [c, a, b])
        self.req(f"/api/trabalho/{c}/posicao", {"posicao": 2})
        ordem = [t["id"] for t in sorted(self.serv.fila.todos(), key=lambda t: t["ordem"])]
        self.assertEqual(ordem, [a, b, c])

    def test_uso_da_placa(self):
        d = self.req("/api/sistema")
        self.assertIsInstance(d, dict)      # vazio se não houver placa NVIDIA

    def test_projeto_mudou_no_capcut(self):
        tid, = self.req("/api/adicionar", {"projeto": "outro", "timelines": ["principal"]})["ids"]
        t = self.serv.fila.pegar(tid)
        self.assertNotEqual(t["copia"], t["draft"], "renderiza de uma cópia, não do projeto vivo")
        self.assertFalse(self._trabalho(tid)["desatualizado"])
        # o usuário continua editando no CapCut (aqui: o projeto de teste muda)
        with open(t["draft"], encoding="utf-8") as f:
            j = json.load(f)
        j["duration"] += 1
        time.sleep(1.1)
        with open(t["draft"], "w", encoding="utf-8") as f:
            json.dump(j, f)
        self.assertTrue(self._trabalho(tid)["desatualizado"])
        self.req(f"/api/trabalho/{tid}/atualizar", {})
        self.assertFalse(self._trabalho(tid)["desatualizado"])

    def test_pausar_cancelar_e_tentar_de_novo(self):
        tid, = self.req("/api/adicionar", {"projeto": "longo", "timelines": ["principal"]})["ids"]
        self.req("/api/fila/iniciar", {})
        self.esperar(tid, ("renderizando",))
        time.sleep(0.5)
        self.req(f"/api/trabalho/{tid}/pausar", {})
        self.assertEqual(self.serv.fila.pegar(tid)["estado"], "pausado")
        self.req(f"/api/trabalho/{tid}/retomar", {})
        self.req(f"/api/trabalho/{tid}/cancelar", {})
        t = self.esperar(tid, ("cancelado",))
        self.assertFalse(os.path.exists(t["saida"].replace(".mp4", " (renderizando).mp4")))
        self.req(f"/api/trabalho/{tid}/repetir", {})
        self.req("/api/fila/iniciar", {})
        t = self.esperar(tid, ("pronto", "erro"))
        self.assertEqual(t["estado"], "pronto", t["mensagem"])
        self.assertEqual(len(fb.quadros_de(t["saida"])), 9 * fb.FPS)

    def test_midia_offline_vira_erro_claro(self):
        pasta = os.path.join(self.capcut, "offline")
        shutil.copytree(os.path.join(self.capcut, "curto"), pasta)
        arq = os.path.join(pasta, "draft_content.json")
        with open(arq, encoding="utf-8") as f:
            j = json.load(f)
        j["materials"]["videos"][0]["path"] = "Z:/nao/existe.mp4"
        with open(arq, "w", encoding="utf-8") as f:
            json.dump(j, f)
        tid, = self.req("/api/adicionar", {"projeto": "offline", "timelines": ["principal"]})["ids"]
        self.req("/api/fila/iniciar", {})
        t = self.esperar(tid, ("erro", "pronto"))
        self.assertEqual(t["estado"], "erro")
        self.assertIn("offline", t["mensagem"].lower())
        self.assertEqual(t["offline"], [os.path.normpath("Z:/nao/existe.mp4")])
        shutil.rmtree(pasta)

    def _trabalho(self, tid):
        return next(t for t in self.req("/api/estado")["trabalhos"] if t["id"] == tid)


if __name__ == "__main__":
    unittest.main()
