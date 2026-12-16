"""Fila de render guardada em SQLite (sobrevive a fechar o app ou desligar o PC)."""
from __future__ import annotations

import json
import os
import sqlite3
import threading
import time

ESTADOS_ATIVOS = ("espera", "renderizando", "pausado")

_ESQUEMA = """
CREATE TABLE IF NOT EXISTS trabalhos (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    ordem REAL NOT NULL,
    projeto TEXT NOT NULL,          -- nome do projeto
    pasta_projeto TEXT NOT NULL,
    timeline_id TEXT NOT NULL,
    timeline TEXT NOT NULL,         -- nome da timeline
    draft TEXT NOT NULL,            -- draft_content.json original (ao vivo)
    copia TEXT NOT NULL,            -- cópia tirada ao entrar na fila (é o que renderiza)
    assinatura TEXT NOT NULL,       -- tamanho+data do original quando a cópia foi tirada
    saida TEXT NOT NULL,
    preset TEXT NOT NULL,
    estado TEXT NOT NULL,           -- espera renderizando pausado pronto erro cancelado
    fracao REAL DEFAULT 0,
    etapa TEXT DEFAULT '',
    restante_s REAL,
    duracao_s REAL DEFAULT 0,       -- duração do vídeo
    largura INTEGER DEFAULT 0,
    altura INTEGER DEFAULT 0,
    fps REAL DEFAULT 0,
    avisos TEXT DEFAULT '[]',
    offline TEXT DEFAULT '[]',
    mensagem TEXT DEFAULT '',
    criado REAL,
    iniciado REAL,
    terminado REAL,
    gasto_s REAL DEFAULT 0
);
CREATE TABLE IF NOT EXISTS config (chave TEXT PRIMARY KEY, valor TEXT);
"""

CONFIG_PADRAO = {
    "pasta_saida": os.path.join(os.path.expanduser("~"), "Videos", "CapCut Encoder"),
    "preset": "h264",
    "iniciar_ao_adicionar": True,
    "desligar_ao_terminar": False,
    "notificar": True,
    "presets": {},              # presets criados pelo usuário: {id: {...}}
    "vigiados": {},             # {projeto: {"timelines": [ids], "preset": id, "vistos": {id: assinatura}}}
    "vigiar_espera_s": 120,     # quanto tempo o projeto precisa ficar parado para renderizar sozinho
}
# chaves que a interface não grava direto em /api/config (têm rotas próprias, com validação)
CONFIG_INTERNA = ("presets", "vigiados")


class Fila:
    def __init__(self, arquivo: str):
        self._db = sqlite3.connect(arquivo, check_same_thread=False, isolation_level=None)
        self._db.row_factory = sqlite3.Row
        self._trava = threading.RLock()
        with self._trava:
            self._db.executescript(_ESQUEMA)
            # o que estava rodando quando o app fechou volta para a espera (retoma das peças)
            self._db.execute("UPDATE trabalhos SET estado='espera', etapa='interrompido', restante_s=NULL "
                             "WHERE estado IN ('renderizando','pausado')")

    # ---------- configurações ----------
    def config(self) -> dict:
        with self._trava:
            c = dict(CONFIG_PADRAO)
            for r in self._db.execute("SELECT chave, valor FROM config"):
                c[r["chave"]] = json.loads(r["valor"])
            return c

    def salvar_config(self, novas: dict) -> dict:
        with self._trava:
            for k, v in novas.items():
                if k in CONFIG_PADRAO:
                    self._db.execute("INSERT OR REPLACE INTO config VALUES (?,?)", (k, json.dumps(v)))
            return self.config()

    # ---------- trabalhos ----------
    def adicionar(self, **campos) -> int:
        with self._trava:
            ordem = (self._db.execute("SELECT MAX(ordem) FROM trabalhos").fetchone()[0] or 0) + 1
            campos.update(ordem=ordem, estado="espera", criado=time.time())
            for k in ("avisos", "offline"):
                campos[k] = json.dumps(campos.get(k, []), ensure_ascii=False)
            cols = ",".join(campos)
            cur = self._db.execute(f"INSERT INTO trabalhos ({cols}) VALUES ({','.join('?' * len(campos))})",
                                   tuple(campos.values()))
            return cur.lastrowid

    def atualizar(self, tid: int, **campos) -> None:
        if not campos:
            return
        with self._trava:
            for k in ("avisos", "offline"):
                if k in campos:
                    campos[k] = json.dumps(campos[k], ensure_ascii=False)
            sets = ",".join(f"{k}=?" for k in campos)
            self._db.execute(f"UPDATE trabalhos SET {sets} WHERE id=?", (*campos.values(), tid))

    def pegar(self, tid: int) -> dict | None:
        with self._trava:
            r = self._db.execute("SELECT * FROM trabalhos WHERE id=?", (tid,)).fetchone()
            return _dict(r) if r else None

    def todos(self) -> list[dict]:
        with self._trava:
            return [_dict(r) for r in self._db.execute(
                "SELECT * FROM trabalhos ORDER BY (estado NOT IN ('espera','renderizando','pausado')), "
                "CASE WHEN estado IN ('espera','renderizando','pausado') THEN ordem ELSE -terminado END")]

    def proximo(self) -> dict | None:
        with self._trava:
            r = self._db.execute("SELECT * FROM trabalhos WHERE estado='espera' ORDER BY ordem LIMIT 1").fetchone()
            return _dict(r) if r else None

    def mover(self, tid: int, direcao: int) -> None:
        """Troca de lugar com o vizinho na fila (direcao -1 sobe, +1 desce)."""
        with self._trava:
            fila = [r["id"] for r in self._db.execute(
                "SELECT id FROM trabalhos WHERE estado IN ('espera','renderizando','pausado') ORDER BY ordem")]
            if tid not in fila:
                return
            i = fila.index(tid)
            j = i + direcao
            if 0 <= j < len(fila):
                fila[i], fila[j] = fila[j], fila[i]
                for n, x in enumerate(fila):
                    self._db.execute("UPDATE trabalhos SET ordem=? WHERE id=?", (n + 1, x))

    def mover_para(self, tid: int, posicao: int) -> None:
        """Arrastar na fila: posição entre os que ainda vão renderizar (0 = o próximo)."""
        with self._trava:
            fila = [r["id"] for r in self._db.execute(
                "SELECT id FROM trabalhos WHERE estado IN ('espera','erro') ORDER BY ordem")]
            if tid not in fila:
                return
            fila.remove(tid)
            fila.insert(max(0, min(posicao, len(fila))), tid)
            for n, x in enumerate(fila):
                self._db.execute("UPDATE trabalhos SET ordem=? WHERE id=?", (n + 1, x))

    def remover(self, tid: int) -> None:
        with self._trava:
            self._db.execute("DELETE FROM trabalhos WHERE id=?", (tid,))

    def limpar_concluidos(self) -> list[int]:
        with self._trava:
            ids = [r[0] for r in self._db.execute(
                "SELECT id FROM trabalhos WHERE estado IN ('pronto','cancelado')")]
            self._db.execute("DELETE FROM trabalhos WHERE estado IN ('pronto','cancelado')")
            return ids


def _dict(r: sqlite3.Row) -> dict:
    d = dict(r)
    d["avisos"] = json.loads(d["avisos"] or "[]")
    d["offline"] = json.loads(d["offline"] or "[]")
    return d
