"""Navegador de pastas para o seletor "Salvar em" da própria interface.

Antes o app abria o seletor do Windows por um PowerShell em segundo plano, mas o Windows
não deixa um programa de fundo trazer janelas para a frente: ele abria atrás do app.
Aqui o servidor só lista e cria pastas; a interface desenha o seletor.
"""
from __future__ import annotations

import ctypes
import os
import re
import string
import uuid

_PROIBIDO = re.compile(r'[<>:"/\\|?*\x00-\x1f]')
_RESERVADOS = {"CON", "PRN", "AUX", "NUL", *(f"COM{i}" for i in range(1, 10)), *(f"LPT{i}" for i in range(1, 10))}
LIMITE = 500

# pastas conhecidas do Windows (seguem o redirecionamento do OneDrive)
_CONHECIDAS = [
    ("Vídeos", "18989B1D-99B5-455B-841C-AB7C74E4DDFC"),
    ("Área de trabalho", "B4BFCC3A-DB2C-424C-B029-7FE99A87C641"),
    ("Documentos", "FDD39AD0-238F-46AF-ADB4-6C85480369C7"),
    ("Downloads", "374DE290-123F-4565-9164-39C4925E467B"),
]


class _GUID(ctypes.Structure):
    _fields_ = [("d1", ctypes.c_uint32), ("d2", ctypes.c_uint16), ("d3", ctypes.c_uint16),
                ("d4", ctypes.c_ubyte * 8)]

    @classmethod
    def de(cls, texto: str) -> _GUID:
        u = uuid.UUID(texto)
        return cls(u.fields[0], u.fields[1], u.fields[2], (ctypes.c_ubyte * 8)(*u.bytes[8:]))


def _pasta_conhecida(guid: str) -> str | None:
    p = ctypes.c_wchar_p()
    try:
        if ctypes.windll.shell32.SHGetKnownFolderPath(ctypes.byref(_GUID.de(guid)), 0, None,
                                                      ctypes.byref(p)) != 0:
            return None
        return p.value
    except (AttributeError, OSError):
        return None
    finally:
        if p:
            ctypes.windll.ole32.CoTaskMemFree(p)


def atalhos() -> list[dict]:
    saida = []
    for nome, guid in _CONHECIDAS:
        p = _pasta_conhecida(guid)
        if p and os.path.isdir(p):
            saida.append({"nome": nome, "caminho": p, "tipo": "pasta"})
    try:
        mascara = ctypes.windll.kernel32.GetLogicalDrives()
    except (AttributeError, OSError):
        mascara = 0
    for i, letra in enumerate(string.ascii_uppercase):
        if mascara >> i & 1 and os.path.isdir(f"{letra}:\\"):
            saida.append({"nome": f"Disco {letra}:", "caminho": f"{letra}:\\", "tipo": "disco"})
    return saida


def listar(caminho: str) -> dict:
    """Subpastas de 'caminho'. Se ele não existe (disco desconectado, pasta apagada),
    sobe até a primeira pasta que existe."""
    caminho = os.path.normpath(os.path.expanduser(caminho or "~"))
    while not os.path.isdir(caminho):
        pai = os.path.dirname(caminho)
        if pai == caminho:
            caminho = os.path.expanduser("~")
            break
        caminho = pai
    pastas = []
    try:
        with os.scandir(caminho) as it:
            for e in it:
                nome = e.name
                if nome.startswith((".", "$")) or nome.lower() in ("system volume information",):
                    continue
                try:
                    if not e.is_dir(follow_symlinks=False):
                        continue
                    if e.stat(follow_symlinks=False).st_file_attributes & 0x6:   # oculta ou de sistema
                        continue
                except OSError:
                    continue
                pastas.append(nome)
    except OSError:
        pass
    pastas.sort(key=str.casefold)
    pai = os.path.dirname(caminho)
    return {"caminho": caminho, "pai": pai if pai != caminho else None,
            "pastas": pastas[:LIMITE], "cortado": len(pastas) > LIMITE,
            "gravavel": os.access(caminho, os.W_OK)}


def criar(pai: str, nome: str) -> str:
    """Cria uma subpasta. ValueError com a mensagem para o usuário."""
    nome = nome.strip().rstrip(".")
    if not nome:
        raise ValueError("Dê um nome à pasta.")
    if _PROIBIDO.search(nome) or nome.upper().split(".")[0] in _RESERVADOS:
        raise ValueError('O nome não pode ter \\ / : * ? " < > |')
    if not os.path.isdir(pai):
        raise ValueError("A pasta de cima não existe mais.")
    destino = os.path.join(pai, nome)
    if os.path.exists(destino):
        raise ValueError("Já existe uma pasta com esse nome aqui.")
    try:
        os.mkdir(destino)
    except OSError as e:
        raise ValueError(f"Não consegui criar a pasta ({e.strerror}).") from None
    return destino
