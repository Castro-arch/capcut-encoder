"""Iniciar com o Windows: a entrada do usuário em HKCU\\...\\Run (sem precisar de administrador).

O estado verdadeiro é o próprio registro, não a configuração do app: se o usuário tirar a
entrada pelo Gerenciador de Tarefas, o app mostra desligado.
"""
from __future__ import annotations

import os
import sys
import winreg

CHAVE = r"Software\Microsoft\Windows\CurrentVersion\Run"
NOME = "CapcutEncoder"
RAIZ = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
LANCADOR = os.path.join(RAIZ, "CapCut Encoder.pyw")


def _pythonw() -> str:
    """O pythonw.exe ao lado do Python atual (abre sem janela de console)."""
    pasta = os.path.dirname(sys.executable)
    p = os.path.join(pasta, "pythonw.exe")
    return p if os.path.exists(p) else sys.executable


def comando() -> str:
    return f'"{_pythonw()}" "{LANCADOR}" --minimizado'


def ativo(chave: str = CHAVE) -> bool:
    try:
        with winreg.OpenKey(winreg.HKEY_CURRENT_USER, chave) as k:
            valor, _ = winreg.QueryValueEx(k, NOME)
            return bool(valor)
    except OSError:
        return False


def definir(ligar: bool, chave: str = CHAVE) -> None:
    if ligar:
        with winreg.CreateKeyEx(winreg.HKEY_CURRENT_USER, chave, 0, winreg.KEY_SET_VALUE) as k:
            winreg.SetValueEx(k, NOME, 0, winreg.REG_SZ, comando())
        return
    try:
        with winreg.OpenKey(winreg.HKEY_CURRENT_USER, chave, 0, winreg.KEY_SET_VALUE) as k:
            winreg.DeleteValue(k, NOME)
    except FileNotFoundError:
        pass
