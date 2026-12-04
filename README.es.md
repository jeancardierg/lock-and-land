# Lock & Land

[English](README.md) · **Español**

Una app de escritorio gratuita que te ayuda a buscar trabajo. Encuentra ofertas que encajan con tu CV, las puntúa,
escribe un borrador de carta de presentación para cada buena coincidencia y te espera. **Nunca se envía ni se
presenta nada sin que lo apruebes.**

- **Privada por diseño.** Todo funciona en tu propio ordenador. La IA que lee tu CV y escribe las cartas es
  [Ollama](https://ollama.com), un ejecutor de modelos local y gratuito, así que tu CV nunca va a una empresa de IA.
- **Cartas honestas.** Cada frase de una carta tiene que apoyarse en un dato de tu propio perfil de datos revisado. Un
  comprobador bloquea cifras, herramientas, cargos, certificaciones, sueldos, nombres de compañeros y datos de salud
  inventados.
- **Gratis.** Sin suscripción y sin tarjeta. Todas las fuentes de ofertas que usa son gratuitas; algunas necesitan una
  clave gratuita.
- **Windows 10/11 y Mac con Apple Silicon (M1 y posteriores).**

```
webs de empleo ──► filtro con tus criterios ──► la IA local puntúa el encaje ──► la IA local redacta una carta con tus datos
               ──► comprobador de datos ──► tú revisas: aprobar, editar u omitir
aprobar        ──► ofertas por correo: se envían desde tu Gmail tras confirmar el destinatario
               ──► ofertas web: se copia la carta y el anuncio se abre en tu navegador; te inscribes allí y pulsas «Ya me he inscrito»
```

La app nunca rellena formularios de webs de empleo, nunca inicia sesión en ellas y nunca toca LinkedIn.

## Qué necesitas

| | |
|---|---|
| Ordenador | Windows 10 u 11, o un Mac con chip de Apple (M1 o posterior) |
| Memoria | Lo ideal son 16 GB. Con 8 GB funciona, pero las cartas van lentas |
| Disco | Unos 15 GB libres para los modelos de IA |
| Tu CV | PDF o Word |
| Opcional | Una cuenta personal de Gmail (leer correos de alertas de empleo, enviar candidaturas por correo), una cuenta de Telegram (avisos en el móvil) |

## 1. Instalar

Descarga el instalador para tu ordenador desde la [última versión](../../releases/latest):

| Ordenador | Archivo |
|---|---|
| Windows 10 u 11 | `LockAndLand-setup-<versión>.exe` |
| Mac con chip de Apple (M1 o posterior) | `LockAndLand-<versión>.dmg` |

Cada versión incluye también `SHA256SUMS-windows.txt` y `SHA256SUMS-macos.txt` por si quieres comprobar la descarga.

### Windows

1. Haz doble clic en `LockAndLand-setup-<versión>.exe`. El instalador está en español si tu Windows lo está.
2. Windows muestra **Windows protegió su PC**, porque la app no está firmada con un certificado de pago. Haz clic en
   **Más información** y luego en **Ejecutar de todas formas**.
3. Haz clic en **Siguiente** hasta **Instalar** y luego en **Finalizar**. No hace falta contraseña de administrador
   (se instala solo para tu usuario).
4. Lock & Land se abre en su propia ventana. Su icono naranja también aparece junto al reloj (puede estar bajo la
   flecha **^**).

Si tu antivirus pregunta por el archivo, elige **Permitir**.

### Mac (Apple Silicon)

1. Haz doble clic en `LockAndLand-<versión>.dmg` y arrastra **Lock & Land** a **Aplicaciones**.
2. Abre **Aplicaciones** y haz doble clic en **Lock & Land**. macOS dice que no puede verificar la app, porque no está
   registrada en Apple. Haz clic en **OK** (no en Trasladar a la papelera).
3. Abre **Ajustes del Sistema → Privacidad y seguridad**, baja hasta el mensaje sobre Lock & Land y haz clic en
   **Abrir igualmente**. Escribe la contraseña de tu Mac si te la pide.
4. Vuelve a abrir Lock & Land y haz clic en **Abrir**. A partir de ahora se abre con normalidad. Su icono está en la
   barra de menús.

En macOS 15 Sequoia y posteriores, clic derecho → **Abrir** ya no se salta esta comprobación, así que usa **Abrir
igualmente** como arriba. El botón **Abrir igualmente** solo aparece durante una hora aproximadamente después de que
macOS bloquee la app; si no lo ves, repite el paso 2.

Si macOS dice que la app **está dañada**, abre **Terminal** (Aplicaciones → Utilidades), ejecuta esta línea y vuelve a
intentar el paso 2:

```bash
xattr -cr "/Applications/Lock & Land.app"
```

## 2. Primer uso

La página de **Configuración** tiene una lista de **Primeros pasos** que marca cada paso cuando está hecho. Los botones
de arriba a la derecha de cada página cambian la app entre inglés y español (**EN | ES**) y entre modo claro y oscuro
(Ctrl+Shift+L, o **Modo oscuro** en el menú del icono). La primera vez, la app se abre en español si tu ordenador está
en español.

1. **Tu CV y tus criterios de búsqueda (5 min).** La primera página es **Criterios de búsqueda**. Elige tu archivo de
   CV arriba y la app rellena la mayoría de los campos: puestos, palabras del título, habilidades, sueldo mínimo,
   ciudad, modalidad de trabajo, regiones para remoto e idiomas. Revísalos, rellena lo que esté marcado en naranja,
   marca la casilla que confirma que tu CV es correcto y pulsa **Guardar criterios**.
2. **Revisa tu perfil de datos.** A partir de tu CV, la app crea `facts/master_profile.json` en su carpeta de datos: un
   dato corto y numerado por cada logro, cada uno con tu nivel de responsabilidad (apoyé, ejecuté, lideré, fui
   responsable...). Las cartas solo pueden usar estos datos, así que léelos una vez y corrige lo que esté mal o
   exagerado. El archivo también guarda nombres que nunca deben mencionarse, una frase fija para una pausa
   profesional si la tienes, y respuestas aprobadas de antemano para preguntas de selección habituales (permiso de
   trabajo, patrocinio, idiomas). El sueldo y el preaviso siempre los respondes tú.
3. **IA local (20–40 min, casi todo esperar).** En Configuración → **IA local**, pulsa **Descargar Ollama**, instálalo
   como cualquier app y vuelve: la tarjeta lo detecta sola. Luego pulsa **Descargar los modelos** (varios GB). La
   tarjeta revisa la memoria y la tarjeta gráfica de tu ordenador y sugiere modelos que caben, por ejemplo
   `qwen2.5:14b` para las cartas, `qwen2.5:7b-instruct` para puntuar y comprobar, y `bge-m3` para comparar. Puedes
   seguir usando la app mientras se descarga.
4. **Gmail (opcional, 3 min).** Usa una **contraseña de aplicación**, una contraseña de 16 letras que Google crea solo
   para esta app:
   1. Activa la verificación en dos pasos en [myaccount.google.com/signinoptions/twosv](https://myaccount.google.com/signinoptions/twosv).
   2. Abre [myaccount.google.com/apppasswords](https://myaccount.google.com/apppasswords), escribe `Lock and Land` y pulsa **Crear**.
   3. Pega las 16 letras con tu dirección de Gmail en Configuración → **Gmail** y pulsa **Guardar y probar**.

   Las cuentas del trabajo o de centros educativos suelen bloquear las contraseñas de aplicación; usa un Gmail
   personal o sáltate este paso. Con Gmail conectado, la app también lee los correos de alertas de empleo que
   configures tú mismo en LinkedIn.
5. **Avisos en el móvil con Telegram (opcional, 3 min).** En Configuración → **Telegram**:
   1. En Telegram, abre [@BotFather](https://t.me/BotFather), envía `/newbot` y sigue las instrucciones. Te da un token.
   2. Pega el token en la app y pulsa **Guardar** (la app lo comprueba con Telegram).
   3. Abre tu nuevo bot en Telegram y pulsa **Iniciar**; luego pulsa **Buscar mi chat** en la app.
   4. Pulsa **Enviar mensaje de prueba**.

   Recibes un mensaje cuando hay cartas listas, cuando una oferta está pendiente de ti, cuando caduca una sesión o
   cuando la base de datos tiene un problema. Los mensajes llevan un aviso corto y solo el título del puesto, nunca el
   texto de la carta.
6. **Fuentes de ofertas (opcional).** Estas funcionan sin configurar nada: Himalayas, Jobicy, We Work Remotely, Working
   Nomads, Remotive, Arbeitnow, RemoteOK, Hacker News «Who is hiring», The Muse y los correos de alertas de LinkedIn
   (necesita Gmail). Para más ofertas locales, añade una clave gratuita en Configuración y activa la fuente:
   - **Jooble** (buena para España y muchos otros países): pide una clave en [es.jooble.org/api/about](https://es.jooble.org/api/about) (otros países tienen su propia web de Jooble). Llega por correo, normalmente en un día.
   - **Careerjet**: clave gratuita de editor en [careerjet.es/partners](https://www.careerjet.es/partners/). **Findwork**: clave gratuita en [findwork.dev](https://findwork.dev).
   - **Lista de empresas**: los portales de empleo públicos de las empresas que elijas (Greenhouse, Lever, Ashby, Workable, SmartRecruiters).
   - Adzuna está soportada pero desactivada por defecto, porque pasa a ser de pago tras una prueba.
7. **Guarda tu clave de recuperación (1 min).** Tu base de datos está cifrada y su llave se guarda en el llavero del
   sistema. Tras la primera búsqueda, pulsa **Mostrar clave de recuperación**, guárdala en tu gestor de contraseñas y
   pulsa **Ya la he guardado**. Solo la necesitas si te cambias de ordenador o reinstalas el sistema.

Después, la app busca sola cada pocas horas. Ábrela desde el icono, lee las ofertas y las cartas, y aprueba, edita u
omite cada una.

### Un CV adaptado a un anuncio

En cualquier tarjeta de carta, pulsa **Adaptar CV**. Obtienes un CV de una página para ese anuncio, en PDF y en Word,
en inglés o en español según el anuncio. Se crea solo con tu perfil de datos: tus cargos reales, empresas y fechas
MM/AAAA, tus habilidades verificadas (primero las que nombra el anuncio), tus logros palabra por palabra (primero los
más cercanos al anuncio) y un resumen de 2 o 3 frases que escribe la IA local y revisa el comprobador de datos. El
diseño es el que mejor leen los sistemas de seguimiento de candidatos (ATS): una columna, títulos estándar (Perfil
profesional, Competencias, Experiencia profesional, Formación, Idiomas), sin tablas, columnas ni imágenes.

La tarjeta muestra qué palabras clave del anuncio tiene el CV (en verde) y cuáles no (tachadas). Las que faltan nunca
se añaden: si tienes esa experiencia, añádela a tu perfil de datos y pulsa **Volver a generar**. Las candidaturas por
correo adjuntan el PDF adaptado (puedes volver a tu CV habitual en la tarjeta); para las candidaturas web, usa **Abrir
CV** en la pestaña Pendiente de ti y súbelo en la web.

### Añadir una oferta tú mismo

Algunas webs de empleo esconden los anuncios tras un registro, y algunas ofertas te llegan por mensaje. Abre **Añadir
una oferta**, pega el anuncio completo con su título (empresa, ubicación y enlace son opcionales) y pulsa **Añadir y
escribir la carta**. Se puntúa como cualquier otra oferta, se escribe una carta sea cual sea la puntuación y, con
**Adaptar también mi CV** marcado, también un CV adaptado. Aparece en **Por revisar**.

## Dónde están tus datos

| Qué | Dónde |
|---|---|
| Contraseñas y claves (contraseña de aplicación de Gmail, token de Telegram, claves de fuentes, llave de la base de datos) | Administrador de credenciales de Windows o Llavero de macOS, servicio `jobhunter` |
| Ajustes (`config.yaml`), CV, perfil de datos, cartas, CV adaptados (`applications/`), registros | La carpeta de datos: `%LOCALAPPDATA%\jobhunter` en Windows (puedes moverla en Configuración → Carpeta de datos), `~/Library/Application Support/jobhunter` en macOS |
| Base de datos de ofertas | La carpeta de datos, cifrada con SQLCipher (AES-256) |

Nada de esto sale de tu ordenador salvo que tú lo envíes: los correos salen solo cuando los apruebas, Informar de un problema envía solo lo que ves en la vista previa, y la búsqueda de actualizaciones solo descarga un archivo de GitHub sin enviar nada sobre ti. No pongas la carpeta de datos en una carpeta sincronizada pública o compartida.

## Si algo va mal

| Qué ves | Qué hacer |
|---|---|
| El icono se pone ámbar | Abre Configuración: la lista de Primeros pasos o el aviso en rojo dice qué necesita tu atención |
| Gmail dice que no aceptó la contraseña | Vuelve a copiar las 16 letras, o borra la contraseña de aplicación en Google y crea una nueva. Tu contraseña normal de Google no sirve |
| En Google no aparece «Contraseñas de aplicaciones» | Activa antes la verificación en dos pasos. Las cuentas del trabajo o de centros educativos pueden no permitirlo |
| La descarga del modelo se para | Revisa tu conexión y el espacio libre en disco y vuelve a pulsar el botón de descarga. Sigue donde se quedó |
| Las cartas tardan muchos minutos | Normal con 8 GB de memoria. Se escriben en segundo plano |
| La ventana no se abre | Haz clic en el icono de Lock & Land junto al reloj (Windows) o en la barra de menús (Mac) |
| No llegan avisos al móvil | Configuración → Telegram: pulsa Iniciar en tu bot, luego Buscar mi chat y luego Enviar mensaje de prueba |

Los informes de errores y las ideas son bienvenidos en [Issues](../../issues). Nunca pegues en una issue tu clave de
recuperación, tu contraseña de aplicación, tus tokens ni tu perfil de datos.

## Para desarrolladores

Python 3.11. La app es una app de bandeja (pystray) con una ventana nativa (pywebview), colas en segundo plano (Huey
sobre SQLite) y una base de datos SQLite cifrada (SQLCipher). No hay servidor web ni puerto de red: las páginas de la
ventana llaman a las rutas FastAPI de la app dentro del mismo proceso, a través de una tubería con nombre privada
(Windows) o un socket Unix (macOS). Las únicas conexiones de red son a las fuentes de ofertas, a Gmail y Telegram si
los configuras, y a Ollama en tu propio ordenador.

```bash
python -m venv .venv
.venv/bin/pip install -r requirements.txt        # Windows: .venv\Scripts\pip ...
.venv/bin/python -m pytest -q                     # usa el perfil ficticio de ejemplo de tests/fixtures
.venv/bin/python -m jobhunter doctor              # revisa tu configuración
.venv/bin/python -m jobhunter run                 # un ciclo de búsqueda, puntuación y borrador en el terminal (nunca envía)
```

- Instaladores: `packaging/build_windows.ps1` (necesita Inno Setup 6) y `packaging/build_mac.sh`. GitHub Actions
  (`.github/workflows/build.yml`) crea los dos en cada push a `main`. Publicar una versión de GitHub con una etiqueta
  `v*` nueva (por ejemplo `v0.4.1`) hace que el mismo flujo adjunte los dos instaladores y sus sumas de comprobación.
- Referencia de configuración: [`config.example.yaml`](config.example.yaml). La app escribe tu propio `config.yaml` en la carpeta de datos.
- Detalles internos del escritorio: [DESKTOP.md](DESKTOP.md). Historial: [CHANGES.md](CHANGES.md).
- Los textos de la app están en `jobhunter/i18n/es.json` (inglés → español). Las páginas marcan el texto traducible
  como `⟦así⟧`; `tests/test_i18n.py` comprueba que la traducción no rompe nada.
- Los archivos personales nunca se suben: `.gitignore` excluye `config.yaml`, `.env`, `cv/`, `facts/`, `data/` y las bases de datos.

## Seguridad

Consulta [SECURITY.md](SECURITY.md) para saber cómo informar de un problema en privado.

## Licencia

[MIT](LICENSE)
