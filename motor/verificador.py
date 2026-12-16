"""Confere o que o motor reproduz e o que falta (relatório do card)."""
from __future__ import annotations

import os
from dataclasses import dataclass, field

from .modelo import Timeline


def timecode(us: int) -> str:
    s = us // 1_000_000
    return f"{s // 3600:02d}:{s % 3600 // 60:02d}:{s % 60:02d}"


@dataclass
class Relatorio:
    avisos: list[str] = field(default_factory=list)      # renderiza, mas sem algo
    midia_offline: list[str] = field(default_factory=list)

    @property
    def pode_renderizar(self) -> bool:
        return not self.midia_offline

    @property
    def fiel(self) -> bool:
        return not self.avisos and not self.midia_offline


def verificar(tl: Timeline) -> Relatorio:
    r = Relatorio()
    r.avisos += tl.nao_suportado
    vistos = set()
    for t in tl.trilhas:
        for c in t.clipes:
            if c.midia.caminho not in vistos:
                vistos.add(c.midia.caminho)
                if not os.path.exists(c.midia.caminho):
                    r.midia_offline.append(c.midia.caminho)
            for item in c.nao_suportado:
                r.avisos.append(f"{timecode(c.destino_inicio)}  {item} não aplicado")
    return r
