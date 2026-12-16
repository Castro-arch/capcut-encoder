"""Levanta o que os projetos do CapCut usam, para priorizar o motor.

Só lê. Uso: python ferramentas/inventario.py [pasta_de_projetos]
"""
import collections
import json
import os
import sys

PASTA = sys.argv[1] if len(sys.argv) > 1 else os.path.join(
    os.environ["LOCALAPPDATA"], "CapCut", "User Data", "Projects", "com.lveditor.draft")

# materiais que existem em todo projeto e não significam recurso usado
MATERIAIS_PADRAO = {"videos", "audios", "canvases", "placeholder_infos", "speeds",
                    "sound_channel_mappings", "material_colors", "vocal_separations", "beats"}


def timelines_do_projeto(pasta):
    idx = os.path.join(pasta, "Timelines", "project.json")
    if os.path.exists(idx):
        p = json.load(open(idx, encoding="utf-8"))
        for t in p.get("timelines", []):
            if t.get("is_marked_delete"):
                continue
            f = os.path.join(pasta, "Timelines", t["id"], "draft_content.json")
            if os.path.exists(f):
                yield t["name"], f
    else:
        f = os.path.join(pasta, "draft_content.json")
        if os.path.exists(f):
            yield "(única)", f


def recursos_do_segmento(s, tipo_trilha):
    r = []
    if abs(s.get("speed", 1) - 1) > 1e-6:
        r.append("velocidade")
    if s.get("reverse"):
        r.append("reverso")
    if abs(s.get("volume", 1) - 1) > 1e-6:
        r.append("volume")
    c = s.get("clip") or {}
    if c:
        if abs(c.get("scale", {}).get("x", 1) - 1) > 1e-6 or abs(c.get("scale", {}).get("y", 1) - 1) > 1e-6:
            r.append("escala")
        if abs(c.get("transform", {}).get("x", 0)) > 1e-6 or abs(c.get("transform", {}).get("y", 0)) > 1e-6:
            r.append("posição")
        if abs(c.get("rotation", 0)) > 1e-6:
            r.append("rotação")
        if c.get("flip", {}).get("horizontal") or c.get("flip", {}).get("vertical"):
            r.append("espelhar")
        if abs(c.get("alpha", 1) - 1) > 1e-6:
            r.append("opacidade")
    if s.get("common_keyframes"):
        r.append("keyframes")
    return r


def main():
    total = collections.Counter()
    midias_faltando = set()
    for nome in sorted(os.listdir(PASTA)):
        pasta = os.path.join(PASTA, nome)
        if not os.path.isdir(pasta) or nome.startswith("."):
            continue
        for tl_nome, f in timelines_do_projeto(pasta):
            try:
                j = json.load(open(f, encoding="utf-8"))
            except Exception as e:  # noqa: BLE001
                print(f"{nome} / {tl_nome}: ILEGÍVEL ({e})")
                continue
            uso = collections.Counter()
            for k, v in j.get("materials", {}).items():
                if isinstance(v, list) and v and k not in MATERIAIS_PADRAO:
                    uso["mat:" + k] += len(v)
            for c in j.get("materials", {}).get("canvases", []):
                if c.get("type") not in (None, "canvas_color") or c.get("color") or c.get("blur"):
                    uso["fundo:" + str(c.get("type"))] += 1
            tipos = collections.Counter()
            segs = 0
            for t in j.get("tracks", []):
                tipos[t.get("type")] += 1
                for s in t.get("segments", []):
                    segs += 1
                    for r in recursos_do_segmento(s, t.get("type")):
                        uso[r] += 1
            midias = [m.get("path", "") for m in j.get("materials", {}).get("videos", []) +
                      j.get("materials", {}).get("audios", [])]
            midias = {m for m in midias if m}
            faltando = {m for m in midias if not os.path.exists(m)}
            midias_faltando |= faltando
            if segs == 0:
                continue
            c = j.get("canvas_config", {})
            print(f"{nome[:42]:42} | {tl_nome[:16]:16} | {c.get('width')}x{c.get('height')} @{j.get('fps')}"
                  f" | {j.get('duration', 0) / 6e7:5.1f} min | trilhas {dict(tipos)} | {segs} segs"
                  f" | mídia {len(midias) - len(faltando)}/{len(midias)} ok")
            if uso:
                print("      usa:", dict(uso))
            total.update({k: 1 for k in uso})
    print("\n== Recursos (em quantas timelines aparecem) ==")
    for k, v in total.most_common():
        print(f"  {v:3}  {k}")
    pastas = collections.Counter(os.path.dirname(m).split("/")[2] if m.startswith("//") else m[:3] for m in midias_faltando)
    print("\n== Mídia offline por local ==", dict(pastas))


if __name__ == "__main__":
    main()
