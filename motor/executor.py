"""Executa um plano: roda as peças no FFmpeg, acompanha o progresso e junta tudo.

- Prioridade "abaixo do normal": o Windows dá preferência ao CapCut e ao resto.
- Retomada: peça terminada ganha um arquivo .ok e não é refeita.
- Vídeo e áudio rodam em paralelo (o áudio quase não usa a CPU).
"""
from __future__ import annotations

import ctypes
import os
import subprocess
import threading
import time
from dataclasses import dataclass
from typing import Callable

from .planejador import Peca, Plano, args_juntar, refazer_compondo

_ABAIXO_DO_NORMAL = 0x00004000
_SEM_JANELA = getattr(subprocess, "CREATE_NO_WINDOW", 0)


class ErroRender(RuntimeError):
    pass


class Controle:
    """Pausar / retomar / cancelar um render em andamento (vale para todos os FFmpeg dele)."""

    def __init__(self):
        self.cancelado = threading.Event()
        self.pausado = False
        self._procs: set[subprocess.Popen] = set()
        self._trava = threading.Lock()

    def _entrou(self, p):
        with self._trava:
            self._procs.add(p)
            if self.pausado:
                _suspender(p, True)

    def _saiu(self, p):
        with self._trava:
            self._procs.discard(p)

    def pausar(self):
        with self._trava:
            self.pausado = True
            for p in self._procs:
                _suspender(p, True)

    def retomar(self):
        with self._trava:
            self.pausado = False
            for p in self._procs:
                _suspender(p, False)

    def cancelar(self):
        self.cancelado.set()
        with self._trava:
            for p in self._procs:
                if self.pausado:
                    _suspender(p, False)
                p.kill()


def _suspender(proc: subprocess.Popen, pausar: bool) -> None:
    """Congela/descongela o processo inteiro (NtSuspendProcess / NtResumeProcess)."""
    h = ctypes.windll.kernel32.OpenProcess(0x0800, False, proc.pid)   # PROCESS_SUSPEND_RESUME
    if h:
        try:
            (ctypes.windll.ntdll.NtSuspendProcess if pausar else ctypes.windll.ntdll.NtResumeProcess)(h)
        finally:
            ctypes.windll.kernel32.CloseHandle(h)


class _LimitesBasicos(ctypes.Structure):
    _fields_ = [("PerProcessUserTimeLimit", ctypes.c_int64), ("PerJobUserTimeLimit", ctypes.c_int64),
                ("LimitFlags", ctypes.c_uint32), ("MinimumWorkingSetSize", ctypes.c_size_t),
                ("MaximumWorkingSetSize", ctypes.c_size_t), ("ActiveProcessLimit", ctypes.c_uint32),
                ("Affinity", ctypes.c_size_t), ("PriorityClass", ctypes.c_uint32),
                ("SchedulingClass", ctypes.c_uint32)]


class _LimitesEstendidos(ctypes.Structure):
    _fields_ = [("Basic", _LimitesBasicos), ("IoInfo", ctypes.c_uint64 * 6),
                ("ProcessMemoryLimit", ctypes.c_size_t), ("JobMemoryLimit", ctypes.c_size_t),
                ("PeakProcessMemoryUsed", ctypes.c_size_t), ("PeakJobMemoryUsed", ctypes.c_size_t)]


_job = None


def _amarrar_ao_app(proc: subprocess.Popen) -> None:
    """Se o app fechar de qualquer jeito (até travando), o Windows encerra os FFmpeg dele."""
    global _job
    try:
        k32 = ctypes.windll.kernel32
        if _job is None:
            k32.CreateJobObjectW.restype = ctypes.c_void_p
            h = k32.CreateJobObjectW(None, None)
            info = _LimitesEstendidos()
            info.Basic.LimitFlags = 0x2000          # JOB_OBJECT_LIMIT_KILL_ON_JOB_CLOSE
            k32.SetInformationJobObject(ctypes.c_void_p(h), 9, ctypes.byref(info), ctypes.sizeof(info))
            _job = h
        k32.AssignProcessToJobObject(ctypes.c_void_p(_job), ctypes.c_void_p(int(proc._handle)))
    except (AttributeError, OSError):
        pass


@dataclass
class Progresso:
    quadros_feitos: int = 0
    quadros_total: int = 0
    audio_feito: int = 0
    audio_total: int = 0
    etapa: str = ""
    inicio: float = 0.0

    @property
    def fracao(self) -> float:
        v = self.quadros_feitos / self.quadros_total if self.quadros_total else 1
        a = self.audio_feito / self.audio_total if self.audio_total else 1
        return 0.9 * v + 0.07 * a + (0.03 if self.etapa == "pronto" else 0)

    @property
    def restante_s(self) -> float | None:
        dec = time.time() - self.inicio
        f = self.fracao
        return dec * (1 - f) / f if f > 0.02 else None


def _rodar(args: list[str], ao_avancar: Callable[[dict], None] | None = None,
           ctl: Controle | None = None) -> dict:
    if ctl is not None and ctl.cancelado.is_set():
        raise ErroRender("cancelado")
    proc = subprocess.Popen(args, stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True,
                            encoding="utf-8", errors="replace",
                            creationflags=_ABAIXO_DO_NORMAL | _SEM_JANELA)
    _amarrar_ao_app(proc)
    if ctl is not None:
        ctl._entrou(proc)
    erros: list[str] = []
    t = threading.Thread(target=lambda: erros.extend(proc.stderr), daemon=True)
    t.start()
    ultimo: dict = {}
    bloco: dict = {}
    for linha in proc.stdout:
        if "=" in linha:
            k, v = linha.strip().split("=", 1)
            bloco[k] = v
            if k == "progress":
                ultimo = bloco
                bloco = {}
                if ao_avancar:
                    ao_avancar(ultimo)
    proc.wait()
    t.join(timeout=5)
    proc.stdout.close()
    proc.stderr.close()
    if ctl is not None:
        ctl._saiu(proc)
        if ctl.cancelado.is_set():
            raise ErroRender("cancelado")
    if proc.returncode != 0:
        raise ErroRender("FFmpeg falhou:\n" + "".join(erros[-15:]) + "\nComando: " + " ".join(args))
    return ultimo


def _impressao(peca: Peca) -> str:
    """Identifica o comando que gerou a peça: mudou qualquer coisa, a peça é refeita."""
    import hashlib
    return hashlib.sha1("\0".join(peca.args).encode("utf-8")).hexdigest()


def _feito(peca: Peca) -> bool:
    ok = peca.caminho_saida + ".ok"
    if not (os.path.exists(ok) and os.path.exists(peca.caminho_saida)):
        return False
    with open(ok, encoding="utf-8") as f:
        return f.read().strip() == _impressao(peca)


def _marcar(peca: Peca) -> None:
    with open(peca.caminho_saida + ".ok", "w", encoding="utf-8") as f:
        f.write(_impressao(peca))


def renderizar(plano: Plano, saida: str, ao_progresso: Callable[[Progresso], None] | None = None,
               ctl: Controle | None = None,
               ao_peca: Callable[[Peca], None] | None = None) -> Progresso:
    """ao_peca é chamado com cada peça de vídeo pronta (o app tira a prévia dela)."""
    ctl = ctl or Controle()
    prog = Progresso(quadros_total=plano.total_quadros, audio_total=plano.total_amostras,
                     etapa="renderizando", inicio=time.time())
    avisar = (lambda: ao_progresso(prog)) if ao_progresso else (lambda: None)
    erro_audio: list[BaseException] = []

    if plano.pecas_preparo:
        prog.etapa = "preparando reversos"
        avisar()
        for peca in plano.pecas_preparo:
            if not _feito(peca):
                _rodar(peca.args, ctl=ctl)
                _marcar(peca)
        prog.etapa = "renderizando"

    def trabalhar_audio():
        try:
            for peca in plano.pecas_audio:
                if not _feito(peca):
                    _rodar(peca.args, ctl=ctl)
                    _marcar(peca)
                prog.audio_feito += peca.amostras
                avisar()
        except BaseException as e:  # noqa: BLE001
            erro_audio.append(e)

    ta = threading.Thread(target=trabalhar_audio, daemon=True)
    ta.start()

    for peca in plano.pecas_video:
        base = prog.quadros_feitos
        if not _feito(peca):
            def avancou(d, base=base, peca=peca):
                try:
                    prog.quadros_feitos = base + min(int(d.get("frame", 0)), peca.quadros)
                except ValueError:
                    pass
                avisar()
            fim = _rodar(peca.args, avancou, ctl)
            feitos = int(fim.get("frame", 0) or 0)
            if feitos != peca.quadros:
                # a GPU entregou quadros a menos (fim de mídia etc.): refaz compondo
                peca2 = refazer_compondo(plano, peca)
                fim = _rodar(peca2.args, avancou, ctl)
                feitos = int(fim.get("frame", 0) or 0)
                if feitos != peca.quadros:
                    raise ErroRender(f"peça {peca.indice}: {feitos} quadros em vez de {peca.quadros}")
            _marcar(peca)
        prog.quadros_feitos = base + peca.quadros
        avisar()
        if ao_peca:
            ao_peca(peca)

    ta.join()
    if erro_audio:
        raise erro_audio[0]

    prog.etapa = "juntando"
    avisar()
    _rodar(args_juntar(plano, saida, plano.cod), ctl=ctl)
    prog.etapa = "pronto"
    avisar()
    return prog
