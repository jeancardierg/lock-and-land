# Lock & Land para desarrolladores

[English](DEVELOPERS.md) · **Español** · [Volver al README](../README.es.md)

Python 3.11. La app es una app de bandeja (pystray) con una ventana nativa (pywebview), colas en segundo plano (Huey
sobre SQLite) y una base de datos SQLite cifrada (SQLCipher). No hay servidor web ni puerto de red (salvo que actives la conexión opcional con el móvil, ver DESKTOP.md, o el enlace para ChatGPT y Grok, `jobhunter/assistant_link.py`, que solo escucha en este ordenador, puerto 8504): las páginas de la
ventana llaman a las rutas FastAPI de la app dentro del mismo proceso, a través de una tubería con nombre privada
(Windows) o un socket Unix (macOS, Linux). Las únicas conexiones de red son a las fuentes de ofertas, a Gmail y Telegram si
los configuras, y a Ollama en tu propio ordenador.

```bash
python -m venv .venv
.venv/bin/pip install -r requirements.txt        # Windows: .venv\Scripts\pip ...
.venv/bin/python -m pytest -q                     # usa el perfil ficticio de ejemplo de tests/fixtures
.venv/bin/python -m jobhunter doctor              # revisa tu configuración
```

- Instaladores: `packaging/build_windows.ps1` (necesita Inno Setup 6) y `packaging/build_mac.sh`. GitHub Actions
  (`.github/workflows/build.yml`) crea los dos en cada push a `main`. Publicar una versión de GitHub con una etiqueta
  `v*` nueva (por ejemplo `v0.4.1`) hace que el mismo flujo adjunte los dos instaladores y sus sumas de comprobación.
- Referencia de configuración: [`config.example.yaml`](../config.example.yaml). La app escribe tu propio `config.yaml` en la carpeta de datos.
- Detalles internos del escritorio: [DESKTOP.md](../DESKTOP.md). Historial: [CHANGES.md](../CHANGES.md).
- Los textos de la app están en `jobhunter/i18n/es.json` (inglés → español). Las páginas marcan el texto traducible
  como `⟦así⟧`; `tests/test_i18n.py` comprueba que la traducción no rompe nada.
- Los archivos personales nunca se suben: `.gitignore` excluye `config.yaml`, `.env`, `cv/`, `facts/`, `data/` y las bases de datos.
- Capturas del README: `python -m pytest -q tests/readme_shots.py` vuelve a sacar todas las imágenes de `docs/readme/`
  desde las páginas reales de la app con un perfil de demostración ficticio (necesita node y su Chromium sin ventana,
  como las pruebas de navegador). Ejecútalo antes de una versión si las páginas cambian. Nunca uses datos personales
  reales: las imágenes son públicas.
