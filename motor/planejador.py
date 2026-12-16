"""Divide a timeline em peças e monta o comando FFmpeg de cada uma.

Vídeo: peças em quadros exatos da grade da timeline, codificadas com os mesmos
parâmetros e juntadas sem recodificar (concat). Dois caminhos:
  - "gpu":    um clipe sozinho na tela, sem transformação -> decodifica, redimensiona
              e codifica tudo na placa de vídeo.
  - "compor": camadas sobrepostas, transformações, transparência -> compõe na CPU.
Áudio: janelas de 60 s mixadas em PCM float com número exato de amostras
(sem estalos nas emendas), codificado uma vez só no final.
"""
from __future__ import annotations

import hashlib
import math
import os
import subprocess
from dataclasses import dataclass, field
from fractions import Fraction

from .modelo import Clipe, Mascara, Midia, Timeline
from .sonda import InfoMidia, registrar, sondar

TAXA_AUDIO = 48000
MAX_PECA_GPU_S = 120
MAX_PECA_COMPOR_S = 30
JANELA_AUDIO_S = 60
BLOCO_REVERSO_S = 0.5        # o filtro reverse guarda o bloco inteiro na memória


@dataclass
class Codificacao:
    """Parâmetros do vídeo mestre. Todas as peças usam exatamente os mesmos."""
    codec: str = "h264_nvenc"
    qualidade: int = 19          # CQ do NVENC: menor = melhor
    audio_kbps: int = 320
    # p3: medido na RTX 3060 em 4K -> 2,5x mais rápido que p5, SSIM 0,9964 vs 0,9965
    preset: str = "p3"

    def args_video(self) -> list[str]:
        a = ["-c:v", self.codec, "-preset", self.preset, "-tune", "hq", "-rc", "vbr",
             "-cq", str(self.qualidade), "-b:v", "0", "-bf", "2", "-spatial-aq", "1"]
        if self.codec == "h264_nvenc":
            a += ["-profile:v", "high"]
        elif self.codec == "hevc_nvenc":
            a += ["-profile:v", "main", "-tag:v", "hvc1"]
        return a


@dataclass
class Peca:
    tipo: str                    # preparo | video | audio
    indice: int
    caminho_saida: str
    args: list[str]
    quadros: int = 0             # vídeo: quantos quadros a peça tem
    amostras: int = 0            # áudio
    rota: str = ""               # gpu | compor | preto | audio
    q_ini: int = 0               # vídeo: quadros [q_ini, q_fim) da timeline
    q_fim: int = 0


@dataclass
class Plano:
    timeline: Timeline
    pasta_trabalho: str
    pecas_preparo: list[Peca] = field(default_factory=list)
    pecas_video: list[Peca] = field(default_factory=list)
    pecas_audio: list[Peca] = field(default_factory=list)
    camadas: list = field(default_factory=list)
    cod: Codificacao = field(default_factory=Codificacao)
    total_quadros: int = 0
    total_amostras: int = 0


def _fps_str(fps: Fraction) -> str:
    return f"{fps.numerator}/{fps.denominator}"


def _seg(x: Fraction | float) -> str:
    return f"{float(x):.6f}"


def _timescale(fps: Fraction) -> str:
    return str(fps.numerator if fps.numerator >= 1000 else fps.numerator * 1000)


def _base(sem_progresso: bool = False) -> list[str]:
    a = ["ffmpeg", "-hide_banner", "-nostdin", "-y", "-loglevel", "error"]
    if not sem_progresso:
        a += ["-progress", "pipe:1", "-stats_period", "0.5"]
    return a


def _tamanho_encaixe(tl: Timeline, c: Clipe, escala: tuple[float, float] | None = None) -> tuple[int, int]:
    """Tamanho do clipe na tela: 'encaixar' (como o CapCut) x escala do clipe."""
    ex, ey = escala if escala else (c.transf.escala_x, c.transf.escala_y)
    info = sondar(c.midia.caminho)
    mw, mh = info.largura or c.midia.largura, info.altura or c.midia.altura
    if c.recorte:
        x0, y0, x1, y1 = c.recorte
        mw, mh = mw * (x1 - x0), mh * (y1 - y0)
    k = min(tl.largura / mw, tl.altura / mh)
    w = max(2, int(round(mw * k * abs(ex) / 2)) * 2)
    h = max(2, int(round(mh * k * abs(ey) / 2)) * 2)
    return w, h


def _expr_tempo(pontos: list[tuple[int, float]], inicio_s: float, var: str) -> str:
    """Keyframes -> expressão do FFmpeg em função do tempo da peça (interpolação linear).

    inicio_s: onde o clipe começa, em segundos desde o início da peça (pode ser negativo).
    Antes do primeiro keyframe vale o primeiro; depois do último, o último (como no CapCut).
    """
    pts = [(inicio_s + off / 1e6, v) for off, v in pontos]
    expr = f"{pts[-1][1]:.6f}"
    for (t0, v0), (t1, v1) in reversed(list(zip(pts, pts[1:]))):
        if t1 - t0 > 1e-9:
            expr = f"if(lt({var},{t1:.6f}),{v0:.6f}+({v1 - v0:.6f})*({var}-{t0:.6f})/{t1 - t0:.6f},{expr})"
    return f"if(lt({var},{pts[0][0]:.6f}),{pts[0][1]:.6f},{expr})"


def _par(x: float) -> int:
    return max(2, int(round(x / 2)) * 2)


def _clipe_simples(tl: Timeline, c: Clipe) -> bool:
    if c.midia.tipo != "video" or c.precisa_compor():
        return False
    info = sondar(c.midia.caminho)
    if not info.decodifica_na_gpu or info.tem_alfa or not info.largura:
        return False
    # mesma proporção da tela: depois de encaixar, preenche tudo (sem tarjas)
    return abs(info.largura * tl.altura - info.altura * tl.largura) <= max(info.largura, info.altura)


def planejar(tl: Timeline, pasta_trabalho: str, cod: Codificacao | None = None) -> Plano:
    cod = cod or Codificacao()
    os.makedirs(pasta_trabalho, exist_ok=True)
    p = Plano(tl, pasta_trabalho, cod=cod)
    _preparar_reversos(p)
    fps = tl.fps
    total = tl.quadros(tl.duracao)
    p.total_quadros = total

    # camadas de vídeo visíveis, de baixo para cima
    camadas: list[tuple[int, Clipe]] = []
    for i, t in enumerate(tl.trilhas):
        if t.tipo == "video" and not t.oculta:
            camadas += [(i, c) for c in t.clipes if c.midia.tipo in ("video", "foto")]
    p.camadas = camadas

    def q_ini(c: Clipe) -> int:
        return tl.quadros(c.destino_inicio)

    def q_fim(c: Clipe) -> int:
        return tl.quadros(c.destino_fim)

    # intervalos elementares entre todos os pontos de corte
    pontos = sorted({0, total} | {min(max(q_ini(c), 0), total) for _, c in camadas}
                    | {min(max(q_fim(c), 0), total) for _, c in camadas})
    intervalos = []      # (a, b, rota, clipe_ou_None)
    for a, b in zip(pontos, pontos[1:]):
        if b <= a:
            continue
        ativos = [(i, c) for i, c in camadas if q_ini(c) < b and q_fim(c) > a]
        if not ativos:
            intervalos.append((a, b, "preto", None))
        elif len(ativos) == 1 and _clipe_simples(tl, ativos[0][1]):
            intervalos.append((a, b, "gpu", ativos[0][1]))
        else:
            intervalos.append((a, b, "compor", None))

    # junta intervalos vizinhos da mesma rota (e do mesmo clipe) e limita o tamanho
    blocos: list[tuple[int, int, str, Clipe | None]] = []
    for a, b, rota, c in intervalos:
        if blocos and blocos[-1][2] == rota and blocos[-1][3] is c and blocos[-1][1] == a:
            blocos[-1] = (blocos[-1][0], b, rota, c)
        else:
            blocos.append((a, b, rota, c))
    limite = {"gpu": MAX_PECA_GPU_S, "preto": MAX_PECA_GPU_S, "compor": MAX_PECA_COMPOR_S}
    final = []
    for a, b, rota, c in blocos:
        passo = int(limite[rota] * fps)
        x = a
        while x < b:
            y = min(b, x + passo)
            final.append((x, y, rota, c))
            x = y

    for n, (a, b, rota, c) in enumerate(final):
        saida = os.path.join(pasta_trabalho, f"v{n:05d}.mp4")
        if rota == "preto":
            args = _base() + ["-f", "lavfi", "-i",
                              f"color=c=black:s={tl.largura}x{tl.altura}:r={_fps_str(fps)}"]
            args += ["-frames:v", str(b - a), "-pix_fmt", "yuv420p"]
        elif rota == "gpu":
            args = _peca_gpu(tl, c, a, b)
        else:
            args = _peca_compor(tl, camadas, a, b, pasta_trabalho)
        args += cod.args_video() + ["-an", "-r", _fps_str(fps),
                                    "-video_track_timescale", _timescale(fps), saida]
        p.pecas_video.append(Peca("video", n, saida, args, quadros=b - a, rota=rota, q_ini=a, q_fim=b))

    _planejar_audio(p)
    return p


def _preparar_reversos(p: Plano) -> None:
    """Clipes em reverso sem arquivo do CapCut: gera um arquivo invertido do trecho usado.

    Inverte blocos curtos (pouca memória) e junta na ordem contrária.
    """
    n = 0
    for t in p.timeline.trilhas:
        for c in t.clipes:
            if not c.reverso or c.midia.tipo != "video":
                continue
            info = sondar(c.midia.caminho)
            ini = Fraction(c.origem_inicio, 1_000_000)
            dur = Fraction(c.origem_duracao, 1_000_000)
            blocos = []
            x = Fraction(0)
            while x < dur:
                d = min(Fraction(BLOCO_REVERSO_S).limit_denominator(1000), dur - x)
                saida = os.path.join(p.pasta_trabalho, f"rev{n:03d}_{len(blocos):05d}.mkv")
                args = _base() + ["-ss", _seg(ini + x), "-t", _seg(d), "-i", c.midia.caminho,
                                  "-map", "0:v:0", "-vf", "reverse"]
                if info.tem_audio:
                    args += ["-map", "0:a:0", "-af", "areverse", "-c:a", "pcm_s16le"]
                args += ["-c:v", "h264_nvenc", "-preset", "p4", "-rc", "vbr", "-cq", "14", "-b:v", "0", saida]
                blocos.append(Peca("preparo", len(blocos), saida, args, rota="reverso"))
                x += d
            proxy = os.path.join(p.pasta_trabalho, f"rev{n:03d}.mkv")
            lista = proxy + ".txt"
            with open(lista, "w", encoding="utf-8") as f:
                f.writelines(f"file '{b.caminho_saida.replace(chr(92), '/')}'\n" for b in reversed(blocos))
            juntar = _base() + ["-f", "concat", "-safe", "0", "-i", lista, "-c", "copy", proxy]
            p.pecas_preparo += blocos + [Peca("preparo", len(blocos), proxy, juntar, rota="reverso")]
            registrar(proxy, InfoMidia("h264", "yuv420p", info.largura, info.altura, info.tem_audio,
                                       False, float(dur)))
            c.midia = Midia(c.midia.id + "_rev", proxy, "video", c.midia.largura, c.midia.altura,
                            c.midia.tem_audio)
            c.origem_inicio = 0
            c.reverso = False
            n += 1


def _cor_hex(cor: str) -> str:
    h = cor.lstrip("#")
    if len(h) == 8:            # ARGB do CapCut
        h = h[2:]
    return "0x" + (h if len(h) == 6 else "000000")


def refazer_compondo(p: Plano, peca: Peca) -> Peca:
    """Plano B de uma peça (ex.: a GPU entregou quadros a menos): compõe na CPU."""
    tl = p.timeline
    args = _peca_compor(tl, p.camadas, peca.q_ini, peca.q_fim, p.pasta_trabalho)
    args += p.cod.args_video() + ["-an", "-r", _fps_str(tl.fps),
                                  "-video_track_timescale", _timescale(tl.fps), peca.caminho_saida]
    return Peca("video", peca.indice, peca.caminho_saida, args, peca.quadros, rota="compor",
                q_ini=peca.q_ini, q_fim=peca.q_fim)


def _origem_em(tl: Timeline, c: Clipe, quadro: int) -> tuple[Fraction, Fraction]:
    """(segundo na mídia onde o quadro cai, deslocamento do clipe dentro da peça)."""
    t = tl.tempo(quadro)
    ini = Fraction(c.destino_inicio, 1_000_000)
    dentro = max(Fraction(0), t - ini)
    vel = Fraction(c.velocidade).limit_denominator(10000)
    return Fraction(c.origem_inicio, 1_000_000) + dentro * vel, max(Fraction(0), ini - t)


def _peca_gpu(tl: Timeline, c: Clipe, a: int, b: int) -> list[str]:
    ss, _ = _origem_em(tl, c, a)
    dur = (tl.tempo(b) - tl.tempo(a)) * Fraction(c.velocidade).limit_denominator(10000)
    vf = []
    if abs(c.velocidade - 1) > 1e-6:
        vf.append(f"setpts=(PTS-STARTPTS)/{c.velocidade:.6f}")
    else:
        vf.append("setpts=PTS-STARTPTS")
    vf += [f"fps={_fps_str(tl.fps)}", f"scale_cuda={tl.largura}:{tl.altura}:format=nv12"]
    return _base() + ["-hwaccel", "cuda", "-hwaccel_output_format", "cuda",
                      "-ss", _seg(ss), "-t", _seg(dur + Fraction(1, 2)), "-i", c.midia.caminho,
                      "-map", "0:v:0", "-vf", ",".join(vf), "-frames:v", str(b - a)]


def _expr_mascara(m: Mascara, w: int, h: int) -> str:
    """Expressão do geq: 255 onde o clipe aparece, 0 onde some, rampa na borda esmaecida.

    Coordenadas do CapCut: centro em metades do clipe (y para cima), tamanhos em fração
    do clipe, rotação no sentido horário. 'd' é a distância (px) até a borda, positiva
    do lado visível; a borda suave tem largura proporcional ao esmaecer.
    """
    cx = w / 2 + m.centro_x * w / 2
    cy = h / 2 - m.centro_y * h / 2
    th = math.radians(m.rotacao)
    c, s = math.cos(th), math.sin(th)
    px, py = f"(X-{cx:.4f})", f"({cy:.4f}-Y)"
    lx = f"({px}*{c:.6f}-{py}*{s:.6f})"
    ly = f"({px}*{s:.6f}+{py}*{c:.6f})"
    meia_l, meia_a = max(1.0, m.largura * w / 2), max(1.0, m.altura * h / 2)
    if m.tipo == "linha":
        d = ly
    elif m.tipo == "espelho":
        d = f"({meia_a:.4f}-abs({ly}))"
    elif m.tipo == "retangulo":
        d = f"min({meia_l:.4f}-abs({lx}),{meia_a:.4f}-abs({ly}))"
    else:   # círculo / elipse
        d = f"((1-hypot({lx}/{meia_l:.4f},{ly}/{meia_a:.4f}))*{min(meia_l, meia_a):.4f})"
    borda = max(1.0, m.esmaecer * min(w, h) * 0.5)
    alfa = f"clip(0.5+{d}/{borda:.4f},0,1)"
    if m.inverter:
        alfa = f"(1-{alfa})"
    return f"255*{alfa}"


def _arquivo_mascara(pasta: str, m: Mascara, w: int, h: int) -> str:
    """Desenha a máscara uma vez (imagem em tons de cinza do tamanho do clipe na tela)."""
    chave = hashlib.sha1(repr((m, w, h)).encode()).hexdigest()[:12]
    caminho = os.path.join(pasta, f"mascara_{chave}.png")
    if not os.path.exists(caminho):
        os.makedirs(pasta, exist_ok=True)
        tmp = caminho + ".tmp.png"
        subprocess.run(["ffmpeg", "-v", "error", "-y", "-f", "lavfi", "-i", f"color=c=black:s={w}x{h}:d=1",
                        "-vf", f"format=gray,geq=lum='{_expr_mascara(m, w, h)}'", "-frames:v", "1", tmp],
                       check=True, capture_output=True,
                       creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
        os.replace(tmp, caminho)
    return caminho


def _peca_compor(tl: Timeline, camadas: list[tuple[int, Clipe]], a: int, b: int,
                 pasta: str) -> list[str]:
    W, H = tl.largura, tl.altura
    dur_peca = tl.tempo(b) - tl.tempo(a)
    args = _base() + ["-f", "lavfi", "-i",
                      f"color=c=black:s={W}x{H}:r={_fps_str(tl.fps)}:d={_seg(dur_peca + Fraction(1, 10))}"]
    filtros = []
    atual = "[0:v]"
    k = 0           # camada (rótulos dos filtros)
    n = 0           # entrada do FFmpeg (0 = fundo preto)
    for _, c in camadas:
        if not (tl.quadros(c.destino_inicio) < b and tl.quadros(c.destino_fim) > a):
            continue
        k += 1
        n += 1
        i_clipe = n
        ss, atraso = _origem_em(tl, c, a)
        fim_local = min(tl.tempo(b), Fraction(c.destino_fim, 1_000_000)) - tl.tempo(a)
        dur_local = fim_local - atraso
        vel = Fraction(c.velocidade).limit_denominator(10000)
        if c.midia.tipo == "foto":
            args += ["-loop", "1", "-framerate", _fps_str(tl.fps), "-t", _seg(dur_local + Fraction(1, 2)),
                     "-i", c.midia.caminho]
        else:
            info = sondar(c.midia.caminho)
            if info.decodifica_na_gpu:
                args += ["-hwaccel", "cuda"]
            args += ["-ss", _seg(ss), "-t", _seg(dur_local * vel + Fraction(1, 2)), "-i", c.midia.caminho]
        tr = c.transf
        anim = c.animacao
        inicio_s = float(Fraction(c.destino_inicio, 1_000_000) - tl.tempo(a))
        def val(prop: str, estatico: float, var: str = "t") -> str:  # noqa: E306
            return _expr_tempo(anim[prop], inicio_s, var) if prop in anim else f"{estatico:.6f}"
        escala_anim = "escala_x" in anim or "escala_y" in anim
        if escala_anim:
            w1, h1 = _tamanho_encaixe(tl, c, (1.0, 1.0))
            mx = max([abs(v) for _, v in anim.get("escala_x", [])] or [abs(tr.escala_x)])
            my = max([abs(v) for _, v in anim.get("escala_y", [])] or [abs(tr.escala_y)])
            w, h = _par(w1 * mx), _par(h1 * my)
        else:
            w, h = _tamanho_encaixe(tl, c)
        f = ["setpts=PTS-STARTPTS"]
        if abs(c.velocidade - 1) > 1e-6:
            f.append(f"setpts=PTS/{c.velocidade:.6f}")
        f += [f"fps={_fps_str(tl.fps)}", "tpad=stop_mode=clone:stop_duration=0.2",
              f"trim=duration={_seg(dur_local)}", f"setpts=PTS+{_seg(atraso)}/TB"]
        if c.recorte:
            x0, y0, x1, y1 = c.recorte
            f.append(f"crop=iw*{x1 - x0:.6f}:ih*{y1 - y0:.6f}:iw*{x0:.6f}:ih*{y0:.6f}")
        if abs(c.saturacao) > 1e-6:
            f.append(f"eq=saturation={max(0.0, 1 + c.saturacao):.4f}")
        if c.fundo:
            # fundo do CapCut: preenche a tela atrás do clipe (cor ou o próprio vídeo desfocado)
            f.append(f"split=2[t{k}][g{k}]")
            filtros.append(f"[{i_clipe}:v]" + ",".join(f))
            g = [f"scale={W}:{H}:force_original_aspect_ratio=increase", f"crop={W}:{H}"]
            if c.fundo[0] == "cor":
                g.append(f"drawbox=x=0:y=0:w=iw:h=ih:color={_cor_hex(str(c.fundo[1]))}@1:t=fill")
            else:
                sigma = max(1.0, float(c.fundo[1]) * 0.05 * W / 8)
                g += [f"scale={max(2, W // 8)}:{max(2, H // 8)}", f"gblur=sigma={sigma:.2f}",
                      f"scale={W}:{H}"]
            filtros.append(f"[g{k}]" + ",".join(g) + f"[fundo{k}]")
            filtros.append(f"{atual}[fundo{k}]overlay=0:0:eof_action=pass[ob{k}]")
            atual = f"[ob{k}]"
            entrada, f = f"[t{k}]", []
        else:
            entrada = f"[{i_clipe}:v]"
        f.append(f"scale={w}:{h}:flags=bicubic")
        if c.desfoque > 0:
            # "Desfocar" do CapCut: intensidade proporcional ao tamanho do clipe na tela
            f.append(f"gblur=sigma={max(0.5, c.desfoque * 0.03 * max(w, h)):.2f}")
        if tr.espelhar_h or tr.escala_x < 0:
            f.append("hflip")
        if tr.espelhar_v or tr.escala_y < 0:
            f.append("vflip")
        f.append("format=yuva420p")
        if c.mascara:
            # a máscara acompanha o clipe: aplicada antes de girar e posicionar
            n += 1
            args += ["-loop", "1", "-framerate", _fps_str(tl.fps), "-t", _seg(dur_local + Fraction(1, 2)),
                     "-i", _arquivo_mascara(pasta, c.mascara, w, h)]
            filtros.append(entrada + ",".join(f) + f"[pm{k}]")
            # mesmo tempo do clipe (começa no mesmo instante da peça), senão o alphamerge desencontra
            filtros.append(f"[{n}:v]format=gray,trim=duration={_seg(dur_local)},"
                           f"setpts=PTS-STARTPTS+{_seg(atraso)}/TB[mk{k}]")
            filtros.append(f"[pm{k}][mk{k}]alphamerge[am{k}]")
            entrada, f = f"[am{k}]", []
        if escala_anim:
            # encolhe a partir do tamanho máximo e devolve a um quadro fixo transparente
            # (os filtros seguintes não aceitam tamanho mudando no meio do vídeo)
            fx = f"abs({val('escala_x', tr.escala_x)})/{mx:.6f}"
            fy = f"abs({val('escala_y', tr.escala_y)})/{my:.6f}"
            f.append(f"scale=w='max(2,trunc({w}*{fx}/2)*2)':h='max(2,trunc({h}*{fy}/2)*2)':eval=frame")
            f.append(f"pad={w}:{h}:'(ow-iw)/2':'(oh-ih)/2':color=black@0:eval=frame")
        if "rotacao" in anim:
            ang = f"({val('rotacao', tr.rotacao)})*PI/180"
            diag = _par(math.hypot(w, h))
            f.append(f"rotate='{ang}':ow={diag}:oh={diag}:c=black@0")
        elif abs(tr.rotacao) > 1e-6:
            ang = f"{tr.rotacao:.4f}*PI/180"
            f.append(f"rotate={ang}:ow=rotw({ang}):oh=roth({ang}):c=black@0")
        if "opacidade" in anim:
            f.append(f"geq=lum='lum(X,Y)':cb='cb(X,Y)':cr='cr(X,Y)':"
                     f"a='alpha(X,Y)*clip({val('opacidade', tr.opacidade, 'T')},0,1)'")
        elif tr.opacidade < 1 - 1e-6:
            f.append(f"colorchannelmixer=aa={tr.opacidade:.4f}")
        filtros.append(entrada + (",".join(f) or "null") + f"[c{k}]")
        # posição: centro da tela + deslocamento em metades da tela (y do CapCut cresce para cima)
        x = f"'(W-w)/2+({val('pos_x', tr.pos_x)})*W/2'"
        y = f"'(H-h)/2-({val('pos_y', tr.pos_y)})*H/2'"
        filtros.append(f"{atual}[c{k}]overlay=x={x}:y={y}:eval=frame:eof_action=pass:format=auto[o{k}]")
        atual = f"[o{k}]"
    filtros.append(f"{atual}format=yuv420p[saida]")
    return args + ["-filter_complex", ";".join(filtros), "-map", "[saida]", "-frames:v", str(b - a)]


def _planejar_audio(p: Plano) -> None:
    tl = p.timeline
    clipes: list[Clipe] = []
    for t in tl.trilhas:
        if t.muda:
            continue
        for c in t.clipes:
            if c.volume <= 1e-6:
                continue
            if c.midia.tipo == "foto" or not sondar(c.midia.caminho).tem_audio:
                continue
            clipes.append(c)

    def amostra(q: int) -> int:
        return int(round(tl.tempo(q) * TAXA_AUDIO))

    total_q = p.total_quadros
    p.total_amostras = amostra(total_q)
    passo = int(JANELA_AUDIO_S * tl.fps)
    n = 0
    for qa in range(0, total_q, passo):
        qb = min(total_q, qa + passo)
        sa, sb = amostra(qa), amostra(qb)
        n_amostras = sb - sa
        ta, tb = Fraction(sa, TAXA_AUDIO), Fraction(sb, TAXA_AUDIO)
        args = _base() + ["-f", "lavfi", "-i",
                          f"anullsrc=r={TAXA_AUDIO}:cl=stereo"]
        filtros, entradas = [], ["[0:a]"]
        k = 0
        for c in clipes:
            ci, cf = Fraction(c.destino_inicio, 1_000_000), Fraction(c.destino_fim, 1_000_000)
            if not (ci < tb and cf > ta):
                continue
            k += 1
            vel = Fraction(c.velocidade).limit_denominator(10000)
            dentro = max(Fraction(0), ta - ci)
            atraso = max(Fraction(0), ci - ta)
            fim_local = min(tb, cf) - ta
            dur_local = fim_local - atraso
            ss = Fraction(c.origem_inicio, 1_000_000) + dentro * vel
            args += ["-ss", _seg(ss), "-t", _seg(dur_local * vel + Fraction(1, 4)), "-vn", "-i", c.midia.caminho]
            f = [f"aresample={TAXA_AUDIO}", "aformat=sample_fmts=fltp:channel_layouts=stereo",
                 "asetpts=PTS-STARTPTS"]
            if abs(c.velocidade - 1) > 1e-6:
                if c.mudar_tom:
                    f += [f"asetrate={TAXA_AUDIO * c.velocidade:.3f}", f"aresample={TAXA_AUDIO}"]
                else:
                    f += _atempo(c.velocidade)
            amostras_local = int(round(dur_local * TAXA_AUDIO))
            f += ["asetpts=PTS-STARTPTS", f"atrim=end_sample={amostras_local}"]
            if abs(c.volume - 1) > 1e-6:
                f.append(f"volume={c.volume:.6f}")
            if c.fade_in or c.fade_out:
                # tempo dentro do clipe = t local + quanto do clipe ficou antes desta janela
                ct = f"(t+{_seg(dentro)})"
                ganho = []
                if c.fade_in:
                    ganho.append(f"min(1,{ct}/{c.fade_in / 1e6:.6f})")
                if c.fade_out:
                    ganho.append(f"min(1,({c.destino_duracao / 1e6:.6f}-{ct})/{c.fade_out / 1e6:.6f})")
                g = "max(0," + "*".join(ganho) + ")"
                # ganho calculado amostra por amostra (sem degraus)
                f.append(f"aeval='val(0)*{g}|val(1)*{g}':c=same")
            atraso_am = int(round(atraso * TAXA_AUDIO))
            if atraso_am:
                f.append(f"adelay={atraso_am}S:all=1")
            filtros.append(f"[{k}:a:0]" + ",".join(f) + f"[a{k}]")
            entradas.append(f"[a{k}]")
        if k:
            filtros.append("".join(entradas) +
                           f"amix=inputs={k + 1}:normalize=0:duration=first,atrim=end_sample={n_amostras}[saida]")
        else:
            filtros.append(f"[0:a]atrim=end_sample={n_amostras}[saida]")
        saida = os.path.join(p.pasta_trabalho, f"a{n:05d}.wav")
        args += ["-filter_complex", ";".join(filtros), "-map", "[saida]",
                 "-c:a", "pcm_f32le", saida]
        p.pecas_audio.append(Peca("audio", n, saida, args, amostras=n_amostras, rota="audio"))
        n += 1


def _atempo(v: float) -> list[str]:
    """atempo aceita 0,5 a 100 por filtro: encadeia para velocidades menores."""
    saida = []
    while v < 0.5:
        saida.append("atempo=0.5")
        v /= 0.5
    saida.append(f"atempo={v:.6f}")
    return saida


def args_juntar(p: Plano, saida: str, cod: Codificacao | None = None) -> list[str]:
    cod = cod or Codificacao()
    lv = os.path.join(p.pasta_trabalho, "lista_video.txt")
    la = os.path.join(p.pasta_trabalho, "lista_audio.txt")
    with open(lv, "w", encoding="utf-8") as f:
        f.writelines(f"file '{x.caminho_saida.replace(chr(92), '/')}'\n" for x in p.pecas_video)
    with open(la, "w", encoding="utf-8") as f:
        f.writelines(f"file '{x.caminho_saida.replace(chr(92), '/')}'\n" for x in p.pecas_audio)
    return _base() + ["-f", "concat", "-safe", "0", "-i", lv, "-f", "concat", "-safe", "0", "-i", la,
                      "-map", "0:v", "-map", "1:a", "-c:v", "copy",
                      "-c:a", "aac", "-b:a", f"{cod.audio_kbps}k", "-ar", str(TAXA_AUDIO),
                      "-movflags", "+faststart", saida]
