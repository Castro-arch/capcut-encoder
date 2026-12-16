# Dê dois cliques para abrir o CapCut Encoder (roda sem janela de console).
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from app.principal import main  # noqa: E402

main()
