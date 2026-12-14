"""Ponto de entrada para o executável empacotado (PyInstaller).

O PyInstaller não executa ``celcam/__main__.py`` como pacote (imports relativos),
então este arquivo importa ``celcam.app`` de forma absoluta.
"""

from celcam.app import main

if __name__ == "__main__":
    raise SystemExit(main())
