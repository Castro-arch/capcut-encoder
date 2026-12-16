"""Servidor local (só 127.0.0.1): entrega a interface, a API e os eventos ao vivo (SSE)."""
from __future__ import annotations

import json
import logging
import mimetypes
import os
import queue
import re
import secrets
import shutil
import subprocess
import threading
import time
import uuid
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import parse_qs, urlparse

from . import inicializacao, presets
from .biblioteca import Biblioteca
from .fila import CONFIG_INTERNA, ESTADOS_ATIVOS, Fila
from .trabalhador import Eventos, Trabalhador, assinatura, resumir_avisos
from .vigia import Vigia

log = logging.getLogger("encoder")
PASTA_WEB = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "web")
_PROIBIDO_NO_NOME = re.compile(r'[<>:"/\\|?*\x00-\x1f]')


class Servico:
    """Junta fila, trabalhador e biblioteca. Uma instância por app."""

    def __init__(self, pasta_dados: str, pasta_capcut: str | None = None):
        self.pasta_dados = pasta_dados
        self.pasta_copias = os.path.join(pasta_dados, "copias")
        os.makedirs(self.pasta_copias, exist_ok=True)
        self.fila = Fila(os.path.join(pasta_dados, "fila.db"))
        self.eventos = Eventos()
        self.trabalhador = Trabalhador(self.fila, pasta_dados, self.eventos)
        self.biblioteca = Biblioteca(pasta_dados, *( [pasta_capcut] if pasta_capcut else []))
        self.token = secrets.token_hex(16)
        self.abrir_janela = lambda: None      # o principal troca isto
        self.vigia = Vigia(self)
        self.chave_inicializacao = inicializacao.CHAVE   # os testes trocam por uma chave própria

    # ---------- configurações e presets ----------
    def presets(self) -> dict[str, dict]:
        return {k: {**v, "resumo": presets.resumo(v)}
                for k, v in presets.todos(self.fila.config()["presets"]).items()}

    def config(self) -> dict:
        c = self.fila.config()
        c["iniciar_com_windows"] = inicializacao.ativo(self.chave_inicializacao)
        return c

    def salvar_config(self, novas: dict) -> dict:
        if "iniciar_com_windows" in novas:
            inicializacao.definir(bool(novas["iniciar_com_windows"]), self.chave_inicializacao)
        if "preset" in novas and novas["preset"] not in self.presets():
            novas.pop("preset")
        self.fila.salvar_config({k: v for k, v in novas.items() if k not in CONFIG_INTERNA})
        return self.config()

    def salvar_preset(self, dados: dict) -> str:
        """Cria ou altera um preset do usuário. Os embutidos não mudam."""
        p = presets.validar(dados)
        pid = dados.get("id") or presets.novo_id()
        if pid in presets.EMBUTIDOS:
            raise ValueError("Os presets que vêm no app não podem ser alterados. Duplique e edite a cópia.")
        todos = dict(self.fila.config()["presets"])
        if any(v["nome"].lower() == p["nome"].lower() and k != pid
               for k, v in presets.todos(todos).items()):
            raise ValueError("Já existe um preset com esse nome.")
        todos[pid] = p
        self.fila.salvar_config({"presets": todos})
        self.eventos.publicar("presets", self.presets())
        return pid

    def apagar_preset(self, pid: str) -> None:
        """Apaga um preset do usuário; o que estava na fila com ele passa para o padrão."""
        todos = dict(self.fila.config()["presets"])
        if pid not in todos:
            return
        del todos[pid]
        self.fila.salvar_config({"presets": todos})
        if self.fila.config()["preset"] == pid:
            self.fila.salvar_config({"preset": presets.PADRAO})
        for t in self.fila.todos():
            if t["preset"] == pid and t["estado"] in ("espera", "erro"):
                self.fila.atualizar(t["id"], preset=presets.PADRAO)
                self.trabalhador._mudou(t["id"])
        vig = self.fila.config()["vigiados"]
        for v in vig.values():
            if v.get("preset") == pid:
                v["preset"] = presets.PADRAO
        self.fila.salvar_config({"vigiados": vig})
        self.eventos.publicar("presets", self.presets())

    # ---------- fila ----------
    def trabalhos(self) -> list[dict]:
        saida = []
        todos_presets = self.presets()
        for t in self.fila.todos():
            t["desatualizado"] = (t["estado"] in ESTADOS_ATIVOS + ("erro",)
                                  and assinatura(t["draft"]) != t["assinatura"])
            t["resumo_avisos"] = resumir_avisos(t["avisos"])
            t["tem_previa"] = self.trabalhador.previa(t["id"]) is not None
            t["preset_nome"] = todos_presets.get(t["preset"], todos_presets[presets.PADRAO])["nome"]
            saida.append(t)
        return saida

    def adicionar(self, projeto: str, timelines: list[str], pasta_saida: str | None,
                  preset: str | None) -> list[int]:
        cfg = self.fila.config()
        pasta_saida = pasta_saida or cfg["pasta_saida"]
        preset = preset if preset in self.presets() else cfg["preset"]
        pasta_proj = self.biblioteca.pasta(projeto)
        ocupados = {t["saida"].lower() for t in self.fila.todos() if t["estado"] in ESTADOS_ATIVOS}
        ids = []
        for tl_id in timelines:
            info = self.biblioteca.timeline(projeto, tl_id)
            copia = os.path.join(self.pasta_copias, uuid.uuid4().hex + ".json")
            ass = assinatura(info.arquivo)
            shutil.copyfile(info.arquivo, copia)
            nome = projeto if info.nome in ("Principal", info.id) else f"{projeto} - {info.nome}"
            saida = _nome_livre(pasta_saida, _PROIBIDO_NO_NOME.sub("_", nome).strip(" ."), ".mp4", ocupados)
            ocupados.add(saida.lower())
            try:
                det = self.biblioteca.detalhes(projeto, tl_id)
            except Exception:  # noqa: BLE001
                det = {}
            ids.append(self.fila.adicionar(
                projeto=projeto, pasta_projeto=pasta_proj, timeline_id=tl_id, timeline=info.nome,
                draft=info.arquivo, copia=copia, assinatura=ass, saida=saida, preset=preset,
                duracao_s=det.get("duracao_s", 0), largura=det.get("largura", 0),
                altura=det.get("altura", 0), fps=det.get("fps", 0)))
        for i in ids:
            self.trabalhador._mudou(i)
        if cfg.get("iniciar_ao_adicionar"):
            self.trabalhador.iniciar()
        return ids

    def atualizar_versao(self, tid: int) -> None:
        """Tira uma nova cópia do projeto (o usuário continuou editando no CapCut)."""
        t = self.fila.pegar(tid)
        if not t or t["estado"] not in ("espera", "erro", "cancelado"):
            return
        ass = assinatura(t["draft"])
        shutil.copyfile(t["draft"], t["copia"])
        self.fila.atualizar(tid, assinatura=ass, avisos=[], offline=[], mensagem="")
        self.trabalhador._mudou(tid)

    def mudar_saida(self, tid: int, saida: str | None, preset: str | None) -> None:
        t = self.fila.pegar(tid)
        if not t or t["estado"] not in ("espera", "erro", "cancelado"):
            return
        campos = {}
        if saida:
            if not saida.lower().endswith(".mp4"):
                saida += ".mp4"
            campos["saida"] = os.path.normpath(saida)
        if preset in self.presets():
            campos["preset"] = preset
        self.fila.atualizar(tid, **campos)
        self.trabalhador._mudou(tid)

    def mostrar_no_explorer(self, tid: int) -> None:
        t = self.fila.pegar(tid)
        if not t:
            return
        alvo = t["saida"]
        if os.path.exists(alvo):
            subprocess.Popen(["explorer", "/select,", alvo])
        elif os.path.isdir(os.path.dirname(alvo)):
            os.startfile(os.path.dirname(alvo))

    def remover(self, tid: int) -> None:
        t = self.fila.pegar(tid)
        self.trabalhador.remover(tid)
        if t and t["id"] != self.trabalhador.atual:
            _apagar(t["copia"])
            self.trabalhador.apagar_previa(tid)

    def limpar_concluidos(self) -> None:
        for t in self.fila.todos():
            if t["estado"] in ("pronto", "cancelado"):
                _apagar(t["copia"])
                self.trabalhador.apagar_previa(t["id"])
        for tid in self.fila.limpar_concluidos():
            self.eventos.publicar("removido", {"id": tid})


def _apagar(p: str) -> None:
    try:
        os.remove(p)
    except OSError:
        pass


def _nome_livre(pasta: str, base: str, ext: str, ocupados: set[str]) -> str:
    n = 1
    while True:
        nome = base + (f" ({n})" if n > 1 else "") + ext
        p = os.path.join(pasta, nome)
        if not os.path.exists(p) and p.lower() not in ocupados:
            return p
        n += 1


# --------------------------------------------------------------------------- HTTP
class _Handler(BaseHTTPRequestHandler):
    servico: Servico = None          # preenchido em criar_servidor
    porta: int = 0
    protocol_version = "HTTP/1.1"

    def log_message(self, fmt, *args):  # silencioso (leveza)
        pass

    # ----- segurança: só esta máquina, só a nossa janela -----
    def _host_ok(self) -> bool:
        host = (self.headers.get("Host") or "").lower()
        return host in (f"127.0.0.1:{self.porta}", f"localhost:{self.porta}")

    def _token_ok(self, q: dict) -> bool:
        tk = self.headers.get("X-Token") or (q.get("t") or [""])[0]
        return secrets.compare_digest(tk, self.servico.token)

    def _responder(self, codigo: int, corpo: bytes, tipo: str, extra: dict | None = None):
        self.send_response(codigo)
        self.send_header("Content-Type", tipo)
        self.send_header("Content-Length", str(len(corpo)))
        if not (extra and "Cache-Control" in extra):
            self.send_header("Cache-Control", "no-store")
        self.send_header("X-Content-Type-Options", "nosniff")
        for k, v in (extra or {}).items():
            self.send_header(k, v)
        self.end_headers()
        self.wfile.write(corpo)

    def _json(self, dados, codigo: int = 200):
        self._responder(codigo, json.dumps(dados, ensure_ascii=False).encode("utf-8"),
                        "application/json; charset=utf-8")

    def _arquivo(self, caminho: str, tipo: str | None = None, guardar_s: int = 0):
        try:
            with open(caminho, "rb") as f:
                corpo = f.read()
        except OSError:
            return self._json({"erro": "não encontrado"}, 404)
        extra = {"Cache-Control": f"private, max-age={guardar_s}"} if guardar_s else None
        self._responder(200, corpo, tipo or mimetypes.guess_type(caminho)[0] or "application/octet-stream", extra)

    # ----- GET -----
    def do_GET(self):
        if not self._host_ok():
            return self._json({"erro": "host"}, 403)
        u = urlparse(self.path)
        q = parse_qs(u.query)
        rota = u.path
        if rota in ("/", "/index.html"):
            with open(os.path.join(PASTA_WEB, "index.html"), encoding="utf-8") as f:
                html = f.read().replace("{{TOKEN}}", self.servico.token)
            return self._responder(200, html.encode("utf-8"), "text/html; charset=utf-8",
                                   {"Content-Security-Policy":
                                    "default-src 'self'; img-src 'self' data:; style-src 'self'; "
                                    "script-src 'self'; connect-src 'self'"})
        if rota.startswith("/web/"):
            nome = os.path.basename(rota)
            p = os.path.join(PASTA_WEB, nome)
            return self._arquivo(p) if os.path.isfile(p) else self._json({"erro": "não encontrado"}, 404)
        if rota == "/api/ping":
            return self._json({"ok": True, "app": "capcut-encoder"})
        if not self._token_ok(q):
            return self._json({"erro": "token"}, 403)

        s = self.servico
        try:
            if rota == "/api/estado":
                return self._json({"fila": s.trabalhador.estado(), "config": s.config(),
                                   "presets": s.presets(), "trabalhos": s.trabalhos()})
            if rota == "/api/projetos":
                return self._json(s.biblioteca.projetos(forcar="forcar" in q))
            if rota == "/api/detalhes":
                return self._json(s.biblioteca.detalhes(q["p"][0], q["tl"][0]))
            if rota == "/api/relatorio":
                return self._json(s.biblioteca.relatorio(q["p"][0], q["tl"][0]))
            if rota == "/api/capa":
                c = s.biblioteca.capa(q["p"][0])
                return self._arquivo(c, "image/jpeg", 600) if c else self._json({"erro": "sem capa"}, 404)
            if rota == "/api/previa":
                c = s.trabalhador.previa(int(q["id"][0]))
                return self._arquivo(c, "image/jpeg", 3600) if c else self._json({"erro": "sem prévia"}, 404)
            if rota == "/api/sistema":
                return self._json(uso_da_placa())
            if rota == "/api/eventos":
                return self._sse()
        except KeyError:
            return self._json({"erro": "não encontrado"}, 404)
        return self._json({"erro": "rota"}, 404)

    def _sse(self):
        s = self.servico
        q = s.eventos.ouvir()
        self.send_response(200)
        self.send_header("Content-Type", "text/event-stream; charset=utf-8")
        self.send_header("Cache-Control", "no-store")
        self.send_header("Connection", "keep-alive")
        self.end_headers()
        self.close_connection = True
        try:
            while True:
                try:
                    tipo, dados = q.get(timeout=15)
                    msg = f"event: {tipo}\ndata: {json.dumps(dados, ensure_ascii=False)}\n\n"
                except queue.Empty:
                    msg = ": ping\n\n"
                self.wfile.write(msg.encode("utf-8"))
                self.wfile.flush()
        except (OSError, ValueError):
            pass
        finally:
            s.eventos.parar(q)

    # ----- POST -----
    def do_POST(self):
        if not self._host_ok():
            return self._json({"erro": "host"}, 403)
        u = urlparse(self.path)
        if not self._token_ok({}):          # POST só com o cabeçalho (barra outros sites)
            return self._json({"erro": "token"}, 403)
        n = int(self.headers.get("Content-Length") or 0)
        try:
            corpo = json.loads(self.rfile.read(n) or b"{}") if n else {}
        except ValueError:
            return self._json({"erro": "json"}, 400)
        s, tr = self.servico, self.servico.trabalhador
        rota = u.path
        try:
            if rota == "/api/adicionar":
                ids = s.adicionar(corpo["projeto"], corpo["timelines"], corpo.get("pasta_saida"),
                                  corpo.get("preset"))
                return self._json({"ids": ids})
            if rota == "/api/fila/iniciar":
                tr.iniciar()
            elif rota == "/api/fila/parar":
                tr.parar_fila()
            elif rota == "/api/fila/limpar":
                s.limpar_concluidos()
            elif rota == "/api/desligamento/cancelar":
                tr.cancelar_desligamento()
            elif rota == "/api/config":
                return self._json(s.salvar_config(corpo))
            elif rota == "/api/presets/salvar":
                return self._json({"id": s.salvar_preset(corpo), "presets": s.presets()})
            elif m := re.fullmatch(r"/api/presets/(\w+)/apagar", rota):
                s.apagar_preset(m.group(1))
                return self._json({"presets": s.presets()})
            elif rota == "/api/vigiar":
                s.vigia.vigiar(corpo["projeto"], corpo.get("timelines") or [], corpo.get("preset"))
            elif rota == "/api/vigiar/parar":
                s.vigia.parar(corpo["projeto"])
            elif rota == "/api/escolher-pasta":
                return self._json({"pasta": _escolher_pasta(corpo.get("inicial", ""))})
            elif m := re.fullmatch(r"/api/trabalho/(\d+)/(\w+)", rota):
                tid, acao = int(m.group(1)), m.group(2)
                {"pausar": lambda: tr.pausar(tid), "retomar": lambda: tr.retomar(tid),
                 "cancelar": lambda: tr.cancelar(tid), "repetir": lambda: tr.repetir(tid),
                 "remover": lambda: s.remover(tid), "subir": lambda: _mover(s, tid, -1),
                 "descer": lambda: _mover(s, tid, 1), "atualizar": lambda: s.atualizar_versao(tid),
                 "mostrar": lambda: s.mostrar_no_explorer(tid),
                 "editar": lambda: s.mudar_saida(tid, corpo.get("saida"), corpo.get("preset")),
                 "posicao": lambda: (s.fila.mover_para(tid, int(corpo.get("posicao", 0))),
                                     s.eventos.publicar("ordem", {})),
                 }[acao]()
            else:
                return self._json({"erro": "rota"}, 404)
        except KeyError:
            return self._json({"erro": "não encontrado"}, 404)
        except ValueError as e:
            return self._json({"erro": str(e)}, 400)
        return self._json({"ok": True})


_placa: dict = {"quando": 0.0, "dados": {}}


def uso_da_placa() -> dict:
    """Uso da placa de vídeo (nvidia-smi), lido no máximo a cada 2 s."""
    if time.time() - _placa["quando"] < 2:
        return _placa["dados"]
    dados = {}
    try:
        r = subprocess.run(["nvidia-smi", "--query-gpu=name,utilization.gpu,utilization.encoder",
                            "--format=csv,noheader,nounits"], capture_output=True, text=True, timeout=3,
                           creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
        nome, gpu, nvenc = [x.strip() for x in r.stdout.strip().splitlines()[0].split(",")]
        dados = {"nome": nome.replace("NVIDIA GeForce ", ""), "gpu": int(gpu), "codificador": int(nvenc)}
    except Exception:  # noqa: BLE001
        pass
    _placa.update(quando=time.time(), dados=dados)
    return dados


def _mover(s: Servico, tid: int, direcao: int):
    s.fila.mover(tid, direcao)
    s.eventos.publicar("ordem", {})


def _escolher_pasta(inicial: str) -> str | None:
    """Abre o seletor de pastas do Windows (via PowerShell, sem dependências)."""
    script = (
        "Add-Type -AssemblyName System.Windows.Forms;"
        "$d = New-Object System.Windows.Forms.FolderBrowserDialog;"
        "$d.Description = 'Onde salvar os vídeos';"
        f"$d.SelectedPath = '{inicial.replace(chr(39), chr(39) * 2)}';"
        "$f = New-Object System.Windows.Forms.Form; $f.TopMost = $true;"
        "if ($d.ShowDialog($f) -eq 'OK') { [Console]::OutputEncoding = [Text.Encoding]::UTF8; $d.SelectedPath }"
    )
    r = subprocess.run(["powershell", "-NoProfile", "-STA", "-Command", script],
                       capture_output=True, text=True, encoding="utf-8",
                       creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
    p = r.stdout.strip()
    return p or None


def criar_servidor(servico: Servico, porta: int = 47821) -> ThreadingHTTPServer:
    for tentativa in range(20):
        try:
            h = type("Handler", (_Handler,), {"servico": servico, "porta": porta + tentativa})
            srv = ThreadingHTTPServer(("127.0.0.1", porta + tentativa), h)
            srv.daemon_threads = True
            return srv
        except OSError:
            continue
    raise OSError("nenhuma porta livre")
