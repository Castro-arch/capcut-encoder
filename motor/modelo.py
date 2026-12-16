"""Modelo próprio da timeline. Não depende do formato do CapCut.

Tempos em microssegundos (inteiros), como no CapCut, para não perder precisão.
"""
from __future__ import annotations

from dataclasses import dataclass, field
from fractions import Fraction


@dataclass
class Transformacao:
    escala_x: float = 1.0
    escala_y: float = 1.0
    pos_x: float = 0.0          # em metades da largura da tela (CapCut)
    pos_y: float = 0.0          # em metades da altura da tela, positivo = para cima
    rotacao: float = 0.0        # graus
    espelhar_h: bool = False
    espelhar_v: bool = False
    opacidade: float = 1.0

    def neutra(self) -> bool:
        return (abs(self.escala_x - 1) < 1e-6 and abs(self.escala_y - 1) < 1e-6
                and abs(self.pos_x) < 1e-6 and abs(self.pos_y) < 1e-6
                and abs(self.rotacao) < 1e-6 and not self.espelhar_h and not self.espelhar_v
                and abs(self.opacidade - 1) < 1e-6)


@dataclass
class Mascara:
    """Máscara do CapCut, nas coordenadas do clipe (antes de girar e posicionar na tela)."""
    tipo: str                   # linha | espelho | circulo | retangulo
    centro_x: float = 0.0       # em metades da largura do clipe
    centro_y: float = 0.0       # em metades da altura do clipe, positivo = para cima
    largura: float = 1.0        # fração da largura do clipe (círculo, retângulo)
    altura: float = 1.0         # fração da altura do clipe (faixa do espelho, círculo, retângulo)
    rotacao: float = 0.0        # graus, sentido horário
    esmaecer: float = 0.0       # 0..1 (borda suave)
    inverter: bool = False


@dataclass
class Midia:
    id: str
    caminho: str
    tipo: str                   # video | foto | audio
    largura: int = 0
    altura: int = 0
    tem_audio: bool = True


@dataclass
class Clipe:
    id: str
    midia: Midia
    origem_inicio: int          # µs na mídia
    origem_duracao: int
    destino_inicio: int         # µs na timeline
    destino_duracao: int
    velocidade: float = 1.0
    reverso: bool = False
    volume: float = 1.0
    transf: Transformacao = field(default_factory=Transformacao)
    mudar_tom: bool = False     # velocidade muda o tom da voz (senão preserva)
    fade_in: int = 0            # µs (áudio)
    fade_out: int = 0
    recorte: tuple[float, float, float, float] | None = None   # x0, y0, x1, y1 (0..1)
    saturacao: float = 0.0      # ajuste do CapCut (-1..1); 0 = sem ajuste
    fundo: tuple[str, object] | None = None   # ("cor", "#rrggbb") | ("desfoque", 0..1)
    mascara: Mascara | None = None
    desfoque: float = 0.0       # efeito "Desfocar" do CapCut (0..1)
    # keyframes que variam: propriedade da Transformacao -> [(µs desde o início do clipe, valor)]
    animacao: dict[str, list[tuple[int, float]]] = field(default_factory=dict)
    nao_suportado: list[str] = field(default_factory=list)   # recursos que o motor ignora

    def precisa_compor(self) -> bool:
        """Algo neste clipe exige o caminho de composição (CPU)."""
        return (not self.transf.neutra() or self.recorte is not None or abs(self.saturacao) > 1e-6
                or self.reverso or self.mascara is not None or self.desfoque > 0 or bool(self.animacao))

    @property
    def destino_fim(self) -> int:
        return self.destino_inicio + self.destino_duracao


@dataclass
class Trilha:
    tipo: str                   # video | audio
    clipes: list[Clipe]
    muda: bool = False
    oculta: bool = False


@dataclass
class Timeline:
    projeto: str
    nome: str
    largura: int
    altura: int
    fps: Fraction
    duracao: int                # µs
    trilhas: list[Trilha]       # ordem do CapCut: a de vídeo mais abaixo vem primeiro
    nao_suportado: list[str] = field(default_factory=list)

    def quadros(self, t_us: int) -> int:
        """Índice do quadro que começa em t (arredondado à grade da timeline)."""
        return int(round(Fraction(t_us, 1_000_000) * self.fps))

    def tempo(self, quadro: int) -> Fraction:
        """Início do quadro, em segundos (exato)."""
        return Fraction(quadro) / self.fps
