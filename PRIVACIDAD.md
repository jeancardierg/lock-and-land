# Privacidad

[English](PRIVACY.md) · **Español**

Lock & Land está hecha para que tu búsqueda de empleo se quede en tu ordenador. Esta página enumera todo lo que guarda
la app, cada servicio con el que habla y qué puede ver ese servicio. Se aplica a la app gratuita de este repositorio.

## Resumen

- Sin cuenta, sin registro, sin analítica, sin seguimiento y sin anuncios. La app no envía datos de uso a ningún sitio.
- Tu CV, tu perfil de datos, tus cartas, tus ajustes y tu lista de ofertas se quedan en una carpeta de datos de tu ordenador.
- La IA que lee tu CV y escribe las cartas (Ollama) funciona en tu ordenador. Tu CV nunca se envía a una empresa de IA,
  salvo que conectes un asistente de IA como Claude Desktop, ChatGPT o Grok y actives compartir con él los datos de tu CV (desactivado
  por defecto).
- Quienes hacemos Lock & Land solo recibimos algo tuyo cuando pulsas **Enviar** en **Informar de un problema**, y
  antes ves exactamente qué se va a enviar.

## Lo que se queda en tu ordenador

| Qué | Dónde |
|---|---|
| CV, perfil de datos, cartas, CV adaptados, ajustes, registros | La carpeta de datos de la app (`%LOCALAPPDATA%\lock-and-land` en Windows, `~/Library/Application Support/lock-and-land` en macOS, `~/.local/share/lock-and-land` en Linux), que solo puede leer tu propia cuenta de usuario |
| Ofertas, candidaturas y seguimiento | Una base de datos en la carpeta de datos, cifrada (SQLCipher, AES-256) |
| Contraseñas, tokens y claves | El Administrador de credenciales de Windows, el Llavero de macOS o el Secret Service de Linux (GNOME Keyring o KWallet) |

La app solo cifra la base de datos. Tu CV, tus cartas, tu perfil de datos y los registros son archivos normales, así
que activa el cifrado del disco (BitLocker en Windows, FileVault en macOS, LUKS en Linux) para protegerlos si te roban
el ordenador. Configuración muestra si está activado. **Exportar copia** guarda un único archivo cifrado que solo se
abre con tu clave de recuperación.

Para borrarlo todo, usa **Configuración > Avanzado > Borrarlo todo**: elimina la carpeta de datos, todas las entradas
`lock-and-land` del llavero y el inicio automático. Desinstalar sin más conserva tus datos por si vuelves a instalarla.

## Servicios con los que se conecta la app

Todos ven tu dirección IP, como cualquier web que visitas. Ninguno recibe tu CV ni tus cartas, salvo donde la tabla lo
indica.

| Servicio | Cuándo | Qué recibe |
|---|---|---|
| Webs de empleo (Himalayas, Jobicy, Jooble, Careerjet y las demás que actives) | En cada búsqueda | Las palabras y lugares de búsqueda de tus criterios, y tu clave gratuita si la web la pide |
| Ollama en tu propio ordenador | Al puntuar y escribir cartas | Todo lo que necesita, pero nunca sale de tu ordenador |
| Gmail, solo si lo conectas | Al leer alertas de empleo y correos de reclutadores; al enviar una candidatura por correo que aprobaste | Google ya tiene tu buzón. La app solo envía las candidaturas que apruebas, al destinatario que confirmas |
| Telegram, solo si activas los avisos al móvil | Cuando toca un aviso | Un aviso breve y el título de la oferta, nunca el texto de la carta |
| Servicios de OpenStreetMap (Photon, teselas del mapa) | Al buscar un lugar o abrir el mapa en Criterios de búsqueda | El lugar que escribes o la zona del mapa que se ve |
| GitHub | Comprobación y descarga de actualizaciones | La versión de la app y el sistema operativo (en el User-Agent) |
| ChatGPT (OpenAI) o Grok (xAI), solo si activas su enlace y los apruebas | Cuando les preguntas por tus ofertas | Lo mismo que para un asistente de IA (fila siguiente), a través de un túnel que ejecutas tú (Cloudflare o ngrok transportan el tráfico cifrado). Cada uno debe aprobarse con un código de emparejamiento que solo muestra la app |
| Un asistente de IA (Claude Desktop u otra app MCP), solo si lo conectas | Cuando le preguntas por tus ofertas | Lo que lee pasa a formar parte de tu chat con esa empresa (Anthropic en el caso de Claude): títulos, anuncios, puntuaciones, cartas, tus criterios de búsqueda, y los datos de tu CV solo si lo activas. Nunca contraseñas, claves, tus datos de contacto ni rutas de archivos. Los cambios que pida esperan a que pulses Confirmar |
| Webs de opiniones de empresas (Glassdoor, Indeed, Comparably, Kununu) | Solo al pulsar un enlace de opiniones | Se abren en tu propio navegador; la app nunca se conecta a ellas |
| El sitio de la propia oferta (la API del portal de empleo de la empresa, como Greenhouse o Lever, o la página de la oferta), salvo que lo desactives | Cada 3 días, para las ofertas de los últimos 90 días, para ver si la oferta ya no está publicada | La dirección de esa oferta, la versión de la app (User-Agent) y nada sobre ti. Nunca se visitan los sitios que bloquean aplicaciones (LinkedIn, Indeed, InfoJobs y similares) |

A lo que reciben se aplican sus propias políticas de privacidad.

## Informar de un problema

Cuando envías un informe, el texto que ves en la vista previa llega al buzón de Lock & Land
(lock.and.land@gmail.com) a través de un Google Apps Script. Los datos del equipo, los registros (con datos sensibles
ocultos) y hasta 3 capturas solo se incluyen si los marcas. Un número de instalación aleatorio, que no está ligado a ti
ni a tu ordenador, agrupa los informes de una misma instalación. Tu correo solo se incluye si eliges compartirlo para
recibir respuesta.

| | |
|---|---|
| Responsable del tratamiento | El responsable de mantener Lock & Land (GitHub: jeancardierg), lock.and.land@gmail.com |
| Para qué | Para corregir el problema que nos cuentas y responderte. Lo pides tú al pulsar Enviar (art. 6.1.b del RGPD); conservar los informes para detectar problemas repetidos es nuestro interés legítimo en que la app funcione (art. 6.1.f) |
| Quién lo trata por nosotros | Google (Apps Script y Gmail alojan el buzón). Un asistente de IA, Claude de Anthropic, lee los informes nuevos para ordenarlos y preparar un resumen para el responsable; no decide nada sobre ti |
| Dónde | Google y Anthropic pueden tratarlos en Estados Unidos, con sus propias garantías de transferencia (como el Marco de Privacidad de Datos UE-EE. UU. o las cláusulas contractuales tipo) |
| Cuánto tiempo | 180 días desde que llega; después se borra automáticamente. Un informe que forma parte de una corrección de seguridad abierta puede conservarse hasta que salga esa corrección |
| Nada más | Los informes nunca se venden, no se usan para publicidad ni se combinan con otros datos |

Para ver, corregir o borrar un informe que enviaste, escribe a lock.and.land@gmail.com con su número de informe.

## Tus derechos

Si vives en la UE o el Reino Unido puedes pedir una copia de los datos que tenemos sobre ti (solo los informes que
enviaste), que se corrijan o se borren, limitar su uso u oponerte a él, escribiendo a lock.and.land@gmail.com. Respondemos en un mes como máximo. También puedes
reclamar ante tu autoridad de protección de datos (en España, la [AEPD](https://www.aepd.es)).

## Cambios

Los cambios de esta página se recogen en [CHANGES.md](CHANGES.md) y en el historial de este archivo.
